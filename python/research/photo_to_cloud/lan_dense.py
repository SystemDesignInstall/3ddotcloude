"""Bounded TLS transport for trusted portable dense jobs.

One synchronous job per node; the portable job manifest remains authoritative.
No arbitrary remote commands, executable uploads, or client-selected engine paths.
"""
from __future__ import annotations

import io
import json
from pathlib import Path, PurePosixPath
import select
import stat
from tempfile import TemporaryDirectory
from threading import Event, Thread
from zipfile import ZIP_STORED, ZipFile

from lan_features import NodeClient, NodeError, copy_bytes
from portable_dense import (MAX_FILES, execute_job, new_destination, publish_directory,
                            read_job, verify_result, workspace_files)

DENSE_PATH = "/v1/dense-job"
DENSE_HEALTH = DENSE_PATH + "/health"
MAX_ARCHIVE = 8 * 1024**3
REQUEST_TIMEOUT = 3600


def safe_name(name):
    parts = name.split("/")
    if any(not part or part in (".", "..") or part.endswith((" ", "."))
           or any(ord(c) < 32 or c in '<>:"\\|?*' for c in part)
           or part.split(".")[0].upper() in
              {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1,10)), *(f"LPT{i}" for i in range(1,10))}
           for part in parts):
        raise ValueError(f"Unsafe archive path: {name}")
    return PurePosixPath(*parts)


def archive_files(destination, entries, check):
    total = 0
    with ZipFile(destination, "w", compression=ZIP_STORED, allowZip64=True) as archive:
        for name, path in entries:
            check()
            safe_name(name)
            st = path.lstat()
            if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                raise ValueError("Nonregular archive source")
            total += st.st_size
            if total > MAX_ARCHIVE - 16 * 1024**2:
                raise ValueError("Dense job exceeds LAN size limit")
            with path.open("rb") as src, archive.open(name, "w", force_zip64=True) as dst:
                copy_bytes(src, dst, st.st_size, check)
    if destination.stat().st_size > MAX_ARCHIVE:
        raise ValueError("Dense archive exceeds LAN size limit")


