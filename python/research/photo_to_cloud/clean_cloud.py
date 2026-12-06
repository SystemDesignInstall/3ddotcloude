"""Non-destructive research PLY cleanup: retain original representative vertices."""
import argparse
import json
from pathlib import Path

import numpy as np
import scipy
from scipy.spatial import cKDTree

from merge_clouds import digest, read_ply, xyz


def open3d_statistical_indices(points, neighbors, std_ratio):
    """Use upstream SOR only to select measured points, never to rewrite them."""
    try:
        import open3d as o3d
    except ImportError as exc:
        raise ValueError("Open3D unavailable; use a separate Python 3.12 environment with open3d==0.19.0") from exc
    if o3d.__version__ != "0.19.0":
        raise ValueError("This experimental adapter requires Open3D 0.19.0")
    cloud = o3d.geometry.PointCloud()
    cloud.points = o3d.utility.Vector3dVector(np.ascontiguousarray(points, dtype=np.float64))
    _, raw = cloud.remove_statistical_outlier(nb_neighbors=neighbors, std_ratio=std_ratio)
    return validate_indices(raw, len(points))


def validate_indices(raw, point_count):
    indices = np.asarray(raw)
    if indices.ndim != 1:
        raise ValueError('Invalid Open3D index dimensions')
    if not len(indices):
        return np.empty(0, dtype=np.int64)
    if (indices.ndim != 1 or indices.dtype.kind not in "iu"
            or np.any(indices >= point_count) or np.any(indices < 0)
            or len(np.unique(indices)) != len(indices)):
        raise ValueError("Open3D returned invalid inlier indices")
    return np.sort(indices.astype(np.int64))


def select_vertices(points, *, deduplicate=False, voxel=0.0, radius=0.0,
                    min_neighbors=3, min_retained=0.1,
                    statistical_neighbors=0, statistical_std_ratio=2.0,
                    open3d_python=None, cancel_file=None):
    p = np.asarray(points, dtype=np.float64)
    if p.ndim != 2 or p.shape[1] != 3 or not len(p) or not np.isfinite(p).all():
        raise ValueError('Expected finite nonempty XYZ')
    if (not np.isfinite([voxel, radius, min_retained]).all() or voxel < 0 or radius < 0
            or not 0 < min_retained <= 1 or not isinstance(min_neighbors, int) or min_neighbors < 1):
        raise ValueError('Invalid cleanup settings')
    if (type(statistical_neighbors) is not int or not 0 <= statistical_neighbors <= 256
            or statistical_neighbors == 1 or not np.isfinite(statistical_std_ratio)
            or not 0 < statistical_std_ratio <= 100):
        raise ValueError('Invalid statistical filter settings')
    if not deduplicate and voxel == 0 and radius == 0 and statistical_neighbors == 0:
        raise ValueError('Select at least one cleanup operation')
    ids = np.arange(len(p))
    counts = {'input': len(ids)}
    if deduplicate:
        _, first = np.unique(p, axis=0, return_index=True)
        ids = np.sort(first)
    counts['after_exact'] = len(ids)
    # Filter before voxel sampling: sparse sampling changes neighborhood counts.
    if radius > 0:
        tree = cKDTree(p[ids])
        count = tree.query_ball_point(p[ids], radius, return_length=True, workers=1)
        ids = ids[count - 1 >= min_neighbors]
    counts['after_radius'] = len(ids)
    if statistical_neighbors:
        if len(ids) <= statistical_neighbors:
            raise ValueError('Too few retained points for statistical filtering')
        if open3d_python is None:
            selected = open3d_statistical_indices(p[ids], statistical_neighbors, statistical_std_ratio)
        else:
            from open3d_bridge import external_indices
            selected = validate_indices(external_indices(p[ids], statistical_neighbors,
                statistical_std_ratio, open3d_python, cancel_file), len(ids))
        ids = ids[selected]
        counts['after_statistical'] = len(ids)
    if voxel > 0 and len(ids):
        # Fixed origin in the input coordinate system; do not shift on cropping.
        with np.errstate(over='ignore', invalid='ignore'):
            cells = np.floor(p[ids] / voxel)
        if not np.isfinite(cells).all() or np.any(np.abs(cells) >= 2**52):
            raise ValueError('Voxel indices exceed safe coordinate precision')
        cells = cells.astype(np.int64)
        _, groups, size = np.unique(cells, axis=0, return_inverse=True, return_counts=True)
        # Choose the measured point nearest the voxel centroid, not a synthetic average.
        # Center sums locally to avoid cancellation on large global coordinates.
        offsets = p[ids] - cells.astype(float) * voxel
        centers = np.column_stack([np.bincount(groups, weights=offsets[:, j]) / size for j in range(3)])
        delta = (offsets - centers[groups]) / voxel
        d2 = np.einsum('ij,ij->i', delta, delta)
        order = np.lexsort((ids, d2, groups))
        keep = np.r_[True, groups[order][1:] != groups[order][:-1]]
        ids = np.sort(ids[order[keep]])
    counts['output'] = len(ids)
    if not len(ids) or len(ids) / len(p) < min_retained:
        raise ValueError('Cleanup would remove too many vertices; adjust settings')
    return ids, counts


