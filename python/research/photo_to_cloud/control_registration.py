"""Research-only robust control-point registration, source -> target (Sim3 or SE3)."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np


def fit(source, target, estimate_scale):
    a, b = source - source.mean(0), target - target.mean(0)
    for x in (a, b):
        sv = np.linalg.svd(x, compute_uv=False)
        if sv[0] <= 0 or sv[-1] <= sv[0] * 1e-6:
            raise ValueError('Control points must span three dimensions')
    u, d, vt = np.linalg.svd(b.T @ a / len(a))
    sign = np.ones(3)
    if np.linalg.det(u @ vt) < 0:
        sign[-1] = -1
    rotation = u @ np.diag(sign) @ vt
    scale = float(d @ sign / np.mean(np.sum(a * a, axis=1))) if estimate_scale else 1.0
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError('Invalid scale')
    translation = target.mean(0) - scale * rotation @ source.mean(0)
    return scale, rotation, translation


def register(source, target, *, threshold, estimate_scale=False, min_ratio=0.75,
             trials=2000, seed=42):
    a, b = np.asarray(source, dtype=float), np.asarray(target, dtype=float)
    if a.shape != b.shape or a.ndim != 2 or a.shape[1] != 3 or len(a) < 4:
        raise ValueError('At least four paired XYZ controls required')
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValueError('Nonfinite controls')
    if len(np.unique(a, axis=0)) != len(a) or len(np.unique(b, axis=0)) != len(b):
        raise ValueError('Duplicate controls')
    if not math.isfinite(threshold) or threshold <= 0 or not 0.5 < min_ratio <= 1:
        raise ValueError('Invalid acceptance thresholds')
    if not isinstance(trials, int) or not 1 <= trials <= 100000:
        raise ValueError('Invalid trial count')
    rng = np.random.default_rng(seed)
    needed = max(4, math.ceil(min_ratio * len(a)))
    best = None
    for _ in range(trials if len(a) > 4 else 1):
        ids = rng.choice(len(a), 4, replace=False)
        try:
            scale, rotation, translation = fit(a[ids], b[ids], estimate_scale)
        except (ValueError, np.linalg.LinAlgError):
            continue
        residual = np.linalg.norm(scale * (a @ rotation.T) + translation - b, axis=1)
        mask = residual <= threshold
        count = int(mask.sum())
        if count < needed:
            continue
        score = (count, -float(np.sum(residual[mask] ** 2)))
        if best is None or score > best[0]:
            best = (score, mask)
    if best is None:
        raise ValueError('No acceptable consensus; check controls, scale and threshold')
    mask = best[1]
    # Refit and require a stable inlier set, not just a successful minimal sample.
    for _ in range(10):
        scale, rotation, translation = fit(a[mask], b[mask], estimate_scale)
        residual = np.linalg.norm(scale * (a @ rotation.T) + translation - b, axis=1)
        updated = residual <= threshold
        if int(updated.sum()) < needed:
            raise ValueError('Refit failed acceptance threshold')
        if np.array_equal(mask, updated):
            break
        mask = updated
    else:
        raise ValueError('Consensus did not stabilize')
    matrix = np.eye(4)
    matrix[:3, :3] = scale * rotation
    matrix[:3, 3] = translation
    return {'model': 'Sim3' if estimate_scale else 'SE3', 'direction': 'source_to_target',
            'matrix_convention': 'column vector: target = matrix @ source_homogeneous',
            'matrix': matrix.tolist(), 'rotation': rotation.tolist(), 'scale': scale,
            'translation': translation.tolist(), 'inlier_indices': np.flatnonzero(mask).tolist(),
            'residuals_target_units': residual.tolist(), 'inlier_ratio': float(mask.mean()),
            'inlier_rmse_target_units': float(np.sqrt(np.mean(residual[mask] ** 2))),
            'threshold_target_units': threshold, 'minimum_inlier_ratio': min_ratio,
            'trials': trials, 'seed': seed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('controls', type=Path, help='JSON: source_xyz, target_xyz, source_frame, target_frame')
    parser.add_argument('output', type=Path, help='New JSON report; never overwrite')
    parser.add_argument('--threshold', type=float, required=True, help='Residual limit in target units')
    parser.add_argument('--estimate-scale', action='store_true')
    args = parser.parse_args()
    try:
        raw = args.controls.read_bytes()
        data = json.loads(raw)
        frames = [data[k] for k in ('source_frame', 'target_frame')]
        if not all(isinstance(s, str) and s.strip() for s in frames) or frames[0] == frames[1]:
            raise ValueError('Distinct named coordinate frames required')
        report = register(data['source_xyz'], data['target_xyz'], threshold=args.threshold,
                          estimate_scale=args.estimate_scale)
        report.update(schema='spatial.research.control-registration.v1', status='proposed',
                      source_frame=frames[0], target_frame=frames[1],
                      controls_sha256=hashlib.sha256(raw).hexdigest(), numpy=np.__version__,
                      limitation='Control fit only; independent geometry validation required')
        payload = json.dumps(report, indent=2, allow_nan=False) + '\n'
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(payload)
    except (ValueError, KeyError, TypeError, OSError, np.linalg.LinAlgError) as error:
        parser.exit(1, f'Registration failed: {error}\n')


if __name__ == '__main__':
    main()
