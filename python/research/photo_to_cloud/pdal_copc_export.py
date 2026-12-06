"""Research LAS 1.4 / LAZ to spatially indexed COPC via a trusted PDAL CLI."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
import time

import laspy
import numpy as np

from mesh_worker import publish_without_replacement
from portable_dense import sha_file
from reconstruct import check_cancel, run_program, ReconstructionError


def inspect(path: Path, require_copc=False) -> dict:
    # Header/VLR inspection only: no whole-cloud allocation or LAZ decoding.
    # This is deliberately not a full point-by-point equivalence check.
    with laspy.open(path, read_evlrs=False) as reader:
        h = reader.header
        count = int(h.point_count)
        scales = np.asarray(h.scales, dtype=float)
        offsets = np.asarray(h.offsets, dtype=float)
        mins, maxs = np.asarray(h.mins), np.asarray(h.maxs)
        if (count < 1 or str(h.version) != "1.4" or h.point_format.id not in (6, 7, 8)
                or not np.isfinite(np.r_[scales, offsets, mins, maxs]).all()
                or np.any(scales <= 0) or np.any(mins > maxs)):
            raise ValueError("Expected finite nonempty LAS 1.4 point format 6, 7 or 8")
        vlrs = h.vlrs
        has_copc = bool(vlrs and vlrs[0].user_id == "copc" and vlrs[0].record_id == 1)
        if require_copc and (not has_copc or not h.are_points_compressed):
            raise ValueError("PDAL output is not a compressed COPC header")
        crs = []
        for v in vlrs:
            if v.user_id == "LASF_Projection" and v.record_id in (2111, 2112, 34735, 34736, 34737):
                import hashlib
                crs.append((v.record_id, hashlib.sha256(v.record_data_bytes()).hexdigest()))
        return {"points": count, "point_format": h.point_format.id,
                "dimensions": sorted(h.point_format.dimension_names),
                "scales": scales.tolist(), "offsets": offsets.tolist(),
                "mins": mins.tolist(), "maxs": maxs.tolist(),
                "crs_vlrs": sorted(crs), "copc": has_copc,
                "compressed": bool(h.are_points_compressed)}


def verify_headers(before, after):
    for key in ("points", "point_format", "dimensions", "scales", "offsets"):
        if before[key] != after[key]:
            raise ValueError(f"COPC changed {key}; export rejected")
    # No reprojection requested. Allow floating point representation noise only.
    for key in ("mins", "maxs"):
        a, b = np.asarray(before[key]), np.asarray(after[key])
        tolerance = np.minimum(np.asarray(before["scales"]) * .01,
                               np.maximum(np.abs(np.spacing(a)) * 4, 1e-12))
        if np.any(np.abs(a - b) > tolerance):
            raise ValueError(f"COPC changed {key}; export rejected")
    # Fail closed if CRS metadata changes; semantically equivalent rewritten
    # CRS strings may be rejected in this research adapter.
    if before["crs_vlrs"] != after["crs_vlrs"]:
        raise ValueError("COPC changed CRS VLRs; export rejected")


def export_copc(source: Path, output: Path, pdal: Path, *, threads=8,
                cancel_file=None, runner=run_program, inspector=inspect) -> dict:
    if type(threads) is not int or not 1 <= threads <= 64:
        raise ValueError("Threads must be in 1..64")
    source = source.expanduser().resolve(strict=True)
    pdal = pdal.expanduser().resolve(strict=True)
    output = output.expanduser().absolute()
    if (source.suffix.lower() not in (".las", ".laz")
            or not source.is_file() or not pdal.is_file()
            or pdal.suffix.lower() in (".bat", ".cmd")
            or not output.name.lower().endswith(".copc.laz")):
        raise ValueError("Choose LAS/LAZ, a native PDAL executable and a .copc.laz output")
    if output.exists() or output.is_symlink() or output.resolve() == source:
        raise FileExistsError("Output must be a new file")
    if not output.parent.is_dir():
        raise ValueError("Output directory must exist")
    if cancel_file is not None:
        cancel_file = Path(cancel_file).absolute()
    check = lambda: check_cancel(cancel_file)
    check()
    started = time.monotonic()
    before = inspector(source)
    if before["copc"]:
        raise ValueError("Input is already COPC")
    source_record = sha_file(source, check)
    engine_record = sha_file(pdal, check)
    with tempfile.TemporaryDirectory(prefix=".spatial-copc-", dir=output.parent) as temp:
        work = Path(temp)
        candidate = work / "output.copc.laz"
        # JSON pipeline with fixed stages; no shell, arbitrary stage injection,
        # CRS assignment, coordinate transformation or decimation.
        pipeline = [
            {"type": "readers.las", "filename": str(source)},
            {"type": "writers.copc", "filename": str(candidate),
             "forward": "all", "extra_dims": "all", "threads": threads},
        ]
        config = work / "pipeline.json"
        config.write_text(json.dumps(pipeline), encoding="utf-8")
        t = time.monotonic()
        runner([str(pdal), "pipeline", str(config)], work, cancel_file)
        engine_seconds = time.monotonic() - t
        check()
        if not candidate.is_file() or candidate.stat().st_size == 0:
            raise ValueError("PDAL did not create an output")
        after = inspector(candidate, require_copc=True)
        verify_headers(before, after)
        if sha_file(source, check) != source_record or sha_file(pdal, check) != engine_record:
            raise ValueError("Input or engine changed during export")
        report = {"schema": "spatial.research.copc-export.v1",
                  "backend": "PDAL writers.copc",
                  "validation": "header_only_not_pointwise_validated",
                  "source": source_record, "output": sha_file(candidate, check),
                  "engine": engine_record, "threads": threads,
                  "before": before, "after": after,
                  "engine_seconds": engine_seconds,
                  "elapsed_seconds": time.monotonic() - started,
                  "metric_scale_verified": False}
        check()
        publish_without_replacement(candidate, output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pdal", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--cancel-file", type=Path)
    args = parser.parse_args()
    try:
        report = export_copc(args.input, args.output, args.pdal,
                             threads=args.threads, cancel_file=args.cancel_file)
    except (OSError, ValueError, ReconstructionError, laspy.errors.LaspyException) as exc:
        parser.exit(1, f"COPC export failed: {exc}\n")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
