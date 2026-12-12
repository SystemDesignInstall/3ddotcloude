"""Text entry and report generation for paired source/target control points."""
import hashlib
import json
import math
from pathlib import Path

MAX_PAIRS = 64


def parse_pairs(text):
    """One pair per line: ax ay az bx by bz (decimal dot, whitespace)."""
    pairs = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 6:
            raise ValueError(f'Line {number}: expected six coordinates')
        try:
            row = [float(field) for field in fields]
        except ValueError as exc:
            raise ValueError(f'Line {number}: use numeric coordinates and decimal dots') from exc
        if not all(math.isfinite(value) for value in row):
            raise ValueError(f'Line {number}: non-finite coordinate')
        pairs.append(row)
        if len(pairs) > MAX_PAIRS:
            raise ValueError(f'At most {MAX_PAIRS} control pairs supported')
    return validate_pairs(pairs)


def validate_pairs(pairs):
    if not isinstance(pairs, list) or not 4 <= len(pairs) <= MAX_PAIRS:
        raise ValueError(f'Use 4 to {MAX_PAIRS} paired XYZ points')
    if any(not isinstance(row, list) or len(row) != 6 or
           any(type(value) not in (int, float) or not math.isfinite(value) for value in row)
           for row in pairs):
        raise ValueError('Each pair must contain six finite numeric coordinates')
    if any(len({tuple(row[start:start + 3]) for row in pairs}) != len(pairs) for start in (0, 3)):
        raise ValueError('Duplicate control point in A or B')
    return pairs


def manual_report(source, target, pairs, output, *, threshold, estimate_scale):
    """Bind manually measured controls to exact PLY bytes and propose a transform."""
    import numpy as np
    from scipy.spatial import cKDTree
    from control_registration import register
    from merge_clouds import digest, read_ply, xyz

    pairs = validate_pairs(pairs)
    source, target, output = map(Path, (source, target, output))
    if source.resolve() == target.resolve():
        raise ValueError('Choose two distinct clouds')
    if output.exists():
        raise ValueError('Output must not exist')
    hashes = [digest(source), digest(target)]
    a = [row[:3] for row in pairs]
    b = [row[3:] for row in pairs]
    report = register(a, b, threshold=threshold, estimate_scale=estimate_scale)
    # Check all controls against their selected clouds, not just against each other.
    # Source tolerance is converted to source coordinate units by the proposed scale.
    nearest = []
    for path, controls, tolerance in ((source, a, threshold / report['scale']),
                                       (target, b, threshold)):
        data, _, _ = read_ply(path, 5000000)
        distances, _ = cKDTree(xyz(data)).query(np.asarray(controls), workers=1)
        if not np.isfinite(distances).all() or np.any(distances > tolerance):
            raise ValueError('Control point is not near a vertex in its selected cloud')
        nearest.append(distances.tolist())
    if hashes != [digest(source), digest(target)]:
        raise ValueError('Cloud changed during registration')
    controls = dict(source_frame='A', target_frame='B', source_xyz=a, target_xyz=b)
    raw = (json.dumps(controls, indent=2, allow_nan=False) + '\n').encode('utf-8')
    report.update(schema='spatial.research.control-registration.v1', status='proposed',
                  source_frame='A', target_frame='B', cloud_sha256=dict(zip(('source', 'target'), hashes)),
                  controls_sha256=hashlib.sha256(raw).hexdigest(), numpy=np.__version__,
                  control_to_cloud_distances={'source_units': nearest[0], 'target_units': nearest[1]},
                  limitation='Operator-selected controls and nearest-vertex checks are not independent validation')
    payload = json.dumps(report, indent=2, allow_nan=False) + '\n'
    output.mkdir(exist_ok=False)
    (output / 'controls.json').write_bytes(raw)
    (output / 'transform.json').write_text(payload, encoding='utf-8')
    return report
