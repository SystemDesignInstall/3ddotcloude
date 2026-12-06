"""Independent subprocesses for dense queue attempts; GUI polls without blocking."""
from pathlib import Path
import os
import subprocess
import tempfile

from dense_scheduler import node_label
from research_ui import dense_job_command, dense_job_report


class DenseExecutor:
    def __init__(self, store):
        self.store = store
        self.active = {}

    def start(self, row, code):
        source = Path(row["source"])
        report = dense_job_report(source)
        if not report or report["job_id"] != row["job_id"]:
            raise ValueError("Исходное задание отсутствует или изменено.")
        claimed = self.store.claim(row["id"], node_label(code))
        key, attempt = claimed["id"], claimed["attempts"]
        out = Path(claimed["result"])
        temp = log = None
        try:
            temp = tempfile.TemporaryDirectory(prefix="spatial-dense-cancel-")
            cancel = Path(temp.name)/"cancel"
            log_path = out.with_suffix(".log")
            log = log_path.open("xb")
            env = {**os.environ, "PYTHONUTF8":"1", "PYTHONUNBUFFERED":"1",
                   "SPATIAL_PHOTO_NODE":code}
            command = dense_job_command("send", ["--job",source,"--output",out], cancel)
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                       env=env, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            self.active[key] = dict(row=claimed, process=process, temp=temp, cancel=cancel,
                                    log=log, log_path=log_path, cancelled=False)
        except Exception:
            if log is not None:
                log.close()
            if temp is not None:
                temp.cleanup()
            self.store.finish(key, attempt, "failed", "Worker launch failed")
            raise

    def stop(self, key):
        entry = self.active.get(key)
        if entry is not None and entry["process"].poll() is None:
            entry["cancel"].write_text("cancel\n", encoding="ascii")
            entry["cancelled"] = True

    def poll(self):
        completed = []
        for key, entry in list(self.active.items()):
            code = entry["process"].poll()
            if code is None:
                continue
            row = entry["row"]
            report = dense_job_report(Path(row["result"]), result=True) if code == 0 else None
            # A successfully published result is valid even if cancellation arrived too late.
            status = ("succeeded" if report and report["job_id"] == row["job_id"] else
                      "cancelled" if code == 130 or entry["cancelled"] else "failed")
            try:
                self.store.finish(key,row["attempts"],status,None if status=="succeeded" else "See attempt log")
            except ValueError:
                # Another instance explicitly recovered this attempt. Never overwrite its state.
                status = "failed"
            entry["log"].close()
            entry["temp"].cleanup()
            del self.active[key]
            completed.append((key,status))
        return completed