def clean(source, output, *, deduplicate=False, voxel=0.0, radius=0.0,
          min_neighbors=3, min_retained=0.1, point_limit=10000000, merge_report=None,
          statistical_neighbors=0, statistical_std_ratio=2.0,
          open3d_python=None, cancel_file=None):
    from reconstruct import check_cancel
    check_cancel(cancel_file)
    source, output = Path(source), Path(output)
    if output.exists() or not isinstance(point_limit, int) or point_limit < 1:
        raise ValueError('Output directory must be new; point limit must be positive')
    source_hash = digest(source)
    parent_hash = None
    if merge_report is not None:
        raw = Path(merge_report).read_bytes()
        parent = json.loads(raw)
        if (parent.get('schema') != 'spatial.research.ply-merge.v1' or
                parent.get('status') != 'qc_passed_not_validated' or
                parent.get('output_sha256') != source_hash):
            raise ValueError('Merge report does not match input cloud')
        import hashlib
        parent_hash = hashlib.sha256(raw).hexdigest()
    data, types, hints = read_ply(source, point_limit)
    ids, counts = select_vertices(xyz(data), deduplicate=deduplicate, voxel=voxel,
                                 radius=radius, min_neighbors=min_neighbors, min_retained=min_retained,
                                 statistical_neighbors=statistical_neighbors,
                                 statistical_std_ratio=statistical_std_ratio,
                                 open3d_python=open3d_python, cancel_file=cancel_file)
    check_cancel(cancel_file)
    dtype = np.dtype([(n, types[n]) for n in data.dtype.names]).newbyteorder('<')
    names = {'i1':'char','u1':'uchar','i2':'short','u2':'ushort','i4':'int','u4':'uint','f4':'float','f8':'double'}
    output.mkdir(exist_ok=False)
    target = output / 'cleaned.ply'
    with target.open('xb') as f:
        header = ['ply','format binary_little_endian 1.0',*dict.fromkeys(hints),f'element vertex {len(ids)}']
        header += [f'property {names[types[n]]} {n}' for n in dtype.names] + ['end_header']
        f.write(('\n'.join(header)+'\n').encode('ascii'))
        for start in range(0, len(ids), 100000):
            check_cancel(cancel_file)
            data[ids[start:start+100000]].astype(dtype, copy=False).tofile(f)
    if digest(source) != source_hash:
        raise ValueError('Input changed during cleanup')
    report = dict(schema='spatial.research.cloud-cleanup.v1', status='processed_not_validated',
                  input_sha256=source_hash, parent_merge_report_sha256=parent_hash,
                  output_sha256=digest(target), counts=counts,
                  removed_points=len(data)-len(ids), retained_fraction=len(ids)/len(data),
                  parameters=dict(deduplicate=deduplicate, voxel=voxel, radius=radius,
                                  min_neighbors=min_neighbors, min_retained=min_retained, point_limit=point_limit,
                                  statistical_neighbors=statistical_neighbors,
                                  statistical_std_ratio=statistical_std_ratio),
                  statistical_backend='Open3D 0.19.0 CPU' if statistical_neighbors else None,
                  statistical_execution=('external_python' if open3d_python is not None else 'local_python') if statistical_neighbors else None,
                  coordinate_units='meters_hint' if 'comment SpatialPhotoCloud units meters' in hints else 'unknown',
                  numpy=np.__version__, scipy=scipy.__version__,
                  policy='first exact XYZ; radius counts other retained vertices; optional Open3D statistical inlier selection before voxel sampling; nearest measured vertex to voxel centroid; first index on ties',
                  limitations=['May remove valid sparse features; no semantic filtering',
                               'All retained vertex attributes copied; conflicting duplicates discarded',
                               'No independent accuracy validation; non-vertex metadata not preserved'])
    check_cancel(cancel_file)
    tmp = output / 'report.json.tmp'
    tmp.write_text(json.dumps(report, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    tmp.rename(output / 'report.json')
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('source', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--deduplicate', action='store_true')
    p.add_argument('--voxel', type=float, default=0.0)
    p.add_argument('--radius', type=float, default=0.0)
    p.add_argument('--min-neighbors', type=int, default=3)
    p.add_argument('--min-retained', type=float, default=0.1)
    p.add_argument('--point-limit', type=int, default=10000000)
    p.add_argument('--merge-report', type=Path)
    p.add_argument('--statistical-neighbors', type=int, default=0,
                   help='Open3D statistical outlier filter; 0 disables, 2–256 enables')
    p.add_argument('--statistical-std-ratio', type=float, default=2.0)
    p.add_argument('--open3d-python', type=Path)
    p.add_argument('--cancel-file', type=Path)
    try:
        print(json.dumps(clean(**vars(p.parse_args())), indent=2, allow_nan=False))
    except (ValueError, TypeError, OSError, KeyError) as error:
        p.exit(1, f'Cleanup failed: {error}\n')


if __name__ == '__main__':
    main()
