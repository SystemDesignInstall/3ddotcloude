"""Export original session vertices into one anchor frame after graph and geometry QC."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

import numpy as np
import scipy

from merge_clouds import NAMES, NORMALS, digest, overlap, read_ply, xyz
from session_graph import plan, similarity

PLY_TYPES = {'i1':'char','u1':'uchar','i2':'short','u2':'ushort','i4':'int',
             'u4':'uint','f4':'float','f8':'double'}


def export_sessions(manifest, output, *, distance, min_overlap, point_limit=5000000,
                    total_limit=20000000, sample_limit=100000):
    manifest, output = Path(manifest).resolve(strict=True), Path(output)
    if output.exists():
        raise ValueError('Output directory must be new')
    if not np.isfinite([distance, min_overlap]).all() or distance <= 0 or not 0 < min_overlap <= 1:
        raise ValueError('Invalid overlap settings')
    if any(type(n) is not int or n < 1 for n in (point_limit, total_limit, sample_limit)):
        raise ValueError('Invalid point limits')
    raw = manifest.read_bytes()
    spec = json.loads(raw)
    # Rebuild from original hash-bound reports; never trust an edited graph JSON.
    with tempfile.TemporaryDirectory(prefix='spatial-session-plan-') as tmp:
        graph = plan(manifest, Path(tmp)/'graph.json')
    if graph['manifest_sha256'] != hashlib.sha256(raw).hexdigest():
        raise ValueError('Manifest changed during planning')
    paths = {n: (manifest.parent / f).resolve(strict=True) for n, f in spec['clouds'].items()}
    poses = {n: similarity(m) for n,m in graph['node_to_anchor'].items()}
    order = [graph['anchor']] + sorted(set(paths)-{graph['anchor']})
    hashes = graph['cloud_sha256']

    def load(n):
        if digest(paths[n]) != hashes[n]:
            raise ValueError(f'Cloud hash mismatch: {n}')
        data, types, hints = read_ply(paths[n], point_limit)
        if digest(paths[n]) != hashes[n]:
            raise ValueError(f'Cloud changed while reading: {n}')
        return data, types, hints

    def points(n):
        data, _, _ = load(n)
        m = poses[n][0]
        result = xyz(data) @ m[:3,:3].T + m[:3,3]
        if not np.isfinite(result).all():
            raise ValueError(f'Nonfinite transformed XYZ: {n}')
        return result

    # Read at most one full vertex array at a time for schema/count validation.
    counts, types, hints, props = {}, None, None, None
    for n in order:
        data, t, h = load(n)
        if types is None:
            types, hints = t, h
            props = [(k, 'f8' if k in NAMES else t[k]) for k in data.dtype.names]
        elif types != t:
            raise ValueError(f'Incompatible vertex schema: {n}')
        counts[n] = len(data)
        del data
        if sum(counts.values()) > total_limit:
            raise ValueError('Total point limit exceeded')
    # Recheck every declared edge in the common frame, not against the union:
    # legitimate non-overlapping rooms need not overlap the anchor directly.
    checks = []
    for edge in graph['constraints']:
        a, b = edge['source'], edge['target']
        qc = overlap(points(a), points(b), distance, sample_limit, 42)
        if any(v['overlap'] < min_overlap or not np.isfinite(v['median_distance']) for v in qc.values()):
            raise ValueError(f'Geometry overlap failed for {a} -> {b}: {json.dumps(qc)}')
        checks.append(dict(source=a, target=b, qc=qc))
    dtype = np.dtype(props).newbyteorder('<')
    output.mkdir(exist_ok=False)
    target = output/'merged.ply'
    offsets = []
    cursor = 0
    with target.open('xb') as f:
        header = ['ply','format binary_little_endian 1.0',*dict.fromkeys(hints),
                  f'element vertex {sum(counts.values())}']
        header += [f'property {PLY_TYPES[t]} {n}' for n,t in props] + ['end_header']
        f.write(('\n'.join(header)+'\n').encode('ascii'))
        for n in order:
            data, t, _ = load(n)
            if t != types or len(data) != counts[n]:
                raise ValueError(f'Input schema or count changed: {n}')
            m, _, r = poses[n]
            offsets.append(dict(session=n, start=cursor, count=len(data)))
            cursor += len(data)
            for start in range(0,len(data),100000):
                chunk = data[start:start+100000]
                out = np.empty(len(chunk), dtype=dtype)
                for k in dtype.names:
                    out[k] = chunk[k]
                coords = xyz(chunk) @ m[:3,:3].T + m[:3,3]
                if not np.isfinite(coords).all():
                    raise ValueError(f'Nonfinite output XYZ: {n}')
                for j,k in enumerate(NAMES):
                    out[k] = coords[:,j]
                if all(k in types for k in NORMALS):
                    normals = xyz(chunk,NORMALS) @ r.T
                    for j,k in enumerate(NORMALS):
                        out[k] = normals[:,j]
                        if not np.isfinite(out[k]).all():
                            raise ValueError(f'Nonfinite output normals: {n}')
                out.tofile(f)
            del data
    if manifest.read_bytes() != raw or hashes != {n:digest(path) for n,path in paths.items()}:
        raise ValueError('Inputs changed; no completion report published')
    graph_file = output/'graph.json'
    graph_file.write_text(json.dumps(graph,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    result = dict(schema='spatial.research.session-export.v1', status='qc_passed_not_validated',
                  anchor=graph['anchor'], cloud_sha256=hashes, manifest_sha256=graph['manifest_sha256'],
                  graph_sha256=digest(graph_file), output_sha256=digest(target),
                  independent_cycles=graph['independent_cycles'], session_ranges=offsets,
                  optimization=graph['optimization'],
                  merged_points=cursor, distance_anchor_units=distance, minimum_overlap=min_overlap,
                  edge_geometry_checks=checks, sample_limit=sample_limit, seed=42,
                  point_limit=point_limit,total_limit=total_limit,
                  numpy=np.__version__, scipy=scipy.__version__,
                  limitations=['Optional local SE3 refinement is not independent metric validation',
                               'Export uses manifest constraints; pair discovery is a separate step',
                               'Tree or bridge edges lack independent cycle evidence',
                               'No deduplication; arbitrary directional attributes not transformed'])
    pending = output/'report.json.tmp'
    pending.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    pending.rename(output/'report.json')
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('manifest',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--distance',type=float,required=True)
    p.add_argument('--min-overlap',type=float,required=True)
    p.add_argument('--point-limit',type=int,default=5000000)
    p.add_argument('--total-limit',type=int,default=20000000)
    p.add_argument('--sample-limit',type=int,default=100000)
    try:
        print(json.dumps(export_sessions(**vars(p.parse_args())),indent=2,allow_nan=False))
    except (ValueError,TypeError,KeyError,OSError,np.linalg.LinAlgError) as error:
        p.exit(1,f'Session export failed: {error}\n')


if __name__=='__main__':
    main()
