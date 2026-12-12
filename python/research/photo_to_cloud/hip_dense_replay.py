"""Replay native COLMAP dense stereo on an existing undistorted workspace."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import stat
import tempfile
import time

from portable_dense import (canonical, copy_workspace, new_destination,
                            publish_directory, sha_file)
from reconstruct import (MAX_THREADS, ReconstructionError, check_cancel,
                         ply_vertex_count, run_program, save_report)
from texture_worker import inspect_workspace, TextureError

MAX_CONFIG = 16 * 1024 * 1024


def copy_configs(source, workspace, image_names, check):
    """Copy only COLMAP configuration, never old depth maps or normals."""
    stereo = source / "stereo"
    st = stereo.lstat()
    if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
        raise ValueError("Invalid stereo directory")
    target = workspace / "stereo"
    target.mkdir()
    entries = {}
    configs = {}
    for name in ("patch-match.cfg", "fusion.cfg"):
        path = stereo / name
        st = path.lstat()
        if (not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400
                or st.st_size > MAX_CONFIG):
            raise ValueError(f"Invalid COLMAP configuration: {name}")
        check()
        with path.open("rb") as stream:
            data = stream.read(MAX_CONFIG + 1)
        if len(data) > MAX_CONFIG:
            raise ValueError("Configuration exceeds size limit")
        lines = [line.strip() for line in data.decode("utf-8").splitlines() if line.strip()]
        if not lines:
            raise ValueError(f"Empty COLMAP configuration: {name}")
        configs[name] = lines
        (target / name).write_bytes(data)
        entries["stereo/" + name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    patch = configs["patch-match.cfg"]
    if len(patch) % 2:
        raise ValueError("Invalid patch-match.cfg image/source pairs")
    refs = patch[::2]
    if len(set(refs)) != len(refs) or not set(refs) <= image_names:
        raise ValueError("Unknown or repeated reference image")
    for line in patch[1::2]:
        tokens = [s.strip() for s in line.split(",")]
        if tokens == ["__all__"]:
            continue
        if len(tokens) == 2 and tokens[0] == "__auto__" and tokens[1].isdigit():
            if 1 <= int(tokens[1]) <= 100000:
                continue
        if not set(tokens) <= image_names or not tokens:
            raise ValueError("Unknown source image in patch-match.cfg")
    fusion = configs["fusion.cfg"]
    if not set(fusion) <= set(refs) or len(set(fusion)) != len(fusion):
        raise ValueError("Unknown or repeated fusion image")
    for name in ("depth_maps", "normal_maps", "consistency_graphs"):
        (target / name).mkdir()
    return entries


def replay(source: Path, destination: Path, colmap: Path, *, gpu_index: int = 0,
           max_image_size: int = 1600, threads: int = 8, iterations: int = 5,
           geometric: bool = True, cancel_file: Path | None = None,
           runner=run_program, backend_kind: str = "hip") -> dict:
    """Run on a private copy. Successful execution alone does not certify HIP."""
    if backend_kind not in {"hip", "opencl"}:
        raise ValueError("Unknown COLMAP replay backend")
    if backend_kind == "opencl" and (runner is run_program or geometric):
        raise ValueError("OpenCL requires its device-checking runner and photometric mode")
    max_gpu_index = 2147483647 if backend_kind == "opencl" else 63
    if (type(gpu_index) is not int or not 0 <= gpu_index <= max_gpu_index
            or not 320 <= max_image_size <= 8192
            or not 1 <= threads <= MAX_THREADS or not 1 <= iterations <= 20):
        raise ValueError("Invalid GPU index, resolution, threads or iteration count")
    source = inspect_workspace(source)["workspace"]
    colmap = colmap.expanduser().resolve(strict=True)
    if not colmap.is_file() or colmap.suffix.lower() in {".bat", ".cmd"}:
        raise ValueError("Choose a trusted native COLMAP executable")
    destination = new_destination(destination, source)
    if cancel_file is not None:
        cancel_file = cancel_file.absolute()
    check = lambda: check_cancel(cancel_file)
    check()
    started = time.monotonic()
    exe_record = sha_file(colmap, check)
    with tempfile.TemporaryDirectory(prefix=".colmap-replay-", dir=destination.parent) as temp:
        root = Path(temp)
        work = root / "workspace"
        entries = copy_workspace(source, work, check)
        image_names = {name[len("images/"):] for name in entries if name.startswith("images/")}
        entries.update(copy_configs(source, work, image_names, check))
        copy_seconds = time.monotonic() - started
        stage = root / "result"
        stage.mkdir()
        cloud = stage / "dense.ply"
        shared = ["--workspace_path", str(work), "--workspace_format", "COLMAP"]
        patch_args = ["--PatchMatchStereo.gpu_index", str(gpu_index),
                      "--PatchMatchStereo.max_image_size", str(max_image_size),
                      "--PatchMatchStereo.num_iterations", str(iterations),
                      "--PatchMatchStereo.geom_consistency", "1" if geometric else "0"]
        fusion_args = ["--input_type", "geometric" if geometric else "photometric",
                       "--StereoFusion.num_threads", str(threads),
                       "--StereoFusion.max_image_size", str(max_image_size)]
        check()
        t = time.monotonic()
        runner([str(colmap), "patch_match_stereo", *shared, *patch_args], work, cancel_file)
        patch_seconds = time.monotonic() - t
        check()
        t = time.monotonic()
        runner([str(colmap), "stereo_fusion", *shared, *fusion_args,
                "--output_path", str(cloud)], work, cancel_file)
        fusion_seconds = time.monotonic() - t
        check()
        points = ply_vertex_count(cloud)
        if points < 1:
            raise ReconstructionError("Empty dense cloud")
        if sha_file(colmap, check) != exe_record:
            raise ValueError("COLMAP executable changed during run")
        report = {
            "schema": "spatial.photo.colmap-dense-replay.v1",
            "backend": f"external COLMAP; {backend_kind.upper()} requested, GPU execution not certified by replay",
            "gpu_verified": False,
            "executable": exe_record,
            "input_files": entries,
            "input_identity": hashlib.sha256(canonical(entries)).hexdigest(),
            "settings": {"gpu_index": gpu_index, "max_image_size": max_image_size,
                         "threads": threads, "iterations": iterations, "geometric": geometric},
            "patch_match_seconds": patch_seconds,
            "stereo_fusion_seconds": fusion_seconds,
            "prepare_seconds": copy_seconds,
            "point_count": points,
            "output": sha_file(cloud, check),
            "coordinate_frame": "source workspace camera frame",
            "metric_scale_verified": False,
            "elapsed_seconds": time.monotonic() - started,
        }
        save_report(stage / "report.json", report)
        check()
        publish_directory(stage, destination)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--colmap", type=Path, required=True)
    parser.add_argument("--gpu-index", type=int, default=0)
    parser.add_argument("--max-image-size", type=int, default=1600)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--photometric", action="store_true")
    parser.add_argument("--cancel-file", type=Path)
    args = parser.parse_args()
    try:
        report = replay(args.workspace, args.output, args.colmap,
                        gpu_index=args.gpu_index, max_image_size=args.max_image_size,
                        threads=args.threads, iterations=args.iterations,
                        geometric=not args.photometric, cancel_file=args.cancel_file)
    except (OSError, ValueError, ReconstructionError, TextureError) as exc:
        parser.exit(1, f"Dense replay failed: {exc}\n")
    print(json.dumps({k: v for k, v in report.items() if k != "input_files"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
