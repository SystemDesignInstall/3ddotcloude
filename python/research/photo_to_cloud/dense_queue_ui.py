"""Tkinter persistent dense job dispatcher."""
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from dense_queue import DenseQueue, RETRYABLE, default_path
from dense_scheduler import eligible_after_probe, next_queued, probe_node

LABELS = {"queued":"В очереди", "running":"Выполняется", "succeeded":"Готово",
          "failed":"Ошибка", "cancelled":"Отменено", "interrupted":"Прервано"}


class DenseQueueDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.store = DenseQueue(default_path())
        self.auto = tk.BooleanVar(master=self, value=False)
        self.node_state = tk.StringVar(master=self, value="Автозапуск выключен")
        self.probe_events = Queue()
        self.probe_active = False
        self.next_probe_at = 0.0
        self.generation = 0
        self.protocol("WM_DELETE_WINDOW", self.close_dialog)
        self.title("Очередь плотной реконструкции")
        self.geometry("760x420")
        self.minsize(580, 350)
        self.transient(app.root)
        ttk.Label(self, text="Задания сохраняются после закрытия приложения. Автозапуск обрабатывает только новые задания по очереди.",
                  wraplength=680).pack(anchor="w", padx=12, pady=10)
        monitor = ttk.Frame(self)
        monitor.pack(fill="x", padx=12, pady=(0,8))
        ttk.Checkbutton(monitor, text="Автозапуск очереди", variable=self.auto,
                        command=self.toggle_auto).pack(side="left")
        ttk.Label(monitor, textvariable=self.node_state, wraplength=420).pack(side="left", padx=10)
        self.tree = ttk.Treeview(self, columns=("state","attempt","source"), show="headings", selectmode="browse")
        for col, label, width in (("state","Состояние",120),("attempt","Попытки",75),("source","Задание",390)):
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width, stretch=col=="source")
        self.tree.pack(fill="both", expand=True, padx=12)
        self.detail = tk.StringVar()
        ttk.Label(self, textvariable=self.detail, wraplength=700).pack(fill="x", padx=12, pady=6)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.update_detail())
        actions = ttk.Frame(self)
        actions.pack(fill="x", padx=12, pady=8)
        for label, fn in (("Добавить",self.add),("Запустить / повторить",self.start),
                          ("Открыть результат",self.open_result),("Прервано",self.recover),
                          ("Удалить запись",self.remove)):
            ttk.Button(actions,text=label,command=fn).pack(side="left",padx=3)
        self.refresh()

    def selected(self):
        ids = self.tree.selection()
        return next((row for row in self.store.rows() if ids and row["id"]==ids[0]),None)

    def update_detail(self):
        row = self.selected()
        self.detail.set((row["source"] + "\n" + (row["result"] or row["output_parent"])) if row else "")

    def refresh(self):
        try:
            old = self.tree.selection()
            self.tree.delete(*self.tree.get_children())
            rows = self.store.rows()
            for row in rows:
                self.tree.insert("", "end", iid=row["id"], values=(LABELS.get(row["status"],row["status"]),
                                 row["attempts"],Path(row["source"]).name))
            if old and self.tree.exists(old[0]):
                self.tree.selection_set(old[0])
            self.update_detail()
            self.tick_scheduler(rows)
        except Exception as exc:
            self.detail.set(str(exc))
            self.pause_auto("Ошибка диспетчера")
        self.after(1500,self.refresh)

    def toggle_auto(self):
        self.generation += 1
        self.next_probe_at = 0.0
        self.node_state.set("Ожидание узла" if self.auto.get() else "Автозапуск выключен")

    def pause_auto(self, reason):
        self.auto.set(False)
        self.generation += 1
        self.node_state.set(reason)

    def close_dialog(self):
        self.pause_auto("Автозапуск выключен")
        self.destroy()

    def on_finished(self, status):
        if status != "succeeded":
            self.pause_auto("Автозапуск приостановлен: " + LABELS.get(status, status))
        else:
            self.next_probe_at = 0.0

    def tick_scheduler(self, rows):
        try:
            generation, code, key, threads, error = self.probe_events.get_nowait()
        except Empty:
            pass
        else:
            self.probe_active = False
            if generation == self.generation and self.auto.get() and code == self.app.node_code:
                if error:
                    self.node_state.set("Узел недоступен; повтор проверки через 10 с")
                else:
                    self.node_state.set(f"Узел доступен: {threads} потоков")
                    row = eligible_after_probe(self.store.rows(), key, enabled=self.auto.get(),
                                               busy=bool(self.app.research_busy()), current_code=self.app.node_code,
                                               probed_code=code)
                    if row is not None:
                        self.start_row(row, automatic=True)
                self.next_probe_at = time.monotonic() + 10
        if not self.auto.get() or self.probe_active:
            return
        if self.app.research_busy() or any(row["status"] == "running" for row in rows):
            self.node_state.set("Ожидание завершения активного задания")
            return
        row = next_queued(rows)
        if row is None:
            self.node_state.set("Нет новых заданий")
            return
        code = self.app.node_code
        if not code:
            self.node_state.set("Подключите второй ПК")
            return
        if time.monotonic() < self.next_probe_at:
            return
        generation, key, events = self.generation, row["id"], self.probe_events
        self.probe_active = True
        self.node_state.set("Проверка доступности узла…")

        def probe():
            try:
                threads = probe_node(code)
                events.put((generation, code, key, threads, None))
            except Exception:
                # Do not log or persist the pairing code or arbitrary network messages.
                events.put((generation, code, key, None, True))

        Thread(target=probe, daemon=True).start()

    def add(self):
        from research_ui import dense_job_report
        source = filedialog.askdirectory(parent=self,title="Папка job.json")
        if not source:
            return
        report = dense_job_report(Path(source))
        if not report:
            messagebox.showerror("Задание","Не найдено подготовленное задание.",parent=self)
            return
        parent = filedialog.askdirectory(parent=self,title="Папка для результатов")
        if not parent:
            return
        try:
            self.store.add(source,parent,report["job_id"])
        except Exception as exc:
            messagebox.showerror("Очередь",str(exc),parent=self)

    def start(self):
        self.start_row(self.selected())

    def start_row(self, row, automatic=False):
        from research_ui import dense_job_report
        if not row or row["status"] not in RETRYABLE:
            return
        if automatic and row["status"] != "queued":
            return
        if self.app.research_busy() or not self.app.node_code:
            if not automatic:
                messagebox.showinfo("Очередь","Освободите приложение и подключите второй ПК.",parent=self)
            return
        report = dense_job_report(Path(row["source"]))
        if not report or report["job_id"] != row["job_id"]:
            self.pause_auto("Исходное задание отсутствует или изменено")
            if not automatic:
                messagebox.showerror("Очередь","Исходное задание отсутствует или изменено.",parent=self)
            return
        try:
            claimed = self.store.claim(row["id"])
            self.app.dense_queue_active = (self.store,claimed["id"],claimed["attempts"],claimed["job_id"])
            out = Path(claimed["result"])
            self.app.start_research("dense-send",out,["--job",row["source"],"--output",out],
                                    dense_action="send",node_code=self.app.node_code)
            if self.app.process is None:
                self.app.finish_dense_queue(1)
        except Exception as exc:
            if self.app.process is None:
                self.app.finish_dense_queue(1)
            self.pause_auto("Не удалось запустить задание")
            if not automatic:
                messagebox.showerror("Очередь",str(exc),parent=self)

    def recover(self):
        row = self.selected()
        if not row or row["status"] != "running" or self.app.research_busy():
            return
        if messagebox.askyesno("Восстановление","Убедитесь, что предыдущий исполнитель и другое окно приложения остановлены. Пометить попытку прерванной?",parent=self):
            try:
                self.store.mark_interrupted(row["id"],row["attempts"])
            except Exception as exc:
                messagebox.showerror("Очередь",str(exc),parent=self)

    def remove(self):
        row = self.selected()
        if row and row["status"] != "running" and messagebox.askyesno("Очередь","Удалить только запись? Файлы останутся на диске.",parent=self):
            try:
                self.store.remove(row["id"])
            except Exception as exc:
                messagebox.showerror("Очередь",str(exc),parent=self)

    def open_result(self):
        row = self.selected()
        if row and row["status"] == "succeeded" and row["result"] and not self.app.research_busy():
            cloud = Path(row["result"]) / "dense.ply"
            if cloud.is_file():
                self.app.open_cloud(cloud)
