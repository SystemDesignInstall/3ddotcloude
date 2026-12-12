"""Experimental OpenMVS v2.4 depth checkpoint and fusion in a shared camera frame.

The export stage computes the entire calibrated scene, including the native
geometric consistency iterations. No camera sharding or network scheduling here.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import stat
import struct
import tempfile
import time

from portable_dense import (MAX_BYTES, MAX_FILES, RESULT_SCHEMA, canonical, copy_workspace,
                            load_manifest, new_destination, publish_directory, read_job, sha_file)
from reconstruct import MAX_THREADS, OPENMVS_QUALITY, check_cancel, executable, ply_vertex_count, run_program
from texture_worker import inspect_workspace

SCHEMA = "spatial.photo.depth-checkpoint.openmvs-2.4.v1"
NAME = re.compile(r"depth(\d{4,10})\.dmap")
HEADER = struct.Struct("<2sBBIIIIff")
MAX_PIXELS = 100_000_000


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Truncated depth map")
    return data


def inspect_dmap(path):
    match = NAME.fullmatch(path.name)
    st = path.lstat()
    if not match or not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
        raise ValueError("Invalid depth-map filename or file type")
    with path.open("rb") as stream:
        magic, flags, padding, iw, ih, w, h, near, far = HEADER.unpack(read_exact(stream, HEADER.size))
        if (magic != b"DR" or not flags & 1 or flags & ~15
                or not 0 < w <= iw or not 0 < h <= ih or w*h > MAX_PIXELS
                or not math.isfinite(near) or not math.isfinite(far) or near < 0 or far < near):
            raise ValueError("Invalid depth-map header")
        name_size, = struct.unpack("<H", read_exact(stream, 2))
        if name_size == 0:
            raise ValueError("Missing depth-map image name")
        read_exact(stream, name_size)
        n_ids, = struct.unpack("<I", read_exact(stream, 4))
        if not 1 <= n_ids <= 255:
            raise ValueError("Invalid depth-map view list")
        ids = struct.unpack("<" + "I"*n_ids, read_exact(stream, 4*n_ids))
        if ids[0] != int(match.group(1)) or len(set(ids)) != len(ids):
            raise ValueError("Depth-map camera ID mismatch")
        camera = struct.unpack("<21d", read_exact(stream, 21*8))
        if not all(math.isfinite(x) for x in camera):
            raise ValueError("Invalid camera matrices")
        bytes_per_pixel = 4 + (12 if flags & 2 else 0) + (4 if flags & 4 else 0) + (4 if flags & 8 else 0)
        if st.st_size != stream.tell() + w*h*bytes_per_pixel:
            raise ValueError("Depth-map payload size mismatch")
    return {"camera_id": ids[0], "neighbor_ids": list(ids[1:]), "width":w, "height":h, "flags":flags}


def camera_ids(workspace):
    import pycolmap
    sparse = workspace / "sparse"
    # The supported portable workspace has exactly one model. Refuse ambiguous inputs.
    candidates = [sparse, *sorted(p for p in sparse.iterdir() if p.is_dir())]
    models = [p for p in candidates if all((p / (name + ".bin")).is_file()
                                          for name in ("cameras", "images", "points3D"))]
    if len(models) != 1 or models[0] != sparse:
        raise ValueError("Depth checkpoint needs a single binary COLMAP model in workspace/sparse")
    model = pycolmap.Reconstruction(sparse)
    ids = {int(i) for i in model.reg_image_ids()}
    if len(ids) < 3 or len(ids) > MAX_FILES:
        raise ValueError("Invalid registered camera count")
    return ids


def engine_identity(openmvs_dir, check):
    interface = executable(openmvs_dir, "InterfaceCOLMAP")
    densifier = executable(openmvs_dir, "DensifyPointCloud")
    return interface, densifier, {"interface":sha_file(interface,check), "densifier":sha_file(densifier,check)}


def stage_maps(source, destination, expected_ids, check, expected=None):
    """Validate metadata and copy all maps, with hashes taken from the staged bytes."""
    paths = sorted(source.glob("*.dmap"))
    if not paths or len(paths) > MAX_FILES:
        raise ValueError("Missing or excessive depth maps")
    entries, seen, total = {}, set(), 0
    destination.mkdir(parents=True, exist_ok=True)
    for path in paths:
        check()
        if not NAME.fullmatch(path.name):
            raise ValueError("Unexpected depth-map file")
        if expected is not None and path.name not in expected:
            raise ValueError("Unexpected depth-map in checkpoint")
        # Reject links before copying. Metadata is inspected on the actual copy.
        inspect_dmap(path)
        target = destination / path.name
        with target.open("xb") as stream:
            digest = sha_file(path, check, stream)
        metadata = inspect_dmap(target)
        cid = metadata["camera_id"]
        if cid in seen or cid not in expected_ids or not set(metadata["neighbor_ids"]) <= expected_ids:
            raise ValueError("Depth-map camera inventory mismatch")
        seen.add(cid)
        entry = {**digest, **metadata}
        if expected is not None and entry != expected[path.name]:
            raise ValueError("Depth-map checksum mismatch")
        entries[path.name] = entry
        total += digest["size"]
        if total > MAX_BYTES:
            raise ValueError("Depth maps exceed checkpoint limit")
    if seen != expected_ids:
        raise ValueError(f"Incomplete depth checkpoint: {len(seen)}/{len(expected_ids)} cameras")
    if expected is not None and entries != expected:
        raise ValueError("Missing or changed depth maps")
    return entries


def run_checkpoint(job, destination, openmvs_dir, threads, cancel_file=None, *, checkpoint=None):
    job = job.resolve()
    dest = new_destination(destination, job)
    if checkpoint is not None:
        checkpoint = checkpoint.resolve()
        new_destination(dest, checkpoint)
    if not 1 <= threads <= MAX_THREADS:
        raise ValueError("Invalid thread count")
    manifest = read_job(job)
    check = lambda: check_cancel(cancel_file)
    interface, densifier, engines = engine_identity(openmvs_dir,check)
    level, resolution = OPENMVS_QUALITY[manifest["quality"]]
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=".depth-checkpoint-",dir=dest.parent) as temp:
        root = Path(temp)
        work = root / "work"
        work.mkdir()
        workspace = work / "workspace"
        copy_workspace(job / "workspace",workspace,check,manifest["files"])
        inspect_workspace(workspace)
        ids = camera_ids(workspace)
        scene = work / "scene.mvs"
        stage = root / "result"
        stage.mkdir()
        if checkpoint is not None:
            saved = load_manifest(checkpoint / "depth-report.json")
            if (saved.get("schema") != SCHEMA or saved.get("job_id") != manifest["job_id"]
                    or saved.get("quality") != manifest["quality"] or saved.get("engine_binaries") != engines
                    or saved.get("camera_ids") != sorted(ids) or not isinstance(saved.get("maps"),dict)):
                raise ValueError("Checkpoint does not match job, profile, cameras or engine executables")
            stage_maps(checkpoint / "maps",work,ids,check,saved["maps"])
        run_program([str(interface),"-i",str(workspace),"-o",str(scene),
                     "--image-folder",str(workspace/"images"),"--max-threads",str(threads)],work,cancel_file)
        if not scene.is_file():
            raise ValueError("Missing OpenMVS scene")
        dense_started = time.monotonic()
        # A completed export contains the two native geometric iterations.
        # Fusion mode 0 reuses existing dmaps, so do not repeat those iterations.
        run_program([str(densifier),"-i",str(scene),"-o",str(work/"dense.mvs"),
                     "--max-threads",str(threads),"--resolution-level",str(level),
                     "--min-resolution","320","--max-resolution",str(resolution),
                     "--postprocess-dmaps","0","--remove-dmaps","0",
                     "--geometric-iters","2" if checkpoint is None else "0",
                     "--fusion-mode","1" if checkpoint is None else "0"],work,cancel_file)
        elapsed = round(time.monotonic()-dense_started,3)
        if checkpoint is None:
            entries = stage_maps(work,stage/"maps",ids,check)
            report = {"schema":SCHEMA,"job_id":manifest["job_id"],"quality":manifest["quality"],
                      "engine_binaries":engines,"camera_ids":sorted(ids),"maps":entries,
                      "depth_map_count":len(entries),"depth_estimation_seconds":elapsed,
                      "threads":threads,"elapsed_seconds":round(time.monotonic()-started,3)}
            (stage/"depth-report.json").write_bytes(canonical(report))
        else:
            cloud = work/"dense.ply"
            points = ply_vertex_count(cloud)
            if points < 1:
                raise ValueError("Empty fused cloud")
            with (stage/"dense.ply").open("xb") as stream:
                artifact = sha_file(cloud,check,stream)
            report = {"schema":RESULT_SCHEMA,"job_id":manifest["job_id"],"quality":manifest["quality"],
                      "engine_binaries":engines,"threads":threads,"point_count":points,
                      "artifact":artifact,"depth_map_count":len(ids),"fusion_seconds":elapsed,
                      "elapsed_seconds":round(time.monotonic()-started,3),
                      "coordinate_frame":"input COLMAP model; scale unchanged",
                      "checkpoint_schema":SCHEMA}
            (stage/"result.json").write_bytes(canonical(report))
        check()
        publish_directory(stage,dest)
    return report
