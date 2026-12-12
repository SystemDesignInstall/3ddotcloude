"""Controlled dense-only comparison on a shared calibrated COLMAP workspace."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import tempfile

from dense_comparison import compare_points, read_dense_xyz
from hip_dense_replay import copy_configs, replay
from portable_dense import (canonical, copy_workspace, create_job, execute_job,
                            new_destination, sha_file, verify_result)
from reconstruct import MAX_THREADS, OPENMVS_QUALITY, check_cancel
from texture_worker import inspect_workspace


def run_opencl(source, destination, colmap, *, threads, resolution, iterations,
               cancel_file, log):
    import colmap_cl_backend as backend
    colmap = colmap.resolve(strict=True)
    env = backend.backend_environment(colmap)
    backend.verify_backend(colmap, env)
    device = backend.select_target_gpu()
    check = lambda: check_cancel(cancel_file)
    def runner(args, cwd, cancel):
        backend.run_program(args, cwd, env, log, check,
                            device if args[1] == "patch_match_stereo" else None)
    result = replay(source, destination, colmap, gpu_index=device["colmap_gpu_index"],
                    max_image_size=resolution, threads=threads, iterations=iterations,
                    geometric=False, cancel_file=cancel_file, runner=runner,
                    backend_kind="opencl")
    return result, device


def validate_gpu(report, expected, destination, check):
    if (report.get("input_files") != expected
            or report.get("input_identity") != hashlib.sha256(canonical(expected)).hexdigest()):
        raise ValueError("GPU replay did not use the same camera/image/config snapshot")
    if sha_file(destination / "dense.ply", check) != report.get("output"):
        raise ValueError("GPU cloud checksum mismatch")
    for key in ("patch_match_seconds", "stereo_fusion_seconds", "elapsed_seconds"):
        value = report.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError("Missing or invalid GPU stage timing")
    return report


def benchmark(workspace, output, openmvs, hip=None, opencl=None, *, threads=16,
              quality="fast", gpu_index=0, iterations=3, relative_tolerance=.01,
              min_overlap=.95, cancel_file=None):
    if hip is None and opencl is None:
        raise ValueError("Specify at least one external COLMAP GPU engine")
    if type(threads) is not int or not 1 <= threads <= MAX_THREADS or quality not in OPENMVS_QUALITY:
        raise ValueError("Invalid threads or quality")
    if type(gpu_index) is not int or not 0 <= gpu_index <= 63 or type(iterations) is not int or not 1 <= iterations <= 20:
        raise ValueError("Invalid GPU index or iterations")
    if not math.isfinite(relative_tolerance) or not 0 < relative_tolerance <= 1 or not math.isfinite(min_overlap) or not 0 < min_overlap <= 1:
        raise ValueError("Invalid geometry comparison thresholds")
    source = inspect_workspace(Path(workspace))["workspace"]
    openmvs = Path(openmvs).resolve(strict=True)
    dest = new_destination(Path(output), source)
    if dest.is_relative_to(openmvs) or openmvs.is_relative_to(dest):
        raise ValueError("Output must be separate from OpenMVS")
    cancel_file = Path(cancel_file).resolve() if cancel_file else None
    check = lambda: check_cancel(cancel_file)
    _, resolution = OPENMVS_QUALITY[quality]
    check()
    dest.mkdir(exist_ok=False)
    with tempfile.TemporaryDirectory(prefix=".dense-benchmark-", dir=dest) as temp:
        snapshot = Path(temp) / "snapshot"
        files = copy_workspace(source, snapshot, check)
        names = {k[len("images/"):] for k in files if k.startswith("images/")}
        configs = copy_configs(source, snapshot, names, check)
        expected = {**files, **configs}
        job = Path(temp) / "cpu-job"
        manifest = create_job(snapshot, job, quality, check)
        if manifest["files"] != files:
            raise ValueError("CPU job camera/image snapshot mismatch")
        cpu_dir = dest / "cpu"
        cpu = execute_job(job, cpu_dir, openmvs, threads, cancel_file)
        if verify_result(job, cpu_dir, check) != cpu:
            raise ValueError("CPU result mismatch")
        reference = read_dense_xyz(cpu_dir / "dense.ply")
        if len(reference) != cpu["point_count"]:
            raise ValueError("CPU cloud point count mismatch")
        rows = []
        clouds = {}
        for label, engine in (("hip", hip), ("opencl", opencl)):
            if engine is None:
                continue
            check()
            folder = dest / label
            device = None
            if label == "hip":
                report = replay(snapshot, folder, Path(engine), gpu_index=gpu_index,
                                max_image_size=resolution, threads=threads, iterations=iterations,
                                geometric=False, cancel_file=cancel_file)
            else:
                report, device = run_opencl(snapshot, folder, Path(engine), threads=threads,
                                            resolution=resolution, iterations=iterations,
                                            cancel_file=cancel_file, log=dest / "opencl.log")
            validate_gpu(report, expected, folder, check)
            settings = report.get("settings", {})
            if (settings.get("max_image_size") != resolution or settings.get("threads") != threads
                    or settings.get("iterations") != iterations or settings.get("geometric") is not False):
                raise ValueError("GPU replay settings mismatch")
            candidate = read_dense_xyz(folder / "dense.ply")
            if len(candidate) != report.get("point_count"):
                raise ValueError("GPU cloud point count mismatch")
            metrics = compare_points(reference, candidate, relative_tolerance=relative_tolerance,
                                     min_overlap=min_overlap)
            validate_gpu(report, expected, folder, check)
            clouds[label] = candidate
            rows.append({"engine": label, "device_log_verified": device is not None,
                         "device": device, "report": report, "geometry_vs_cpu": metrics,
                         "patch_plus_fusion_seconds": report["patch_match_seconds"] + report["stereo_fusion_seconds"]})
        cross = None
        if "hip" in clouds and "opencl" in clouds:
            cross = compare_points(clouds["hip"], clouds["opencl"],
                                   relative_tolerance=relative_tolerance, min_overlap=min_overlap)
        if verify_result(job, cpu_dir, check) != cpu:
            raise ValueError("CPU cloud changed during comparison")
        check()
        summary = {"schema": "spatial.photo.dense-benchmark.v1", "status": "complete",
                   "camera_image_identity": hashlib.sha256(canonical(files)).hexdigest(),
                   "gpu_config_identity": hashlib.sha256(canonical(configs)).hexdigest(),
                   "input_file_count": len(files), "quality": quality, "max_image_size": resolution,
                   "threads": threads, "gpu_iterations": iterations, "gpu_geometric": False,
                   "cpu": cpu, "gpu": rows, "opencl_vs_hip": cross,
                   "limitations": ["One run per backend; repeat independently to assess variability.",
                       "Same camera/image bytes, not identical algorithms or effective resolutions.",
                       "OpenMVS densify includes fusion; COLMAP patch and fusion are separately timed.",
                       "No SfM, mesh or texturing; no speed ratio or automatic winner.",
                       "HIP execution not device-certified; OpenCL requires matching device logs.",
                       "Point agreement in source coordinates, not metric accuracy or ground truth.",
                       "Binary PLY only, up to 5 million points per cloud; OS caches and ambient load uncontrolled."]}
        # Keep worker results and logs for diagnosis, but publish summary only on complete comparison.
        tmp_summary = dest / "comparison.json.tmp"
        tmp_summary.write_bytes(canonical(summary))
        tmp_summary.replace(dest / "comparison.json")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--openmvs-dir", type=Path, required=True)
    parser.add_argument("--hip", type=Path)
    parser.add_argument("--opencl", type=Path)
    parser.add_argument("--threads", type=int, default=16)
    parser.add_argument("--quality", choices=OPENMVS_QUALITY, default="fast")
    parser.add_argument("--gpu-index", type=int, default=0)
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--relative-tolerance", type=float, default=.01)
    parser.add_argument("--min-overlap", type=float, default=.95)
    parser.add_argument("--cancel-file", type=Path)
    args = parser.parse_args(argv)
    try:
        benchmark(args.workspace, args.output, args.openmvs_dir, args.hip, args.opencl,
                  threads=args.threads, quality=args.quality, gpu_index=args.gpu_index,
                  iterations=args.iterations, relative_tolerance=args.relative_tolerance,
                  min_overlap=args.min_overlap, cancel_file=args.cancel_file)
        print(f"Dense comparison saved: {args.output / 'comparison.json'}", flush=True)
        return 0
    except Exception as exc:
        parser.exit(1, f"Dense benchmark stopped: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
