"""Summarize measured full photo-to-GLB runs on an explicitly identified dataset."""
import argparse
import csv
import hashlib
import json
import sys
import math
from pathlib import Path

STAGES = ("image_validation_seconds", "raw_preparation_seconds", "feature_extraction_seconds",
          "feature_matching_seconds", "camera_mapping_seconds", "undistort_and_validation_seconds",
          "openmvs_interface_seconds", "densify_seconds", "stereo_fusion_seconds",
          "reconstruction_seconds", "mesh_seconds", "texture_seconds", "elapsed_seconds")


def read_json(path):
    if path.stat().st_size > 32 * 1024**2:
        raise ValueError(f"Oversized report: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def dataset_identity(images):
    from reconstruct import image_paths
    entries = []
    for path in image_paths(images):
        h = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024**2), b""):
                h.update(block)
        entries.append([path.relative_to(images).as_posix(), h.hexdigest()])
    key = hashlib.sha256(json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    return key, [row[0] for row in entries]


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return value


def summarize_run(folder, names):
    report = read_json(folder / "report.json")
    model = read_json(folder / "model-report.json")
    if report.get("status") != "succeeded" or model.get("status") != "succeeded" or model.get("stage") != "complete":
        raise ValueError(f"Run is not a successful full model: {folder}")
    if report.get("input_images") != names:
        raise ValueError(f"Different input image list: {folder}")
    if not (folder / "model.glb").is_file() or not (folder / "dense.ply").is_file():
        raise ValueError(f"Missing full-model outputs: {folder}")
    quality = report.get("reconstruction_quality", {})
    result = {
        "run": str(folder), "engine": "Spatial Photo Cloud",
        "profile": model.get("quality_profile"), "mode": report.get("mode"),
        "threads": report.get("threads"), "pycolmap": report.get("pycolmap_version"),
        "hardware": report.get("hardware"), "compute_backends": report.get("compute_backends"),
        "matching_strategy": report.get("matching_strategy"),
        "feature_cache": report.get("feature_cache", {}).get("status"),
        "matching_cache": report.get("matching_cache", {}).get("status"),
        "lan": report.get("lan_feature_extraction"),
        "registered_images": report.get("registered_images"), "input_count": len(names),
        "registered_fraction": quality.get("registered_fraction"),
        "mean_reprojection_error_px": quality.get("mean_reprojection_error_px"),
        "quality_assessment": quality.get("assessment"),
        "dense_points": report.get("point_count"), "mesh_faces": model.get("mesh_faces"),
        "glb_bytes": (folder / "model.glb").stat().st_size,
    }
    for key in STAGES:
        result[key] = number(model.get(key, report.get(key)))
    if not result["elapsed_seconds"]:
        raise ValueError(f"Missing total model duration: {folder}")
    return result


def compare(images, runs, output):
    images = Path(images).resolve()
    output = Path(output).resolve()
    if output.exists() or output.is_relative_to(images):
        raise ValueError("Choose a new report directory outside the images")
    key, names = dataset_identity(images)
    rows = [summarize_run(Path(run).resolve(), names) for run in runs]
    if not rows:
        raise ValueError("Provide at least one successful run")
    baseline = rows[0]["elapsed_seconds"]
    for row in rows:
        row["speed_ratio_vs_first"] = round(baseline / row["elapsed_seconds"], 6)
    result = {"schema": "spatial.photo.benchmark.v1", "dataset_sha256_at_report_time": key,
              "input_count": len(names), "input_names": names, "runs": rows,
              "scope": "photo-to-GLB excluding external engine installation",
              "limitations": ["Input bytes are hashed at report time; historical input equality is not proven.",
                              "Timing ratios do not establish equal quality or absolute geometric accuracy.",
                              "Stages may contain overhead; nested durations must not be summed."]}
    output.mkdir(parents=True, exist_ok=False)
    (output / "benchmark.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    fields = ["run", "profile", "threads", "registered_images", "input_count", "registered_fraction",
              "mean_reprojection_error_px", "quality_assessment", "dense_points", "mesh_faces", "glb_bytes",
              "feature_cache", "matching_cache", *STAGES, "speed_ratio_vs_first"]
    with (output / "benchmark.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return result


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", required=True, type=Path)
    parser.add_argument("--runs", required=True, nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = compare(args.images, args.runs, args.output)
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Benchmark report failed: {exc}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
