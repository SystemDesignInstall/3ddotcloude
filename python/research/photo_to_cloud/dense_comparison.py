"""Same-frame dense reconstruction comparison; no registration or metric claims."""
from pathlib import Path
import math
import struct
import tempfile

import numpy as np
from scipy.spatial import cKDTree

from merge_clouds import TYPES, read_ply, xyz
from portable_dense import canonical, new_destination, publish_directory, verify_result

SCHEMA = "spatial.photo.dense-comparison.v1"
POINT_LIMIT = 5_000_000
SAMPLE_LIMIT = 100_000


def read_dense_xyz(path, limit=POINT_LIMIT):
    """Read XYZ from native binary PLY, including OpenMVS view lists.

    Only the two documented OpenMVS vertex lists are supported. This reader
    is for read-only QC; it never strips attributes from the source artifact.
    """
    path = Path(path)
    with path.open("rb") as stream:
        if stream.readline(4096).strip() != b"ply":
            raise ValueError("Not a PLY file")
        fmt, count, current = None, None, None
        props = []
        while True:
            line = stream.readline(4096)
            if not line or len(line) >= 4096 or stream.tell() > 1048576:
                raise ValueError("Invalid PLY header")
            tokens = line.decode("ascii").split()
            if not tokens:
                continue
            if tokens == ["end_header"]:
                break
            if tokens[0] == "format" and len(tokens) == 3 and tokens[2] == "1.0" and fmt is None:
                fmt = tokens[1]
            elif tokens[0] == "element" and len(tokens) == 3:
                current = tokens[1]
                n = int(tokens[2])
                if current == "vertex" and count is None:
                    count = n
                elif current == "vertex" or n != 0:
                    raise ValueError("Only vertex clouds supported")
            elif tokens[0] == "property" and current == "vertex":
                if len(tokens) == 3 and tokens[1] in TYPES:
                    props.append((tokens[2], TYPES[tokens[1]], None))
                elif (len(tokens) == 5 and tokens[1] == "list"
                      and TYPES.get(tokens[2]) == "u1"
                      and (tokens[4], TYPES.get(tokens[3])) in (("view_indices","u4"),("view_weights","f4"))):
                    props.append((tokens[4], TYPES[tokens[3]], "u1"))
                else:
                    raise ValueError("Unsupported dense vertex property")
            elif tokens[0] not in ("comment","obj_info","property"):
                raise ValueError("Unsupported PLY header entry")
        if fmt not in ("binary_little_endian","binary_big_endian") or count is None or not 1 <= count <= limit:
            raise ValueError("Invalid binary cloud or point limit exceeded")
        if len(props) > 64 or len({p[0] for p in props}) != len(props):
            raise ValueError("Invalid vertex schema")
        by_name = {name:(kind, listing) for name,kind,listing in props}
        if any(by_name.get(n) not in (("f4",None),("f8",None)) for n in ("x","y","z")):
            raise ValueError("XYZ must be scalar floating point")
        if not any(listing for _,_,listing in props):
            data,_,_ = read_ply(path,limit)
            return xyz(data)
        endian = "<" if fmt == "binary_little_endian" else ">"
        formats = {"i1":"b","u1":"B","i2":"h","u2":"H","i4":"i","u4":"I","f4":"f","f8":"d"}
        # Group consecutive scalar properties to minimize Python calls.
        plan = []
        scalar = []
        def flush():
            if scalar:
                codec = struct.Struct(endian + "".join(formats[t] for _,t in scalar))
                positions = [(i,("x","y","z").index(n)) for i,(n,_) in enumerate(scalar)
                             if n in ("x","y","z")]
                plan.append((codec,positions,None))
                scalar.clear()
        for name, kind, listing in props:
            if listing:
                flush()
                plan.append((None,None,name))
            else:
                scalar.append((name,kind))
        flush()
        points = np.empty((count,3),dtype=np.float64)
        def exact(size):
            data = stream.read(size)
            if len(data) != size:
                raise ValueError("Truncated dense PLY payload")
            return data
        for index in range(count):
            lists = {}
            for codec, positions, name in plan:
                if name is not None:
                    n = exact(1)[0]
                    exact(4*n)
                    lists[name] = n
                else:
                    data = codec.unpack(exact(codec.size))
                    for src,dst in positions:
                        points[index,dst] = data[src]
            if len(lists) == 2 and lists["view_indices"] != lists["view_weights"]:
                raise ValueError("Inconsistent OpenMVS vertex view counts")
        if stream.read(1):
            raise ValueError("Unexpected trailing PLY payload")
    if not np.isfinite(points).all():
        raise ValueError("Nonfinite XYZ")
    return points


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
    a = read_dense_xyz(reference/"dense.ply")
    b = read_dense_xyz(candidate/"dense.ply")
    metrics = compare_points(a,b,relative_tolerance=relative_tolerance,min_overlap=min_overlap)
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
