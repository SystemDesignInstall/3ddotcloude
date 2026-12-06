"""Research multi-session graph with optional bounded SE3 pose refinement."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np


def similarity(matrix):
    m = np.asarray(matrix, dtype=float)
    if m.shape != (4, 4) or not np.isfinite(m).all() or not np.allclose(m[3], [0, 0, 0, 1], atol=1e-10, rtol=0):
        raise ValueError('Invalid homogeneous matrix')
    s = float(np.linalg.norm(m[:3, 0]))
    if not 1e-12 <= s <= 1e12:
        raise ValueError('Invalid scale')
    r = m[:3, :3] / s
    if not np.allclose(r.T @ r, np.eye(3), atol=1e-8, rtol=0) or not np.isclose(np.linalg.det(r), 1, atol=1e-8, rtol=0):
        raise ValueError('Not a proper similarity')
    return m, s, r


def solve(nodes, edges, anchor, *, translation_limit, rotation_limit_deg, log_scale_limit, optimize=False):
    if type(optimize) is not bool:
        raise ValueError('optimize must be a boolean')
    if len(nodes) < 2 or len(nodes) > 100 or any(not isinstance(n, str) or not n.strip() for n in nodes) or len(set(nodes)) != len(nodes) or anchor not in nodes:
        raise ValueError('Invalid session IDs or anchor')
    limits = [translation_limit, rotation_limit_deg, log_scale_limit]
    if not all(math.isfinite(v) and v > 0 for v in limits) or rotation_limit_deg > 180:
        raise ValueError('Invalid closure tolerances')
    links, seen = [], set()
    for e in edges:
        a, b = e['source'], e['target']
        if a not in nodes or b not in nodes or a == b or frozenset((a, b)) in seen:
            raise ValueError('Invalid or duplicate session edge')
        seen.add(frozenset((a, b)))
        m, _, _ = similarity(e['matrix'])
        links.append((a, b, m))
    # Deterministic breadth-first spanning tree rooted at the fixed anchor.
    adj = {n: [] for n in nodes}
    for i, (a, b, m) in enumerate(links):
        adj[b].append((a, m, i))
        adj[a].append((b, np.linalg.inv(m), i))
    poses, tree, queue = {anchor: np.eye(4)}, set(), [anchor]
    for n in queue:
        for other, to_n, i in sorted(adj[n], key=lambda item: item[0]):
            if other not in poses:
                poses[other] = similarity(poses[n] @ to_n)[0]
                tree.add(i)
                queue.append(other)
    if len(poses) != len(nodes):
        raise ValueError('Disconnected sessions: ' + ', '.join(sorted(set(nodes) - poses.keys())))
    def evaluate(poses):
        checks = []
        for i, (a, b, m) in enumerate(links):
            # Both maps carry a's local origin into anchor units. Rotation and scale
            # are compared in anchor orientation; translation is origin discrepancy.
            expected = poses[b] @ m
            actual = poses[a]
            _, sa, ra = similarity(actual)
            _, sb, rb = similarity(expected)
            angle = math.degrees(math.acos(float(np.clip((np.trace(ra.T @ rb)-1)/2, -1, 1))))
            shift = float(np.linalg.norm(actual[:3, 3] - expected[:3, 3]))
            ratio = abs(math.log(sa) - math.log(sb))
            passed = shift <= translation_limit and angle <= rotation_limit_deg and ratio <= log_scale_limit
            checks.append(dict(source=a, target=b, spanning_tree=i in tree, translation_anchor_units=shift,
                               rotation_deg=angle, absolute_log_scale_error=ratio, passed=passed))
        return checks
    checks = evaluate(poses)
    if not all(c['passed'] for c in checks):
        raise ValueError('Inconsistent transform graph: ' + json.dumps([c for c in checks if not c['passed']]))
    optimization = {'status':'disabled'}
    if optimize:
        from graph_optimize import refine
        candidate, optimization = refine(poses, links, anchor, translation_limit=translation_limit,
                                         rotation_limit_deg=rotation_limit_deg)
        refined_checks = evaluate(candidate)
        if all(c['passed'] for c in refined_checks):
            poses, checks = candidate, refined_checks
        else:
            optimization.update(status='unchanged', reason='refinement violates edge tolerance',
                                weighted_squared_residual_after=optimization['weighted_squared_residual_before'])
    return dict(anchor=anchor, node_to_anchor={n: poses[n].tolist() for n in sorted(nodes)},
                optimization=optimization,
                constraints=checks, independent_cycles=len(links)-len(nodes)+1,
                tolerances=dict(translation_anchor_units=translation_limit, rotation_deg=rotation_limit_deg,
                                absolute_log_scale_error=log_scale_limit))


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def plan(manifest, output):
    manifest, output = Path(manifest), Path(output)
    raw = manifest.read_bytes()
    spec = json.loads(raw)
    if spec.get('schema') != 'spatial.research.session-graph-input.v1':
        raise ValueError('Unsupported session manifest')
    paths = {n: (manifest.parent / p).resolve(strict=True) for n, p in spec['clouds'].items()}
    if len(set(paths.values())) != len(paths):
        raise ValueError('Repeated cloud file')
    hashes = {n: digest(p) for n, p in paths.items()}
    if len(set(hashes.values())) != len(hashes):
        raise ValueError('Repeated cloud content')
    edges, provenance = [], []
    for entry in spec['constraints']:
        a, b = entry['source'], entry['target']
        data = (manifest.parent / entry['report']).read_bytes()
        report = json.loads(data)
        # Report's local A/B labels need not match session IDs; exact hashes
        # establish orientation and identity, never filenames alone.
        if (report.get('schema') not in ('spatial.research.auto-registration.v1', 'spatial.research.control-registration.v1') or
                report.get('status') != 'proposed' or report.get('direction') != 'source_to_target' or
                report.get('cloud_sha256') != {'source': hashes[a], 'target': hashes[b]}):
            raise ValueError('Constraint report cloud hash or contract mismatch')
        m, s, _ = similarity(report['matrix'])
        if report.get('model') not in ('SE3', 'Sim3') or not math.isclose(s, float(report['scale']), rel_tol=1e-8) or (report['model'] == 'SE3' and not math.isclose(s, 1, rel_tol=1e-8)):
            raise ValueError('Constraint scale/model mismatch')
        edges.append(dict(source=a, target=b, matrix=m.tolist()))
        provenance.append(dict(source=a, target=b, report_sha256=hashlib.sha256(data).hexdigest()))
    result = solve(list(paths), edges, spec['anchor'], optimize=spec.get('optimize', False), **spec['tolerances'])
    if hashes != {n: digest(p) for n, p in paths.items()}:
        raise ValueError('Cloud changed during planning')
    result.update(schema='spatial.research.session-graph.v1', status='proposed_not_validated',
                  manifest_sha256=hashlib.sha256(raw).hexdigest(), cloud_sha256=hashes,
                  constraint_provenance=provenance,
                  limitations=['No geometric overlap recheck in graph planner; optional SE3 refinement is local nonlinear least squares',
                               'Tree edges are not independently validated; cycles only check internal consistency',
                               'No merged geometry or absolute metric calibration'])
    payload = json.dumps(result, indent=2, allow_nan=False) + '\n'
    with output.open('x', encoding='utf-8') as f:
        f.write(payload)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('manifest', type=Path)
    p.add_argument('output', type=Path)
    args = p.parse_args()
    try:
        print(json.dumps(plan(args.manifest, args.output), indent=2, allow_nan=False))
    except (ValueError, KeyError, TypeError, OSError, np.linalg.LinAlgError) as error:
        p.exit(1, f'Session graph failed: {error}\n')


if __name__ == '__main__':
    main()
