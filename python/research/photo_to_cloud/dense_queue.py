"""Persistent local dispatch history; never persist pairing secrets."""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
import time
import uuid

RETRYABLE = ("queued", "failed", "cancelled", "interrupted")


def default_path():
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return root / "SpatialPhotoCloud" / "dense-queue.sqlite3"


class DenseQueue:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, source TEXT NOT NULL, output_parent TEXT NOT NULL,
                job_id TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                result TEXT, created REAL NOT NULL, updated REAL NOT NULL, error TEXT
            )""")
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
            if "node" not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN node TEXT")
            db.execute("DROP INDEX IF EXISTS one_running")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_running_per_node
                          ON jobs(node) WHERE status='running' AND node IS NOT NULL""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_running_per_job
                          ON jobs(job_id) WHERE status='running'""")

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def rows(self):
        with self.connect() as db:
            # SQLite insertion order is stable even when wall-clock timestamps tie or move backward.
            return [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY rowid")]

    def add(self, source, output_parent, job_id):
        source, parent = Path(source).resolve(), Path(output_parent).resolve()
        if not source.is_dir() or not parent.is_dir() or parent.is_relative_to(source):
            raise ValueError("Choose an existing output parent outside the job")
        if not isinstance(job_id, str) or not job_id:
            raise ValueError("Missing job identity")
        key = uuid.uuid4().hex
        now = time.time()
        with self.connect() as db:
            db.execute("INSERT INTO jobs(id,source,output_parent,job_id,status,created,updated) "
                       "VALUES(?,?,?,?,'queued',?,?)", (key,str(source),str(parent),job_id,now,now))
        return key

    def claim(self, key, node=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
            if row is None or row["status"] not in RETRYABLE:
                raise ValueError("Job cannot be started in this state")
            if node is not None and (not isinstance(node, str) or not node or len(node) > 512):
                raise ValueError("Invalid node identity")
            # Legacy running rows have no endpoint. Block until explicitly recovered.
            if db.execute("SELECT 1 FROM jobs WHERE status='running' "
                          "AND (? IS NULL OR node IS NULL OR node=? OR job_id=?)",
                          (node,node,row["job_id"])).fetchone():
                raise ValueError("Node or job already running; recover legacy attempts first")
            attempt = row["attempts"] + 1
            result = Path(row["output_parent"]) / ("dense-result-" + key + "-" + uuid.uuid4().hex)
            db.execute("UPDATE jobs SET status='running',attempts=?,result=?,updated=?,error=NULL,node=? WHERE id=?",
                       (attempt,str(result),time.time(),node,key))
            return {**dict(row), "status":"running", "attempts":attempt, "result":str(result), "node":node}

    def finish(self, key, attempt, status, error=None):
        if status not in ("succeeded", "failed", "cancelled", "interrupted"):
            raise ValueError("Invalid terminal status")
        with self.connect() as db:
            cursor = db.execute("UPDATE jobs SET status=?,error=?,updated=? "
                                "WHERE id=? AND attempts=? AND status='running'",
                                (status,error,time.time(),key,attempt))
            if cursor.rowcount != 1:
                raise ValueError("Stale queue completion")

    def mark_interrupted(self, key, attempt):
        # Recovery is explicit: another app instance may still be active.
        self.finish(key, attempt, "interrupted", "Manually recovered; previous attempt not reused")

    def remove(self, key):
        with self.connect() as db:
            cursor = db.execute("DELETE FROM jobs WHERE id=? AND status!='running'", (key,))
            if cursor.rowcount != 1:
                raise ValueError("Cannot remove an active job")
