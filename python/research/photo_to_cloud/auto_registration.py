"""Experimental registration from local distance signatures, optional scale proposal and ICP."""
import argparse
import json
from pathlib import Path

import numpy as np
import scipy
from scipy.spatial import cKDTree

from control_registration import fit
from merge_clouds import digest, overlap, read_ply, xyz


def signatures(points, limit, seed):
    rng = np.random.default_rng(seed)
    ids = np.sort(rng.choice(len(points), min(limit, len(points)), replace=False))
    distances, _ = cKDTree(points).query(points[ids], k=13, workers=1)
    return ids, distances[:, 1:]


def rigid_fit(a, b):
    # fit() rejects coplanar/degenerate samples; never permits reflections.
    _, r, t = fit(a, b, False)
    m = np.eye(4)
    m[:3, :3], m[:3, 3] = r, t
    return m


def apply(points, m):
    return points @ m[:3, :3].T + m[:3, 3]


def register_auto(source, target, *, distance, min_overlap, keypoints=10000,
                  trials=1000, iterations=30, source_scale=1.0, seed=42,
                  auto_scale=False, min_scale=0.01, max_scale=100.0):
    a, b = np.asarray(source, dtype=float), np.asarray(target, dtype=float)
    if any(p.ndim != 2 or p.shape[1] != 3 or len(p) < 13 or not np.isfinite(p).all() for p in (a, b)):
        raise ValueError('Need at least 13 finite XYZ points per cloud')
    if not np.isfinite([distance, min_overlap, source_scale]).all() or distance <= 0 or not 0 < min_overlap <= 1 or source_scale <= 0:
        raise ValueError('Invalid registration settings')
    if not 13 <= keypoints <= 50000 or not 1 <= trials <= 10000 or not 0 <= iterations <= 100:
        raise ValueError('Invalid computational limits')
    scale_evidence = None
    if auto_scale:
        if source_scale != 1.0:
            raise ValueError('Do not combine explicit source scale and automatic scale estimation')
        from scale_hint import propose_scale
        scale_evidence = propose_scale(a, b, min_scale=min_scale, max_scale=max_scale,
                                       keypoints=keypoints, seed=seed)
        source_scale = scale_evidence['scale']
    a = a * source_scale
    if not np.isfinite(a).all():
        raise ValueError('Scaled points overflow')
    ia, da = signatures(a, keypoints, seed)
    ib, db = signatures(b, keypoints, seed + 1)
    d, j = cKDTree(db).query(da, k=2, workers=1)
    _, reverse = cKDTree(da).query(db, k=1, workers=1)
    good = (d[:, 0] < 0.8 * d[:, 1]) & (reverse[j[:, 0]] == np.arange(len(ia)))
    x, y = a[ia[good]], b[ib[j[good, 0]]]
    if len(x) < 4:
        raise ValueError('Insufficient unambiguous feature correspondences')
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(trials):
        ids = rng.choice(len(x), 4, replace=False)
        try:
            m = rigid_fit(x[ids], y[ids])
        except (ValueError, np.linalg.LinAlgError):
            continue
        residual = np.linalg.norm(apply(x, m) - y, axis=1)
        mask = residual <= distance
        if mask.sum() < 4:
            continue
        score = (int(mask.sum()), -float(np.sum(residual[mask] ** 2)))
        if best is None or score > best[0]:
            best = (score, mask)
    if best is None:
        raise ValueError('No valid rigid feature consensus')
    m = rigid_fit(x[best[1]], y[best[1]])
    initial = overlap(apply(a, m), b, distance, 100000, seed)
    tree = cKDTree(b)
    done = 0
    for _ in range(iterations):
        moved = apply(a[ia], m)
        dist, indices = tree.query(moved, workers=1)
        mask = dist <= distance
        if mask.sum() < 4:
            break
        try:
            delta = rigid_fit(moved[mask], b[indices[mask]])
        except (ValueError, np.linalg.LinAlgError):
            break
        m = delta @ m
        done += 1
        if np.max(np.abs(delta - np.eye(4))) < 1e-8:
            break
    final = overlap(apply(a, m), b, distance, 100000, seed)
    # Do not publish a refinement that worsens either direction's overlap.
    if any(final[k]['overlap'] < initial[k]['overlap'] for k in initial):
        m = rigid_fit(x[best[1]], y[best[1]])
        final, done = initial, 0
    if any(v['overlap'] < min_overlap for v in final.values()):
        raise ValueError('Bidirectional overlap below required minimum')
    m[:3, :3] *= source_scale
    return dict(model='SE3' if source_scale == 1 else 'Sim3', scale=source_scale,
                scale_estimation=scale_evidence,
                matrix=m.tolist(), feature_matches=len(x), feature_inliers=best[0][0],
                initial_qc=initial, final_qc=final, icp_iterations_retained=done,
                distance_target_units=distance, minimum_overlap=min_overlap,
                keypoint_limit=keypoints, trials=trials, seed=seed)


def run(source, target, output, *, source_frame, target_frame, point_limit=5000000, **kwargs):
    source, target, output = map(Path, (source, target, output))
    if source.resolve() == target.resolve() or source_frame == target_frame or not source_frame.strip() or not target_frame.strip():
        raise ValueError('Distinct clouds and coordinate frames required')
    if output.exists():
        raise ValueError('Report must be a new file')
    hashes = [digest(p) for p in (source, target)]
    a, _, _ = read_ply(source, point_limit)
    b, _, _ = read_ply(target, point_limit)
    report = register_auto(xyz(a), xyz(b), **kwargs)
    if hashes != [digest(p) for p in (source, target)]:
        raise ValueError('Inputs changed during registration')
    report.update(schema='spatial.research.auto-registration.v1', status='proposed',
                  direction='source_to_target', source_frame=source_frame, target_frame=target_frame,
                  cloud_sha256=dict(zip(('source', 'target'), hashes)), numpy=np.__version__,
                  scipy=scipy.__version__, method='local_distance_signature_ransac_icp',
                  limitations=['Automatic scale, when enabled, is a relative proposal; not metric calibration',
                               'Similar sampling density required; repetitive surfaces may be ambiguous',
                               'Nearest-neighbor QC is not independent metric validation'])
    payload = json.dumps(report, indent=2, allow_nan=False) + '\n'
    with output.open('x', encoding='utf-8') as stream:
        stream.write(payload)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'target', 'output'):
        p.add_argument(name, type=Path)
    p.add_argument('--source-frame', required=True)
    p.add_argument('--target-frame', required=True)
    p.add_argument('--distance', type=float, required=True)
    p.add_argument('--min-overlap', type=float, required=True)
    method = p.add_mutually_exclusive_group()
    method.add_argument('--source-scale', type=float, default=1.0)
    method.add_argument('--auto-scale', action='store_true')
    p.add_argument('--min-scale', type=float, default=.01)
    p.add_argument('--max-scale', type=float, default=100.)
    p.add_argument('--keypoints', type=int, default=10000)
    p.add_argument('--trials', type=int, default=1000)
    p.add_argument('--iterations', type=int, default=30)
    p.add_argument('--point-limit', type=int, default=5000000)
    try:
        print(json.dumps(run(**vars(p.parse_args())), indent=2, allow_nan=False))
    except (ValueError, OSError, np.linalg.LinAlgError) as error:
        p.exit(1, f'Registration failed: {error}\n')


if __name__ == '__main__':
    main()
