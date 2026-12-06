"""Bounded SE3 graph refinement for already-consistent session proposals."""
import math

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation


def refine(poses, links, anchor, *, translation_limit, rotation_limit_deg):
    """Keep the anchor fixed; minimize normalized edge residuals, not point error."""
    if len(poses) > 20:
        raise ValueError('SE3 refinement supports at most 20 sessions')
    if any(not np.allclose(m[:3,:3].T @ m[:3,:3], np.eye(3), atol=1e-8, rtol=0)
           for m in [*poses.values(), *(m for _,_,m in links)]):
        raise ValueError('Graph refinement currently requires common-scale SE3')
    if not np.array_equal(poses[anchor], np.eye(4)):
        raise ValueError('Anchor must be fixed identity')
    ids = sorted(set(poses) - {anchor})
    rad = math.radians(rotation_limit_deg)
    tlim = translation_limit

    def unpack(x):
        candidate = {anchor: poses[anchor].copy()}
        for n, delta in zip(ids, x.reshape(-1,6)):
            m = poses[n].copy()
            m[:3,:3] = Rotation.from_rotvec(delta[:3]*rad).as_matrix() @ m[:3,:3]
            m[:3,3] += delta[3:]*tlim
            candidate[n] = m
        return candidate

    def residual(x):
        candidate = unpack(x)
        terms = []
        for a,b,m in links:
            predicted = candidate[b] @ m
            observed = candidate[a]
            terms.extend(Rotation.from_matrix(observed[:3,:3].T @ predicted[:3,:3]).as_rotvec()/rad)
            terms.extend((predicted[:3,3]-observed[:3,3])/tlim)
        return np.asarray(terms)

    zero = np.zeros(6*len(ids))
    initial = residual(zero)
    before = float(initial @ initial)
    info = dict(method='scipy_least_squares_se3', weighted_squared_residual_before=before,
                weighted_squared_residual_after=before, status='unchanged', evaluations=0)
    if len(links) <= len(poses)-1:
        info['reason'] = 'no redundant cycle'
        return poses, info
    if before < 1e-18:
        info['reason'] = 'already consistent'
        return poses, info
    # Each correction is bounded; a separate norm check below prevents a
    # combined XYZ/rotation correction from exceeding the declared tolerance.
    result = least_squares(residual, zero, bounds=(-1.,1.), max_nfev=100,
                           ftol=1e-10, xtol=1e-10, gtol=1e-10)
    after = float(result.fun @ result.fun)
    info['evaluations'] = int(result.nfev)
    if (not result.success or not np.isfinite(after) or after >= before or
            any(np.linalg.norm(d[:3]) > 1+1e-9 or np.linalg.norm(d[3:]) > 1+1e-9
                for d in result.x.reshape(-1,6))):
        info['reason'] = 'solver failed, no improvement, or correction outside limit'
        return poses, info
    info.update(status='refined', weighted_squared_residual_after=after)
    return unpack(result.x), info
