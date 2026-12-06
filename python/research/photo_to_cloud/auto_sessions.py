"""Bounded automatic session discovery for clouds with a common relative scale."""
import itertools
import json
from pathlib import Path

import numpy as np

from auto_registration import run
from merge_clouds import digest, read_ply
from session_graph import plan
from session_export import export_sessions


def bridges(nodes, constraints):
    """Edges whose removal disconnects the graph; graph must be connected."""
    result = []
    for edge in constraints:
        adj = {n: [] for n in nodes}
        for e in constraints:
            if e is edge:
                continue
            a, b = e['source'], e['target']
            adj[a].append(b)
            adj[b].append(a)
        queue = [nodes[0]]
        visited = set(queue)
        for n in queue:
            for other in adj[n]:
                if other not in visited:
                    visited.add(other)
                    queue.append(other)
        if len(visited) != len(nodes):
            result.append(dict(source=edge['source'], target=edge['target']))
    return result


def write_json(path, data):
    path = Path(path)
    with path.open('x', encoding='utf-8') as f:
        f.write(json.dumps(data, indent=2, allow_nan=False) + '\n')


def discover(clouds, output, *, distance, min_overlap, translation_limit,
             rotation_limit_deg, allow_bridges=False, optimize=False, trials=1000,
             point_limit=5000000, total_limit=20000000):
    """First cloud is anchor. Every pair is attempted; no conflicting edge is discarded."""
    if type(optimize) is not bool:
        raise ValueError('optimize must be boolean')
    if not 2 <= len(clouds) <= 8:
        raise ValueError('Select 2 to 8 clouds')
    if (not np.isfinite([distance, min_overlap, translation_limit, rotation_limit_deg]).all()
            or distance <= 0 or not 0 < min_overlap <= 1 or translation_limit <= 0
            or not 0 < rotation_limit_deg <= 180):
        raise ValueError('Invalid discovery thresholds')
    if any(type(n) is not int or n < 1 for n in (trials, point_limit, total_limit)) or trials > 10000:
        raise ValueError('Invalid computational limits')
    paths = [Path(p).resolve(strict=True) for p in clouds]
    if len(set(paths)) != len(paths):
        raise ValueError('Repeated cloud file')
    hashes = [digest(p) for p in paths]
    if len(set(hashes)) != len(hashes):
        raise ValueError('Repeated cloud content')
    schema, total = None, 0
    for path in paths:
        data, types, _ = read_ply(path, point_limit)
        if schema is not None and schema != types:
            raise ValueError('Incompatible vertex schemas')
        schema = types
        total += len(data)
        if len(data) < 13 or total > total_limit:
            raise ValueError('Insufficient points or total point limit exceeded')
        del data
    output = Path(output).resolve()
    output.mkdir(exist_ok=False)
    nodes = [f'S{i+1:02d}' for i in range(len(paths))]
    by_id = dict(zip(nodes, paths))
    by_hash = dict(zip(nodes, hashes))
    attempts, constraints = [], []
    for a,b in itertools.combinations(nodes,2):
        report_path = output / f'{b}-to-{a}.json'
        print(f'Pair {b} -> {a}', flush=True)
        try:
            report = run(by_id[b], by_id[a], report_path, source_frame=b, target_frame=a,
                         distance=distance, min_overlap=min_overlap, trials=trials,
                         point_limit=point_limit)
        except (ValueError, np.linalg.LinAlgError) as error:
            attempts.append(dict(source=b,target=a,status='rejected',reason=str(error)))
            continue
        if report['cloud_sha256'] != {'source':by_hash[b],'target':by_hash[a]}:
            raise ValueError('Input changed during pair discovery')
        constraints.append(dict(source=b,target=a,report=report_path.name))
        attempts.append(dict(source=b,target=a,status='proposed',qc=report['final_qc'],
                             report_sha256=digest(report_path)))
    write_json(output/'attempts.json',dict(schema='spatial.research.session-discovery-attempts.v1',
              anchor=nodes[0],cloud_sha256=by_hash,pairs=attempts))
    if hashes != [digest(p) for p in paths]:
        raise ValueError('Input changed during discovery')
    manifest = output/'sessions.json'
    write_json(manifest,dict(schema='spatial.research.session-graph-input.v1',
               clouds={n:str(path) for n,path in by_id.items()},anchor=nodes[0],constraints=constraints,
               optimize=optimize,
               tolerances=dict(translation_limit=translation_limit,rotation_limit_deg=rotation_limit_deg,
                               log_scale_limit=1e-8)))
    graph = plan(manifest,output/'proposed_graph.json')
    weak = bridges(nodes,constraints)
    write_json(output/'graph_risk.json',dict(bridge_edges=weak,allow_bridges=allow_bridges,
              independent_cycles=graph['independent_cycles']))
    if weak and not allow_bridges:
        raise ValueError('Graph contains unverified bridge edges; inspect links or explicitly allow bridges')
    result = export_sessions(manifest,output/'merge',distance=distance,min_overlap=min_overlap,
                             point_limit=point_limit,total_limit=total_limit)
    return dict(schema='spatial.research.session-discovery.v1',status='qc_passed_not_validated',
                anchor=nodes[0],attempted_pairs=len(attempts),accepted_pairs=len(constraints),
                rejected_pairs=len(attempts)-len(constraints),bridge_edges=weak,
                independent_cycles=graph['independent_cycles'],merged_points=result['merged_points'],
                optimization=graph['optimization'],
                output_sha256=result['output_sha256'],
                limitations=['Common scale required, no metric calibration',
                             'Optional local SE3 refinement, no independent geometry validation',
                             'Repeated structures or different sampling can cause false matches or rejection'])