def unpack(archive_path, destination, kind, check=lambda: None):
    destination.mkdir()
    with ZipFile(archive_path) as archive:
        entries = archive.infolist()
        names = {entry.filename for entry in entries}
        if len(entries) > MAX_FILES + 3 or len({n.casefold() for n in names}) != len(entries):
            raise ValueError("Too many or duplicate archive entries")
        if kind == "job":
            if "job.json" not in names or any(
                n != "job.json" and not n.startswith(("workspace/images/", "workspace/sparse/"))
                for n in names):
                raise ValueError("Unexpected job files")
        elif kind == "shard-job":
            required = {"job.json","plan.json","assignment.json"}
            if not required <= names or any(n not in required and
                    not n.startswith(("workspace/images/","workspace/sparse/")) for n in names):
                raise ValueError("Unexpected shard job files")
        elif kind == "shard-cached-job":
            if names != {"job.json","plan.json","assignment.json"}:
                raise ValueError("Unexpected cached shard job files")
        elif kind == "shard-result":
            import re
            if "shard.json" not in names or not 2 <= len(names) <= 1025 or any(
                    n != "shard.json" and not re.fullmatch(r"maps/depth[0-9]{4,10}\.dmap",n)
                    for n in names):
                raise ValueError("Unexpected shard result files")
        elif kind != "result" or names != {"result.json", "dense.ply"}:
            raise ValueError("Unexpected result files")
        if sum(e.file_size for e in entries) > MAX_ARCHIVE:
            raise ValueError("Dense archive exceeds LAN size limit")
        for entry in entries:
            check()
            name = safe_name(entry.filename)
            mode = (entry.external_attr >> 16) & 0o170000
            if entry.is_dir() or mode not in (0, stat.S_IFREG) or entry.compress_type != ZIP_STORED or entry.file_size != entry.compress_size:
                raise ValueError("Unsupported dense archive entry")
            target = destination.joinpath(*name.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as src, target.open("xb") as dst:
                copy_bytes(src, dst, entry.file_size, check)


def capability(pairing):
    buffer = io.BytesIO()
    NodeClient(pairing).request(DENSE_HEALTH, None, buffer, max_response=4096)
    result = json.loads(buffer.getvalue())
    if not isinstance(result, dict) or result.get("protocol") != 1:
        raise NodeError("Incompatible dense node")
    return result


def submit(job, destination, pairing, check=lambda: None):
    job = job.resolve()
    dest = new_destination(destination, job)
    manifest = read_job(job)
    check()
    print("Этап LAN: Проверка доступности второго ПК", flush=True)
    health = capability(pairing)
    if not health.get("enabled"):
        raise NodeError("Dense processing is not enabled on the second PC")
    client = NodeClient(pairing)
    with TemporaryDirectory(prefix=".dense-lan-", dir=dest.parent) as temp:
        root = Path(temp)
        request, response = root / "request.zip", root / "response.zip"
        entries = [("job.json", job / "job.json")]
        entries.extend(("workspace/" + name, path) for name, path in workspace_files(job / "workspace"))
        print("Этап LAN: Упаковка задания", flush=True)
        archive_files(request, entries, check)
        done = Event()
        cancelled = []

        def watch():
            while not done.wait(0.2):
                try:
                    check()
                except Exception as exc:
                    cancelled.append(exc)
                    client.stop()
                    return

        watcher = Thread(target=watch, daemon=True)
        watcher.start()
        try:
            print("Этап LAN: Передача и ожидание расчёта второго ПК", flush=True)
            with response.open("xb") as stream:
                client.request(DENSE_PATH, request, stream, max_response=MAX_ARCHIVE,
                               request_timeout=REQUEST_TIMEOUT, max_upload=MAX_ARCHIVE)
        finally:
            done.set()
            watcher.join()
            if cancelled:
                raise cancelled[0]
        check()
        stage = root / "result"
        print("Этап LAN: Проверка полученного облака", flush=True)
        unpack(response, stage, "result", check)
        report = verify_result(job, stage, check)
        if report["job_id"] != manifest["job_id"]:
            raise NodeError("Unexpected dense job identity")
        publish_directory(stage, dest)
    return report


def serve(handler):
    if not handler.allowed(DENSE_PATH):
        return
    if handler.server.dense_engine is None:
        handler.send_error(503, "Dense processing disabled")
        return
    try:
        length = int(handler.headers.get("Content-Length", "-1"))
        if not 0 < length <= MAX_ARCHIVE:
            raise ValueError
    except ValueError:
        handler.send_error(413)
        return
    with TemporaryDirectory(prefix="spatial-dense-node-") as temp:
        root = Path(temp)
        archive = root / "request.zip"
        job, result = root / "job", root / "result"
        cancel_file = root / "cancel"
        done = Event()
        try:
            with archive.open("xb") as stream:
                copy_bytes(handler.rfile, stream, length)
            unpack(archive, job, "job")
            archive.unlink()
            read_job(job)
        except Exception as exc:
            print(f"Dense upload rejected: {exc}", flush=True)
            handler.send_error(400)
            return

        def watch():
            while not done.wait(0.2):
                try:
                    readable, _, _ = select.select([handler.connection], [], [], 0)
                    if readable:
                        cancel_file.touch()
                        return
                except (OSError, ValueError):
                    cancel_file.touch()
                    return

        watcher = Thread(target=watch, daemon=True)
        watcher.start()
        try:
            print("Dense job started", flush=True)
            execute_job(job, result, handler.server.dense_engine, handler.server.threads, cancel_file)
            response = root / "response.zip"
            def check():
                if cancel_file.exists():
                    raise NodeError("Dense client disconnected")
            archive_files(response, [(n, result / n) for n in ("result.json", "dense.ply")], check)
            check()
            handler.begin_response(response.stat().st_size)
            with response.open("rb") as stream:
                copy_bytes(stream, handler.wfile, response.stat().st_size, check)
            print("Dense job returned", flush=True)
        except Exception as exc:
            print(f"Dense job failed: {exc}", flush=True)
            if not cancel_file.exists():
                try:
                    handler.send_error(500)
                except OSError:
                    pass
        finally:
            done.set()
            watcher.join()
