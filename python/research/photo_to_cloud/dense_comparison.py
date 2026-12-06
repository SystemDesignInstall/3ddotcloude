"""Same-frame dense reconstruction comparison; no registration or metric claims."""
from pathlib import Path
import math
import tempfile

import numpy as np
from scipy.spatial import cKDTree

from merge_clouds import read_ply, xyz
from portable_dense import canonical, new_destination, publish_directory, verify_result

SCHEMA = "spatial.photo.dense-comparison.v1"
POINT_LIMIT = 5_000_000
SAMPLE_LIMIT = 100_000


def compare_points(reference, candidate, *, relative_tolerance=.01, min_overlap=.95,
                   sample_limit=SAMPLE_LIMIT):
    a, b = np.asarray(reference,dtype=np.float64), np.asarray(candidate,dtype=np.float64)
    if any(x.ndim != 2 or x.shape[1] != 3 or len(x) < 3 or not np.isfinite(x).all()
           for x in (a,b)):
        raise ValueError("Invalid cloud coordinates")
    if (not math.isfinite(relative_tolerance) or not 0 < relative_tolerance <= 1
            or not math.isfinite(min_overlap) or not 0 < min_overlap <= 1
            or type(sample_limit) is not int or sample_limit < 1):
        raise ValueError("Invalid comparison limits")
    # Use robust reference extent rather than independently rescaling either cloud.
    lo, hi = np.quantile(a,[.01,.99],axis=0)
    extent = float(np.linalg.norm(hi-lo))
    if not math.isfinite(extent) or extent <= 0:
        raise ValueError("Degenerate reference extent")
    distance = extent*relative_tolerance

    def direction(source,target,seed):
        rng = np.random.default_rng(seed)
        points = source if len(source) <= sample_limit else source[rng.choice(len(source),sample_limit,replace=False)]
        distances,_ = cKDTree(target).query(points,k=1,workers=1)
        if not np.isfinite(distances).all():
            raise ValueError("Nonfinite nearest-neighbor distance")
        return {"samples":len(points),"median":float(np.median(distances)),
                "p95":float(np.quantile(distances,.95)),
                "rmse":float(np.sqrt(np.mean(distances**2))),
                "overlap":float(np.mean(distances<=distance))}
    ab,ba = direction(a,b,42),direction(b,a,43)
    return {"reference_points":len(a),"candidate_points":len(b),
            "candidate_to_reference_count_ratio":len(b)/len(a),
            "reference_robust_extent":extent,"distance_tolerance":distance,
            "relative_tolerance":relative_tolerance,"minimum_overlap":min_overlap,
            "reference_to_candidate":ab,"candidate_to_reference":ba,
            "passed":min(ab["overlap"],ba["overlap"])>=min_overlap}


def compare_results(job, reference, candidate, output, *, relative_tolerance=.01, min_overlap=.95):
    job, reference, candidate = [Path(p).resolve() for p in (job,reference,candidate)]
    if reference == candidate:
        raise ValueError("Choose two separate results")
    dest = new_destination(Path(output),job)
    new_destination(dest,reference)
    new_destination(dest,candidate)
    ref = verify_result(job,reference)
    cand = verify_result(job,candidate)
    a,_,_ = read_ply(reference/"dense.ply",POINT_LIMIT)
    b,_,_ = read_ply(candidate/"dense.ply",POINT_LIMIT)
    metrics = compare_points(xyz(a),xyz(b),relative_tolerance=relative_tolerance,min_overlap=min_overlap)
    # Detect accidental changes between the initial digest check and geometry load.
    if verify_result(job,reference)["artifact"] != ref["artifact"] or verify_result(job,candidate)["artifact"] != cand["artifact"]:
        raise ValueError("Result changed during comparison")
    report = {"schema":SCHEMA,"job_id":ref["job_id"],"quality":ref["quality"],
              "reference":ref["artifact"],"candidate":cand["artifact"],
              "reference_engine":ref.get("engine_binaries"),"candidate_engine":cand.get("engine_binaries"),
              "reference_seconds":ref.get("densify_seconds"),
              "candidate_fusion_seconds":cand.get("fusion_seconds"),
              "coordinate_frame":"original camera frame; no ICP, scaling or alignment",
              "units":"unknown reconstruction units",
              "limitations":["Sampled nearest-neighbor agreement, not accuracy against ground truth.",
                             "Relative threshold is a research policy, not metric tolerance.",
                             "Sampling may miss localized differences."],
              **metrics}
    with tempfile.TemporaryDirectory(prefix=".dense-compare-",dir=dest.parent) as temp:
        stage = Path(temp)/"report"
        stage.mkdir()
        (stage/"comparison.json").write_bytes(canonical(report))
        publish_directory(stage,dest)
    return report
