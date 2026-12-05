"""Local CPU exhaustive matching cache bound to actual feature/calibration rows."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import struct
import tempfile

from feature_cache import publish, restore

SCHEMA = "spatial.photo.cpu-exhaustive.v1"
PAIR_TABLES = ("matches", "two_view_geometries")


def identifier(name):
    return '"' + name.replace('"', '""') + '"'


def feature_identity(path, check):
    """Hash every non-matching user table and its schema, including IDs and poses."""
    h = hashlib.sha256()

    def feed(value):
        if isinstance(value, bytes):
            data = b"B" + value
        else:
            data = b"J" + json.dumps(value, ensure_ascii=False, allow_nan=False,
                                     separators=(",", ":")).encode("utf-8")
        h.update(struct.pack("<Q", len(data)))
        h.update(data)

    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' "
                            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        for name, schema in tables:
            check()
            feed(name)
            feed(schema)
            if name in PAIR_TABLES:
                continue
            columns = db.execute(f"PRAGMA table_info({identifier(name)})").fetchall()
            primary = sorted((col[5], col[1]) for col in columns if col[5])
            order = ", ".join(identifier(col) for _, col in primary) if primary else "rowid"
            for row in db.execute(f"SELECT * FROM {identifier(name)} ORDER BY {order}"):
                check()
                for value in row:
                    feed(value)
    return h.hexdigest()


def matching_key(identity, version, threads):
    contract = [SCHEMA, identity, version, threads, platform.system(), platform.machine(),
                "exhaustive", "cpu", "default-options"]
    return hashlib.sha256(json.dumps(contract, separators=(",", ":")).encode()).hexdigest()


def restore_matches(root, key, database, names, identity, check):
    """Import only pair tables into the exact current database in one transaction."""
    with tempfile.TemporaryDirectory(prefix=".match-restore-", dir=database.parent) as tmp:
        snapshot = Path(tmp) / "matched.db"
        if not restore(root, key, snapshot, names, check, matched=True):
            return False
        if feature_identity(snapshot, check) != identity:
            raise ValueError("Matching cache feature identity mismatch")
        with closing(sqlite3.connect(database.resolve().as_uri(), uri=True)) as db, db:
            db.execute("ATTACH DATABASE ? AS cached", (snapshot.resolve().as_uri() + "?mode=ro",))
            for table in PAIR_TABLES:
                check()
                quoted = identifier(table)
                if db.execute(f"SELECT 1 FROM main.{quoted} LIMIT 1").fetchone():
                    raise ValueError("Destination already contains matches")
                db.execute(f"INSERT INTO main.{quoted} SELECT * FROM cached.{quoted}")
            check()
    return True


def publish_matches(root, key, database, names, identity, check):
    if feature_identity(database, check) != identity:
        raise ValueError("Feature identity changed during matching")
    return publish(root, key, database, names, check, matched=True)
