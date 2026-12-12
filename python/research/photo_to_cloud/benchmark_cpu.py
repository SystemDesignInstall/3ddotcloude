"""Repeat the existing CPU photo-to-GLB worker under controlled settings."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

from benchmark_report import STAGES, compare, dataset_identity, read_json, summarize_run
from lan_features import PAIRING_ENV
from reconstruct import MAX_THREADS, OPENMVS_QUALITY, executable, check_cancel


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            digest.update(block)
    return digest.hexdigest()


def engine_identity(openmvs):
    return {name: sha256_file(executable(openmvs, name)) for name in
            ("InterfaceCOLMAP", "DensifyPointCloud", "ReconstructMesh", "TextureMesh")}


def worker_prefix():
    if getattr(sys, "frozen", False):
        return [sys.executable, "--model-worker"]
    return [sys.executable, "-u", str(Path(__file__).with_name("model_worker.py"))]


def validate_run(folder, names, threads, quality):
    row = summarize_run(folder, names)
    report = read_json(folder / "report.json")
    level, resolution = OPENMVS_QUALITY[quality]
    settings = report.get("dense_settings", {})
    if (row["mode"] != "dense-cpu" or row["threads"] != threads or row["profile"] != quality
            or settings.get("profile") != quality or settings.get("resolution_level") != level
            or settings.get("max_resolution_px") != resolution or settings.get("min_resolution_px") != 320
            or row["feature_cache"] != "disabled" or row["matching_cache"] != "disabled"
            or row["lan"] is not None
            or (row["matching_strategy"] or {}).get("requested") != "exhaustive"
            or (row["matching_strategy"] or {}).get("effective") != "exhaustive"):
        raise ValueError(f"Run settings differ from CPU benchmark contract: {folder}")
    if not row["registered_images"] or not row["dense_points"] or not row["mesh_faces"]:
        raise ValueError(f"Missing reconstructed geometry: {folder}")
    return row


def sweep(images, output, openmvs, threads, repeats=2, quality="fast", cancel_file=None):
    images, output, openmvs = (Path(x).expanduser().resolve() for x in (images, output, openmvs))
    if (len(threads) < 2 or len(set(threads)) != len(threads)
            or any(type(t) is not int or not 1 <= t <= MAX_THREADS for t in threads)):
        raise ValueError("Provide at least two distinct thread counts in 1..64")
    if type(repeats) is not int or not 1 <= repeats <= 10 or quality not in OPENMVS_QUALITY:
        raise ValueError("Invalid repeat count or quality")
    if output.exists() or output.is_relative_to(images) or output.is_relative_to(openmvs):
        raise ValueError("Choose a new output directory outside input and engine directories")
    cancel_file = Path(cancel_file).expanduser().resolve() if cancel_file else None
    if cancel_file and cancel_file.is_relative_to(images):
        raise ValueError("Cancel file must be outside input images")
    check_cancel(cancel_file)
    identity = dataset_identity(images)
    engines = engine_identity(openmvs)
    environment = os.environ.copy()
    environment.pop(PAIRING_ENV, None)
    output.mkdir(parents=True, exist_ok=False)
    runs, measured = [], []

    def check_identity():
        if dataset_identity(images) != identity:
            raise ValueError("Input image bytes or names changed during sweep")
        if engine_identity(openmvs) != engines:
            raise ValueError("OpenMVS executable bytes changed during sweep")

    for repeat in range(1, repeats + 1):
        # Reverse alternate rounds to reduce fixed-order bias; OS caches are not flushed.
        order = threads if repeat % 2 else list(reversed(threads))
        for count in order:
            check_cancel(cancel_file)
            check_identity()
            folder = output / f"r{repeat:02d}-t{count:02d}"
            command = worker_prefix() + ["--images", str(images), "--output", str(folder),
                "--openmvs-dir", str(openmvs), "--threads", str(count),
                "--quality", quality, "--matching-strategy", "exhaustive"]
            if cancel_file:
                command += ["--cancel-file", str(cancel_file)]
            print(f"CPU benchmark round {repeat}/{repeats}: {count} threads", flush=True)
            with (output / (folder.name + ".log")).open("wb") as log:
                result = subprocess.run(command, env=environment, stdout=log,
                                        stderr=subprocess.STDOUT, check=False)
            check_cancel(cancel_file)
            if result.returncode:
                raise RuntimeError(f"Worker failed ({result.returncode}): {folder.name}.log")
            check_identity()
            row = validate_run(folder, identity[1], count, quality)
            runs.append(folder)
            measured.append({"round": repeat, **row})

    compare(images, runs, output / "comparison")
    check_identity()
    groups = []
    for count in threads:
        rows = [r for r in measured if r["threads"] == count]
        medians = {}
        for key in STAGES:
            values = [r[key] for r in rows if r[key] is not None]
            medians[key] = statistics.median(values) if len(values) == repeats else None
        groups.append({"threads": count, "samples": len(rows), "median_seconds": medians,
                       "registered_images": [r["registered_images"] for r in rows],
                       "dense_points": [r["dense_points"] for r in rows],
                       "mesh_faces": [r["mesh_faces"] for r in rows]})
    summary = {"schema": "spatial.photo.cpu-sweep.v1", "status": "complete",
               "dataset_sha256_before_after_each_run": identity[0], "input_count": len(identity[1]),
               "openmvs_executable_sha256": engines, "quality": quality, "repeats": repeats,
               "groups": groups, "runs": measured,
               "limitations": ["CPU OpenMVS full-model path only; no GPU or RealityScan comparison.",
                   "Image and executable bytes checked at run boundaries; not immutable snapshots.",
                   "No application cache or LAN node; OS caches are not flushed.",
                   "Stage durations may overlap; medians do not establish equal geometric quality.",
                   "No automatic winner; compare registration, residuals and geometry before choosing threads.",
                   "DLLs, Python dependencies, driver state and ambient workload are not hashed or controlled."]}
    (output / "sweep.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
                                      + "\n", encoding="utf-8")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--openmvs-dir", required=True, type=Path)
    parser.add_argument("--threads", nargs="+", type=int, default=[16, 24, 32])
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--quality", choices=OPENMVS_QUALITY, default="fast")
    parser.add_argument("--cancel-file", type=Path)
    args = parser.parse_args(argv)
    try:
        sweep(args.images, args.output, args.openmvs_dir, args.threads,
              args.repeats, args.quality, args.cancel_file)
        print(f"CPU benchmark complete: {args.output / 'sweep.json'}", flush=True)
        return 0
    except Exception as exc:
        print(f"CPU benchmark stopped: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
