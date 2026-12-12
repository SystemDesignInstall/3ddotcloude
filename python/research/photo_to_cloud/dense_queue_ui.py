"""Tkinter persistent dense job dispatcher."""
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from dense_queue import DenseQueue, RETRYABLE, default_path
from dense_scheduler import (MAX_NODES, parallel_plan, node_codes, node_label, probe_pool)
from dense_executor import DenseExecutor

LABELS = {"queued":"В очереди", "running":"Выполняется", "succeeded":"Готово",
          "failed":"Ошибка", "cancelled":"Отменено", "interrupted":"Прервано"}


class DenseQueueDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.store = DenseQueue(default_path())
        self.executor = DenseExecutor(self.store)
        self.auto = tk.BooleanVar(master=self, value=False)
        self.node_state = tk.StringVar(master=self, value="Автозапуск выключен")
        self.probe_events = Queue()
        self.probe_active = False
        self.next_probe_at = 0.0
        self.generation = 0
        self.protocol("WM_DELETE_WINDOW", self.close_dialog)
        self.title("Очередь плотной реконструкции")
        self.geometry("820x540")
        self.minsize(680, 460)
        self.transient(app.root)
        ttk.Label(self, text="Задания сохраняются после закрытия приложения. Автозапуск обрабатывает только новые задания по очереди.",
                  wraplength=680).pack(anchor="w", padx=12, pady=10)
        monitor = ttk.Frame(self)
        monitor.pack(fill="x", padx=12, pady=(0,8))
        ttk.Checkbutton(monitor, text="Автозапуск очереди", variable=self.auto,
                        command=self.toggle_auto).pack(side="left")
        ttk.Label(monitor, textvariable=self.node_state, wraplength=420).pack(side="left", padx=10)
        nodes = ttk.LabelFrame(self, text="Вычислительные узлы (только текущий сеанс)")
        nodes.pack(fill="x", padx=12, pady=(0,8))
        self.nodes = ttk.Treeview(nodes, columns=("endpoint","health"), show="headings", height=3, selectmode="browse")
        self.nodes.heading("endpoint", text="Адрес")
        self.nodes.heading("health", text="Доступность / CPU")
        self.nodes.column("endpoint", width=220)
        self.nodes.column("health", width=260)
        self.nodes.pack(side="left", fill="x", expand=True, padx=4, pady=4)
        node_actions = ttk.Frame(nodes)
        node_actions.pack(side="right", padx=6)
        ttk.Button(node_actions, text="Добавить узел", command=self.add_node).pack(fill="x", pady=2)
        ttk.Button(node_actions, text="Удалить узел", command=self.remove_node).pack(fill="x", pady=2)
        ttk.Button(node_actions, text="Проверить узлы", command=self.request_probe).pack(fill="x", pady=2)
        self.node_results = ()
        self.manual_probe = False
        self.tree = ttk.Treeview(self, columns=("state","attempt","node","source"), show="headings", selectmode="browse")
        for col, label, width in (("state","Состояние",110),("attempt","Попытки",65),("node","Узел",145),("source","Задание",260)):
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width, stretch=col=="source")
        self.tree.pack(fill="both", expand=True, padx=12)
        self.detail = tk.StringVar()
        ttk.Label(self, textvariable=self.detail, wraplength=700).pack(fill="x", padx=12, pady=6)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.update_detail())
        actions = ttk.Frame(self)
        actions.pack(fill="x", padx=12, pady=8)
        for label, fn in (("Добавить",self.add),("Запустить / повторить",self.start),
                          ("Остановить",self.cancel_selected),("Журнал",self.open_log),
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
            for key, status in self.executor.poll():
                self.on_finished(status)
            self.app.sync_job_buttons()
            old = self.tree.selection()
            self.tree.delete(*self.tree.get_children())
            rows = self.store.rows()
            for row in rows:
                self.tree.insert("", "end", iid=row["id"], values=(LABELS.get(row["status"],row["status"]),
                                 row["attempts"],row.get("node") or "—",Path(row["source"]).name))
            if old and self.tree.exists(old[0]):
                self.tree.selection_set(old[0])
            self.update_detail()
            self.refresh_nodes()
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
        if self.executor.active:
            messagebox.showinfo("Очередь","Остановите активные задания или дождитесь их завершения. Окно можно свернуть.",parent=self)
            return
        self.destroy()

    def on_finished(self, status):
        if status != "succeeded":
            self.pause_auto("Автозапуск приостановлен: " + LABELS.get(status, status))
        else:
            self.next_probe_at = 0.0

    def codes(self):
        return node_codes(self.app.node_code, self.app.dense_node_codes)

    def refresh_nodes(self):
        codes = self.codes()
        health = dict(self.node_results)
        running = {r.get("node") for r in self.store.rows() if r["status"]=="running"}
        old = self.nodes.selection()
        self.nodes.delete(*self.nodes.get_children())
        for code in codes:
            label = node_label(code)
            value = health.get(code)
            status = (f"Доступен · {value} потоков" if value is not None else
                      "Недоступен / не разрешён" if code in health else "Не проверен")
            if label in running:
                status = "Занят / требуется проверка"
            self.nodes.insert("", "end", iid=label, values=(label,status))
        if old and self.nodes.exists(old[0]):
            self.nodes.selection_set(old[0])

    def invalidate_nodes(self):
        self.generation += 1
        self.node_results = ()
        self.next_probe_at = 0.0
        self.manual_probe = True

    def add_node(self):
        code = simpledialog.askstring("Вычислительный узел", "Введите код подключения из START_SECOND_PC.bat.",
                                      show="*", parent=self)
        if not code or not code.strip():
            return
        code = code.strip()
        try:
            label = node_label(code)
            if label == node_label(self.app.node_code) if self.app.node_code else False:
                messagebox.showinfo("Узел", "Основной подключённый узел изменяется во вкладке «Оборудование».", parent=self)
                return
            additional = [c for c in self.app.dense_node_codes if node_label(c) != label]
            if len(node_codes(self.app.node_code, additional)) >= MAX_NODES:
                raise ValueError(f"Не более {MAX_NODES} узлов.")
            self.app.dense_node_codes = [*additional, code]
            self.invalidate_nodes()
        except Exception:
            messagebox.showerror("Узел", "Некорректный код или превышен лимит узлов.", parent=self)

    def remove_node(self):
        selected = self.nodes.selection()
        if not selected:
            return
        label = selected[0]
        if self.app.node_code and node_label(self.app.node_code) == label:
            messagebox.showinfo("Узел", "Отключите основной узел во вкладке «Оборудование».", parent=self)
            return
        self.app.dense_node_codes = [c for c in self.app.dense_node_codes if node_label(c) != label]
        self.invalidate_nodes()

    def request_probe(self):
        self.manual_probe = True
        self.next_probe_at = 0.0

    def tick_scheduler(self, rows):
        codes = tuple(c for c in self.codes() if node_label(c) not in
                      {r.get("node") for r in rows if r["status"]=="running"})
        try:
            generation, probed_codes, key, results = self.probe_events.get_nowait()
        except Empty:
            pass
        else:
            self.probe_active = False
            if generation == self.generation and codes == probed_codes:
                self.node_results = results
                ready = sum(threads is not None for _, threads in results)
                self.node_state.set(f"Доступно узлов: {ready}/{len(codes)}" if ready else
                                    "Нет доступных узлов; повтор проверки через 10 с")
                if self.auto.get() and not self.app.research_busy():
                    for row, code in parallel_plan(self.store.rows(), results, codes):
                        if not self.auto.get():
                            break
                        self.start_row(row, automatic=True, node_code=code)
                self.next_probe_at = time.monotonic() + 10
                self.manual_probe = False
        if self.probe_active:
            return
        if self.app.research_busy():
            return
        rows = self.store.rows()
        running = [r for r in rows if r["status"] == "running"]
        if any(not r.get("node") for r in running):
            self.node_state.set("Восстановите старое прерванное задание")
            return
        busy = {r["node"] for r in running}
        codes = tuple(c for c in codes if node_label(c) not in busy)
        row = next((r for r in rows if r["status"]=="queued"),None)
        if not self.manual_probe and (not self.auto.get() or row is None):
            if self.auto.get() and row is None:
                self.node_state.set("Нет новых заданий")
            return
        if not codes:
            self.node_state.set("Все узлы заняты" if running else "Добавьте вычислительный узел")
            return
        if time.monotonic() < self.next_probe_at:
            return
        generation, key, events = self.generation, row["id"] if row else None, self.probe_events
        self.probe_active = True
        self.node_state.set("Проверка доступности узлов…")

        def probe():
            try:
                results = probe_pool(codes)
            except Exception:
                results = ()
            events.put((generation, codes, key, results))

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
        from dense_scheduler import select_node
        codes = self.codes()
        selected = self.nodes.selection()
        code = next((c for c in codes if selected and node_label(c) == selected[0]), None)
        if code is None:
            best = select_node(self.node_results, codes)
            code = best[0] if best else (codes[0] if codes else None)
        self.start_row(self.selected(), node_code=code)

    def start_row(self, row, automatic=False, node_code=None):
        from research_ui import dense_job_report
        if not row or row["status"] not in RETRYABLE:
            return
        if automatic and row["status"] != "queued":
            return
        if self.app.research_busy() or not node_code or node_code not in self.codes():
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
            self.executor.start(row,node_code)
            self.app.sync_job_buttons()
            self.app.append_log(f"Исполнитель плотного задания: {node_label(node_code)}\n")
        except Exception as exc:
            self.pause_auto("Не удалось запустить задание")
            if not automatic:
                messagebox.showerror("Очередь",str(exc),parent=self)

    def cancel_selected(self):
        row = self.selected()
        if row and row["id"] in self.executor.active:
            self.pause_auto("Автозапуск приостановлен")
            try:
                self.executor.stop(row["id"])
            except OSError as exc:
                messagebox.showerror("Отмена",str(exc),parent=self)

    def open_log(self):
        row = self.selected()
        if row and row["result"]:
            log = Path(row["result"]).with_suffix(".log")
            if log.is_file():
                self.app.open_path_location(log)

    def recover(self):
        row = self.selected()
        if not row or row["status"] != "running" or self.app.research_busy() or row["id"] in self.executor.active:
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
