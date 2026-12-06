"""On-demand resource snapshots for paired hosts. No Tk calls in worker threads."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from queue import Queue, Empty
import threading
import tkinter as tk
from tkinter import ttk

from lan_features import Pairing
from node_resources import snapshot, probe_resources

MAX_REMOTE = 8


def endpoints(codes):
    result,seen = [],set()
    for code in codes:
        if not code:
            continue
        try:
            pairing = Pairing.parse(code)
        except Exception:
            continue
        key = (pairing.host.casefold(),pairing.port)
        if key in seen:
            continue
        seen.add(key)
        result.append(pairing)
        if len(result) >= MAX_REMOTE:
            break
    return result


def display_values(report):
    """Unknown data is explicitly unknown; never infer GPU from CPU usage."""
    unknown = "—"
    if report is None:
        return (unknown,)*5
    cpu = report.get("cpu_percent")
    total,available = report.get("memory_total_bytes"),report.get("memory_available_bytes")
    logical,threads = report.get("logical_processors"),report.get("configured_threads")
    memory = unknown
    if type(total) is int and type(available) is int and 0<=available<=total and total>0:
        memory = f"{available/1024**3:.1f} / {total/1024**3:.1f}"
    return (str(logical) if type(logical) is int else unknown,
            str(threads) if type(threads) is int else unknown,
            f"{cpu:.1f}%" if type(cpu) in (int,float) and 0<=cpu<=100 else unknown,
            memory,unknown)


def collect(codes,threads):
    """Return sanitized rows only, preserving endpoint order; never return tokens."""
    nodes = endpoints(codes)
    def read(pairing):
        name = "Основной ПК" if pairing is None else f"{pairing.host}:{pairing.port}"
        try:
            report = snapshot(threads) if pairing is None else probe_resources(pairing)
            return (name,"Снимок получен",*display_values(report),
                    datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S"))
        except Exception:
            return (name,"Нет ответа / занят",*display_values(None),"—")
    with ThreadPoolExecutor(max_workers=1+len(nodes)) as pool:
        return list(pool.map(read,[None,*nodes]))


class ResourceMonitor(tk.Toplevel):
    """Explicit refresh, not a continuous live monitor of running native tasks."""
    def __init__(self,parent,codes,threads):
        super().__init__(parent)
        self.title("Ресурсы вычислительных узлов")
        self.transient(parent)
        self.codes = tuple(codes)
        self.threads = threads
        self.responses = Queue(maxsize=1)
        self.pending = False
        self.poll_id = None
        self.protocol("WM_DELETE_WINDOW",self.close)
        panel = ttk.Frame(self,padding=12)
        panel.pack(fill="both",expand=True)
        ttk.Label(panel,text="Ресурсы компьютеров · снимок по запросу",
                  font=("TkDefaultFont",11,"bold")).pack(anchor="w")
        ttk.Label(panel,text="RAM: свободно / всего, ГиБ. GPU не измеряется. "
                  "Занятый узел может не отвечать; это не подтверждает отключение.",
                  wraplength=680,justify="left").pack(anchor="w",pady=(4,8))
        columns = ("node","status","logical","threads","cpu","memory","gpu","time")
        self.table = ttk.Treeview(panel,columns=columns,show="headings",height=9)
        for key,label,width in zip(columns,
                ("Компьютер","Состояние","Лог. CPU","Потоки","CPU","RAM, ГиБ","GPU","Снимок"),
                (150,160,65,65,65,115,55,80)):
            self.table.heading(key,text=label)
            self.table.column(key,width=width,minwidth=45,stretch=key in ("node","status"))
        self.table.pack(fill="both",expand=True)
        row = ttk.Frame(panel)
        row.pack(fill="x",pady=(8,0))
        self.refresh_button = ttk.Button(row,text="Обновить",command=self.refresh)
        self.refresh_button.pack(side="left")
        ttk.Button(row,text="Закрыть",command=self.close).pack(side="right")
        self.status = tk.StringVar(self,value="Готово")
        ttk.Label(row,textvariable=self.status).pack(side="left",padx=8)
        self.refresh()

    def refresh(self):
        if self.pending:
            return
        self.pending = True
        self.refresh_button.configure(state="disabled")
        self.status.set("Запрос снимков…")
        # Pass plain data and a queue only, never the Tk window, to the worker.
        codes,threads,responses = self.codes,self.threads,self.responses
        def work():
            try:
                responses.put(collect(codes,threads))
            except Exception:
                responses.put(None)
        threading.Thread(target=work,daemon=True).start()
        self.poll_id = self.after(100,self.poll)

    def poll(self):
        self.poll_id = None
        try:
            rows = self.responses.get_nowait()
        except Empty:
            self.poll_id = self.after(100,self.poll)
            return
        self.pending = False
        self.refresh_button.configure(state="normal")
        if rows is None:
            self.status.set("Не удалось получить снимки")
            return
        self.table.delete(*self.table.get_children())
        for row in rows:
            self.table.insert("","end",values=row)
        self.status.set("Снимки обновлены; не непрерывный мониторинг")

    def close(self):
        if self.poll_id is not None:
            self.after_cancel(self.poll_id)
            self.poll_id = None
        self.codes = ()
        self.destroy()
