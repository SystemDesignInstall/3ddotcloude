"""Opt-in local cache of immutable, pre-matching COLMAP feature databases."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import tempfile

SCHEMA = "spatial.photo.sift-cache.v1"
MAX_BYTES = 4 * 1024**3


def digest(path, check):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            check()
            block = stream.read(1024**2)
            if not block:
                return h.hexdigest()
            h.update(block)


def fingerprint(images, names, threads, version, max_image_size, check):
    contract = [SCHEMA, version, platform.system(), platform.machine(),
                threads, max_image_size, False,
                [[name, digest(images / name, check)] for name in names]]
    return hashlib.sha256(json.dumps(contract, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def validate(path, names, *, matched=False):
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Missing or oversized feature database")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Feature database integrity check failed")
        actual = db.execute("SELECT name FROM images JOIN keypoints USING (image_id) "
                            "JOIN descriptors USING (image_id)").fetchall()
        if sorted(row[0] for row in actual) != sorted(names):
            raise ValueError("Incomplete feature database")
        if db.execute("SELECT COUNT(*) FROM images").fetchone()[0] != len(names):
            raise ValueError("Unexpected images in feature database")
        if matched:
            if not db.execute("SELECT 1 FROM two_view_geometries WHERE rows > 0 LIMIT 1").fetchone():
                raise ValueError("Matching cache requires verified correspondences")
        else:
            for table in ("matches", "two_view_geometries"):
                if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                    raise ValueError("Cache must contain only pre-matching features")


def restore(root, key, database, names, check, *, matched=False):
    entry = root / key
    if not entry.is_dir():
        return False
    if database.exists():
        raise ValueError("Destination database already exists")
    meta = entry / "manifest.json"
    if meta.stat().st_size > 65536:
        raise ValueError("Oversized cache manifest")
    manifest = json.loads(meta.read_text(encoding="utf-8"))
    schema = SCHEMA + ".matched" if matched else SCHEMA
    if not isinstance(manifest, dict) or manifest.get("schema") != schema or manifest.get("key") != key:
        raise ValueError("Incompatible cache manifest")
    source = entry / "features.db"
    if source.stat().st_size > MAX_BYTES:
        raise ValueError("Oversized cache database")
    with tempfile.TemporaryDirectory(prefix=".feature-restore-", dir=database.parent) as tmp:
        candidate = Path(tmp) / "database.db"
        h = hashlib.sha256()
        total = 0
        with source.open("rb") as src, candidate.open("xb") as dst:
            while True:
                check()
                block = src.read(1024**2)
                if not block:
                    break
                total += len(block)
                if total > MAX_BYTES:
                    raise ValueError("Oversized cache database")
                h.update(block)
                dst.write(block)
        if h.hexdigest() != manifest.get("sha256"):
            raise ValueError("Feature cache checksum mismatch")
        validate(candidate, names, matched=matched)
        check()
        if database.exists():
            raise ValueError("Destination database already exists")
        os.rename(candidate, database)
    return True


def publish(root, key, database, names, check, *, matched=False):
    root.mkdir(parents=True, exist_ok=True)
    entry = root / key
    if entry.exists():
        return False
    with tempfile.TemporaryDirectory(prefix=".feature-publish-", dir=root) as tmp:
        stage = Path(tmp) / "entry"
        stage.mkdir()
        candidate = stage / "features.db"
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(candidate)) as dst:
                if src.execute("PRAGMA page_count").fetchone()[0] * src.execute("PRAGMA page_size").fetchone()[0] > MAX_BYTES:
                    raise ValueError("Feature cache entry exceeds 4 GiB")
                src.backup(dst, pages=128, progress=lambda *_: check())
        validate(candidate, names, matched=matched)
        manifest = {"schema": SCHEMA + ".matched" if matched else SCHEMA,
                    "key": key, "sha256": digest(candidate, check)}
        (stage / "manifest.json").write_text(json.dumps(manifest) + "\n", encoding="utf-8")
        check()
        try:
            os.rename(stage, entry)
        except OSError:
            if entry.is_dir():
                return False
            raise
    return True
