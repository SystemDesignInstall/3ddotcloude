"""Conservative relative scale proposal from local shape and baseline ratios."""
import math

import numpy as np
from scipy.spatial import cKDTree


def _signatures(points, limit, seed):
    rng = np.random.default_rng(seed)
    ids = np.sort(rng.choice(len(points), min(limit, len(points)), replace=False))
    distances, _ = cKDTree(points).query(points[ids], k=9, workers=1)
    d = distances[:, 1:]
    valid = np.isfinite(d).all(axis=1) & (d[:, 0] > 0) & (d[:, -1] > 0)
    d = d[valid]
    if len(d) < 8:
        raise ValueError('Insufficient distinct neighborhoods for scale estimation')
    return ids[valid], d / d[:, -1:], d[:, -1]


def propose_scale(source, target, *, min_scale=0.01, max_scale=100.0,
                  keypoints=10000, seed=42):
    """Return a scale proposal, not a registration or metric calibration."""
    a, b = np.asarray(source, dtype=float), np.asarray(target, dtype=float)
    if any(p.ndim != 2 or p.shape[1] != 3 or len(p) < 13 or not np.isfinite(p).all() for p in (a, b)):
        raise ValueError('Need at least 13 finite points per cloud')
    if not (math.isfinite(min_scale) and math.isfinite(max_scale) and 0 < min_scale < max_scale):
        raise ValueError('Invalid scale bounds')
    if not isinstance(keypoints, int) or not 13 <= keypoints <= 50000:
        raise ValueError('Invalid keypoint limit')
    ia, da, ra = _signatures(a, keypoints, seed)
    ib, db, rb = _signatures(b, keypoints, seed + 1)
    distances, nearest = cKDTree(db).query(da, k=2, workers=1)
    _, back = cKDTree(da).query(db, k=1, workers=1)
    mask = (distances[:, 0] < .5 * distances[:, 1]) & (back[nearest[:, 0]] == np.arange(len(ia)))
    i, j = np.flatnonzero(mask), nearest[mask, 0]
    if len(i) < 8:
        raise ValueError('Insufficient reciprocal scale matches')
    logs = np.log(rb[j]) - np.log(ra[i])
    ordered = np.sort(logs)
    tolerance = math.log(1.02)
    ends = np.searchsorted(ordered, ordered + 2 * tolerance, side='right')
    start = int(np.argmax(ends - np.arange(len(ordered))))
    center = float(np.median(ordered[start:ends[start]]))
    good = np.abs(logs - center) <= tolerance
    if good.sum() < max(8, math.ceil(.6 * len(logs))):
        raise ValueError('No dominant local scale hypothesis')
    if not math.log(min_scale) <= center <= math.log(max_scale):
        raise ValueError('Proposed scale outside configured bounds')
    x, y = a[ia[i[good]]], b[ib[j[good]]]
    # Long baselines improve scale precision and test global consistency.
    rng = np.random.default_rng(seed)
    pairs = rng.integers(0, len(x), size=(4096, 2))
    dx = np.linalg.norm(x[pairs[:, 0]] - x[pairs[:, 1]], axis=1)
    dy = np.linalg.norm(y[pairs[:, 0]] - y[pairs[:, 1]], axis=1)
    valid = (dx > np.median(ra[i[good]])) & (dy > 0) & np.isfinite(dx) & np.isfinite(dy)
    if valid.sum() < 32:
        raise ValueError('Insufficient long control baselines')
    baseline = np.log(dy[valid]) - np.log(dx[valid])
    consistent = np.abs(baseline - center) <= tolerance
    if consistent.sum() < math.ceil(.6 * len(baseline)):
        raise ValueError('Local scale inconsistent with global baselines')
    scale = math.exp(float(np.median(baseline[consistent])))
    if not min_scale <= scale <= max_scale:
        raise ValueError('Refined scale outside configured bounds')
    return dict(scale=scale, scale_bounds=[min_scale, max_scale],
                descriptor_matches=len(i), dominant_scale_matches=int(good.sum()),
                baseline_samples=int(valid.sum()), consistent_baselines=int(consistent.sum()),
                relative_cluster_tolerance=.02, minimum_consensus=.6, seed=seed)
