"""Portable, single-scene OpenMVS dense job (manual transport, no LAN scheduling).

Only calibrated undistorted images and sparse model are transferred. The worker
rebuilds the OpenMVS scene locally and returns a PLY in the original camera frame.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import os
from pathlib import Path
import shutil
import stat
import tempfile
import time

from reconstruct import (MAX_THREADS, OPENMVS_QUALITY, ReconstructionCancelled,
                         check_cancel, executable, ply_vertex_count, run_program)
from texture_worker import inspect_workspace

SCHEMA = "spatial.photo.portable-dense.v1"
RESULT_SCHEMA = SCHEMA + ".result"
MAX_FILES = 100000
MAX_BYTES = 1024**4
MAX_MANIFEST = 64 * 1024**2
CHUNK = 1024**2


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha_file(path, check, target=None):
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        while True:
            check()
            block = source.read(CHUNK)
            if not block:
                break
            size += len(block)
            if size > MAX_BYTES:
                raise ValueError("File exceeds portable job size limit")
            h.update(block)
            if target is not None:
                target.write(block)
    return {"size": size, "sha256": h.hexdigest()}


def workspace_files(workspace):
    """Enumerate regular input files only. Reject symlinks and Windows reparse points."""
    def safe(path):
        st = path.lstat()
        if path.is_symlink() or getattr(st, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Links and reparse points are not supported: {path}")
        return st

    files = []
    safe(workspace)
    for folder in ("images", "sparse"):
        root = workspace / folder
        if not stat.S_ISDIR(safe(root).st_mode):
            raise ValueError(f"Missing workspace directory: {root}")
        for path in root.rglob("*"):
            st = safe(path)
            if stat.S_ISDIR(st.st_mode):
                continue
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"Not a regular input file: {path}")
            relative = path.relative_to(workspace).as_posix()
            parts = path.relative_to(workspace).parts
            if any(not part or part.endswith((" ", ".")) or any(c in part for c in '<>:"\\|?*') for part in parts):
                raise ValueError(f"Nonportable path: {relative}")
            if any(part.split(".")[0].upper() in
                   {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1,10)), *(f"LPT{i}" for i in range(1,10))}
                   for part in parts):
                raise ValueError(f"Reserved path: {relative}")
            files.append((relative, path))
            if len(files) > MAX_FILES:
                raise ValueError("Too many workspace files")
    if len({name.casefold() for name, _ in files}) != len(files):
        raise ValueError("Case-insensitive workspace name collision")
    return sorted(files)


def copy_workspace(source, destination, check, expected=None):
    entries = {}
    total = 0
    for name, path in workspace_files(source):
        if expected is not None and name not in expected:
            raise ValueError(f"Unexpected input: {name}")
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            entry = sha_file(path, check, stream)
        if expected is not None and entry != expected[name]:
            raise ValueError(f"Input checksum mismatch: {name}")
        entries[name] = entry
        total += entry["size"]
        if total > MAX_BYTES:
            raise ValueError("Workspace exceeds 1 TiB")
    if expected is not None and entries != expected:
        raise ValueError("Missing or changed workspace inputs")
    return entries


def load_manifest(path):
    if path.stat().st_size > MAX_MANIFEST:
        raise ValueError("Manifest too large")
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise ValueError("Invalid manifest")
    return result


def read_job(job):
    manifest = load_manifest(job / "job.json")
    key = manifest.get("job_id")
    contract = {k: v for k, v in manifest.items() if k != "job_id"}
    if (contract.get("schema") != SCHEMA or contract.get("quality") not in OPENMVS_QUALITY
            or not isinstance(contract.get("files"), dict)
            or len(contract["files"]) > MAX_FILES
            or key != hashlib.sha256(canonical(contract)).hexdigest()):
        raise ValueError("Invalid dense job identity")
    return manifest


def new_destination(path, source):
    dest = path.expanduser().resolve()
    if dest.exists() or dest.is_relative_to(source) or source.is_relative_to(dest):
        raise ValueError("Choose a new output directory separate from the input")
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest


def publish_directory(stage, dest):
    if dest.exists():
        raise ValueError("Output directory already exists")
    os.rename(stage, dest)


def create_job(workspace, destination, quality, check=lambda: None):
    source = inspect_workspace(workspace)["workspace"]
    dest = new_destination(destination, source)
    if quality not in OPENMVS_QUALITY:
        raise ValueError("Unknown quality profile")
    with tempfile.TemporaryDirectory(prefix=".dense-job-", dir=dest.parent) as temp:
        stage = Path(temp) / "job"
        stage.mkdir()
        entries = copy_workspace(source, stage / "workspace", check)
        contract = {"schema": SCHEMA, "quality": quality, "files": entries}
        manifest = {**contract, "job_id": hashlib.sha256(canonical(contract)).hexdigest()}
        (stage / "job.json").write_bytes(canonical(manifest))
        check()
        publish_directory(stage, dest)
    return manifest


def execute_job(job, destination, openmvs_dir, threads, cancel_file=None):
    job = job.expanduser().resolve()
    dest = new_destination(destination, job)
    if not 1 <= threads <= MAX_THREADS:
        raise ValueError("Invalid thread count")
    manifest = read_job(job)
    check = lambda: check_cancel(cancel_file)
    interface = executable(openmvs_dir, "InterfaceCOLMAP")
    densifier = executable(openmvs_dir, "DensifyPointCloud")
    level, resolution = OPENMVS_QUALITY[manifest["quality"]]
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=".dense-run-", dir=dest.parent) as temp:
        root = Path(temp)
        work = root / "work"
        work.mkdir()
        workspace = work / "workspace"
        copy_workspace(job / "workspace", workspace, check, manifest["files"])
        inspect_workspace(workspace)
        scene, dense = work / "scene.mvs", work / "dense.mvs"
        run_program([str(interface), "-i", str(workspace), "-o", str(scene),
                     "--image-folder", str(workspace / "images"), "--max-threads", str(threads)],
                    work, cancel_file)
        if not scene.is_file():
            raise ValueError("OpenMVS scene was not generated")
        dense_started = time.monotonic()
        run_program([str(densifier), "-i", str(scene), "-o", str(dense),
                     "--max-threads", str(threads), "--resolution-level", str(level),
                     "--min-resolution", "320", "--max-resolution", str(resolution)],
                    work, cancel_file)
        densify_seconds = round(time.monotonic() - dense_started, 3)
        cloud = work / "dense.ply"
        points = ply_vertex_count(cloud)
        if points < 1:
            raise ValueError("Empty dense cloud")
        stage = root / "result"
        stage.mkdir()
        with (stage / "dense.ply").open("xb") as stream:
            artifact = sha_file(cloud, check, stream)
        result = {"schema": RESULT_SCHEMA, "job_id": manifest["job_id"],
                  "quality": manifest["quality"], "threads": threads, "point_count": points,
                  "artifact": artifact, "densify_seconds": densify_seconds,
                  "elapsed_seconds": round(time.monotonic() - started, 3),
                  "engine_binaries": {"interface": sha_file(interface, check),
                                      "densifier": sha_file(densifier, check)},
                  "coordinate_frame": "input COLMAP model; scale unchanged"}
        (stage / "result.json").write_bytes(canonical(result))
        check()
        publish_directory(stage, dest)
    return result


def verify_result(job, result, check=lambda: None):
    manifest = read_job(job)
    report = load_manifest(result / "result.json")
    if (report.get("schema") != RESULT_SCHEMA or report.get("job_id") != manifest["job_id"]
            or report.get("quality") != manifest["quality"]):
        raise ValueError("Result belongs to another job")
    cloud = result / "dense.ply"
    if sha_file(cloud, check) != report.get("artifact") or ply_vertex_count(cloud) != report.get("point_count"):
        raise ValueError("Result cloud checksum or point count mismatch")
    if report["point_count"] < 1:
        raise ValueError("Empty dense result")
    return report


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create")
    create.add_argument("--workspace", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    create.add_argument("--quality", choices=OPENMVS_QUALITY, default="fast")
    create.add_argument("--cancel-file", type=Path)
    execute = actions.add_parser("run")
    execute.add_argument("--job", type=Path, required=True)
    execute.add_argument("--output", type=Path, required=True)
    execute.add_argument("--openmvs-dir", type=Path, required=True)
    execute.add_argument("--threads", type=int, required=True)
    execute.add_argument("--cancel-file", type=Path)
    for action in ("depth", "fuse"):
        staged = actions.add_parser(action)
        staged.add_argument("--job", type=Path, required=True)
        staged.add_argument("--output", type=Path, required=True)
        staged.add_argument("--openmvs-dir", type=Path, required=True)
        staged.add_argument("--threads", type=int, required=True)
        staged.add_argument("--cancel-file", type=Path)
        if action == "fuse":
            staged.add_argument("--checkpoint", type=Path, required=True)
    compare = actions.add_parser("compare")
    compare.add_argument("--job", type=Path, required=True)
    compare.add_argument("--reference", type=Path, required=True)
    compare.add_argument("--candidate", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--relative-tolerance", type=float, default=.01)
    compare.add_argument("--min-overlap", type=float, default=.95)
    send = actions.add_parser("send")
    send.add_argument("--job", type=Path, required=True)
    send.add_argument("--output", type=Path, required=True)
    send.add_argument("--cancel-file", type=Path)
    health = actions.add_parser("health")
    verify = actions.add_parser("verify")
    verify.add_argument("--job", type=Path, required=True)
    verify.add_argument("--result", type=Path, required=True)
    try:
        args = parser.parse_args(argv)
        if args.action == "create":
            print("Этап LAN: Подготовка фотографий и камер", flush=True)
            report = create_job(args.workspace, args.output, args.quality, lambda: check_cancel(args.cancel_file))
        elif args.action == "run":
            report = execute_job(args.job, args.output, args.openmvs_dir, args.threads, args.cancel_file)
        elif args.action in ("depth", "fuse"):
            from depth_checkpoint import run_checkpoint
            report = run_checkpoint(args.job, args.output, args.openmvs_dir, args.threads,
                                    args.cancel_file, checkpoint=getattr(args,"checkpoint",None))
        elif args.action == "compare":
            from dense_comparison import compare_results
            report = compare_results(args.job,args.reference,args.candidate,args.output,
                                     relative_tolerance=args.relative_tolerance,min_overlap=args.min_overlap)
        elif args.action in ("send", "health"):
            from lan_features import Pairing
            from lan_dense import capability, submit
            pairing = Pairing.from_environment()
            if pairing is None:
                raise ValueError("Set SPATIAL_PHOTO_NODE to the pairing code")
            report = (capability(pairing) if args.action == "health" else
                      submit(args.job, args.output, pairing, lambda: check_cancel(args.cancel_file)))
        else:
            report = verify_result(args.job, args.result)
        print(json.dumps({k:v for k,v in report.items() if k not in ("files", "maps", "camera_ids")}, ensure_ascii=False, indent=2), flush=True)
        return 2 if args.action == "compare" and not report["passed"] else 0
    except ReconstructionCancelled:
        return 130
    except Exception as exc:
        print(f"Portable dense job failed: {exc}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
