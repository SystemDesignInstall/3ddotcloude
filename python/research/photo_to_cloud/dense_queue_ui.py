"""Tkinter persistent dense job dispatcher."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from dense_queue import DenseQueue, RETRYABLE, default_path

LABELS = {"queued":"В очереди", "running":"Выполняется", "succeeded":"Готово",
          "failed":"Ошибка", "cancelled":"Отменено", "interrupted":"Прервано"}


class DenseQueueDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.store = DenseQueue(default_path())
        self.title("Очередь плотной реконструкции")
        self.geometry("760x420")
        self.minsize(580, 350)
        self.transient(app.root)
        ttk.Label(self, text="Задания сохраняются после закрытия приложения. Запуск выбранного задания — вручную.",
                  wraplength=680).pack(anchor="w", padx=12, pady=10)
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
            for row in self.store.rows():
                self.tree.insert("", "end", iid=row["id"], values=(LABELS.get(row["status"],row["status"]),
                                 row["attempts"],Path(row["source"]).name))
            if old and self.tree.exists(old[0]):
                self.tree.selection_set(old[0])
            self.update_detail()
        except Exception as exc:
            self.detail.set(str(exc))
        self.after(1500,self.refresh)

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
        from research_ui import dense_job_report
        row = self.selected()
        if not row or row["status"] not in RETRYABLE:
            return
        if self.app.research_busy() or not self.app.node_code:
            messagebox.showinfo("Очередь","Освободите приложение и подключите второй ПК.",parent=self)
            return
        report = dense_job_report(Path(row["source"]))
        if not report or report["job_id"] != row["job_id"]:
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
