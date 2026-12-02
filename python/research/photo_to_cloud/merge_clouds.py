"""Research PLY merge: explicit Sim3/SE3, sampled bidirectional geometry QC."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import scipy
from scipy.spatial import cKDTree

TYPES = {'char':'i1','uchar':'u1','short':'i2','ushort':'u2','int':'i4',
         'uint':'u4','float':'f4','double':'f8','int8':'i1','uint8':'u1',
         'int16':'i2','uint16':'u2','int32':'i4','uint32':'u4','float32':'f4','float64':'f8'}
NAMES = ('x','y','z')
NORMALS = ('nx','ny','nz')


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read_ply(path, limit):
    with Path(path).open('rb') as f:
        if f.readline(4096).strip() != b'ply':
            raise ValueError('Not a PLY file')
        fmt, count, current = None, None, None
        props, hints = [], []
        while True:
            line = f.readline(4096)
            if not line or len(line) >= 4096 or f.tell() > 1048576:
                raise ValueError('Invalid PLY header')
            p = line.decode('ascii').split()
            if not p:
                continue
            if p == ['end_header']:
                break
            if p[0] == 'format' and len(p) == 3 and p[2] == '1.0' and fmt is None:
                fmt = p[1]
            elif p[0] == 'element' and len(p) == 3:
                current = p[1]
                n = int(p[2])
                if current == 'vertex' and count is None:
                    count = n
                elif current == 'vertex' or n != 0:
                    raise ValueError('Only vertex-only clouds supported')
            elif p[0] == 'property' and current == 'vertex':
                if len(p) != 3 or p[1] not in TYPES or not p[2].isascii() or not p[2].isidentifier():
                    raise ValueError('Unsupported vertex property')
                props.append((p[2], TYPES[p[1]]))
            elif p[0] == 'comment':
                if p[1:] in [['SpatialPhotoCloud','units','meters'], ['SpatialPhotoCloud','up','z'], ['SpatialPhotoCloud','up','y']]:
                    hints.append(' '.join(p))
            elif p[0] not in ('obj_info','property'):
                raise ValueError('Unsupported PLY header entry')
        if fmt not in ('binary_little_endian','binary_big_endian') or count is None or not 1 <= count <= limit:
            raise ValueError('Expected nonempty binary PLY within configured point limit')
        if len({n for n,_ in props}) != len(props):
            raise ValueError('Duplicate vertex properties')
        types = dict(props)
        if any(types.get(n) not in ('f4','f8') for n in NAMES):
            raise ValueError('XYZ must be floating point')
        if any(n in types for n in NORMALS) and any(types.get(n) not in ('f4','f8') for n in NORMALS):
            raise ValueError('Incomplete or invalid normals')
        dtype = np.dtype(props).newbyteorder('<' if fmt == 'binary_little_endian' else '>')
        if Path(path).stat().st_size - f.tell() != count * dtype.itemsize:
            raise ValueError('Unexpected PLY payload size')
        data = np.fromfile(f, dtype=dtype, count=count)
        if len(data) != count:
            raise ValueError('Truncated PLY')
    for n in data.dtype.names:
        if data.dtype[n].kind == 'f' and not np.isfinite(data[n]).all():
            raise ValueError('Nonfinite vertex values')
    return data, types, hints


def xyz(data, names=NAMES):
    return np.column_stack([data[n] for n in names]).astype(np.float64, copy=False)


def validate_transform(report, source_frame, target_frame):
    if (report.get('schema') not in ('spatial.research.control-registration.v1', 'spatial.research.auto-registration.v1') or
        report.get('status') != 'proposed' or report.get('direction') != 'source_to_target' or
        report.get('source_frame') != source_frame or report.get('target_frame') != target_frame or
        source_frame == target_frame or not source_frame.strip() or not target_frame.strip()):
        raise ValueError('Transform contract or frame mismatch')
    m = np.asarray(report['matrix'], dtype=float)
    s = float(report['scale'])
    if m.shape != (4,4) or not np.isfinite(m).all() or not np.isfinite(s) or s <= 0 or not np.allclose(m[3], [0,0,0,1], atol=1e-10, rtol=0):
        raise ValueError('Invalid homogeneous transform')
    r = m[:3,:3] / s
    if not np.allclose(r.T @ r, np.eye(3), atol=1e-8, rtol=0) or not np.isclose(np.linalg.det(r), 1, atol=1e-8, rtol=0):
        raise ValueError('Not a proper similarity transform')
    if report.get('model') not in ('SE3','Sim3') or (report['model'] == 'SE3' and s != 1):
        raise ValueError('Invalid transform model')
    return m, r


def overlap(a, b, distance, sample_limit, seed):
    rng = np.random.default_rng(seed)
    def direction(x, y):
        sample = x if len(x) <= sample_limit else x[rng.choice(len(x), sample_limit, replace=False)]
        d, _ = cKDTree(y).query(sample, k=1, workers=1)
        near = d <= distance
        return {'sample_count':len(d), 'overlap':float(near.mean()),
                'median_distance':float(np.median(d)),
                'inlier_rmse':float(np.sqrt(np.mean(d[near]**2))) if near.any() else None}
    return {'source_to_target':direction(a,b),'target_to_source':direction(b,a)}


def merge(source, target, transform, output, *, source_frame, target_frame,
          distance, min_overlap, point_limit=5000000, sample_limit=100000):
    source,target,transform,output = map(Path,(source,target,transform,output))
    if output.exists() or source.resolve() == target.resolve():
        raise ValueError('Output must be new; clouds must be distinct')
    if not np.isfinite(distance) or distance <= 0 or not 0 < min_overlap <= 1 or point_limit < 1 or sample_limit < 1:
        raise ValueError('Invalid QC limits')
    hashes = [digest(p) for p in (source,target,transform)]
    report = json.loads(transform.read_bytes())
    m,r = validate_transform(report,source_frame,target_frame)
    if (report.get('schema') == 'spatial.research.auto-registration.v1' or 'cloud_sha256' in report) and report.get('cloud_sha256') != dict(zip(('source','target'), hashes[:2])):
        raise ValueError('Transform cloud hash mismatch')
    a,at,_ = read_ply(source,point_limit)
    b,bt,hints = read_ply(target,point_limit)
    if at != bt:
        raise ValueError('Cloud vertex schemas must match; no silent attribute loss')
    pa = xyz(a) @ m[:3,:3].T + m[:3,3]
    pb = xyz(b)
    if not np.isfinite(pa).all():
        raise ValueError('Nonfinite transformed XYZ')
    qc = overlap(pa,pb,distance,sample_limit,42)
    if any(v['overlap'] < min_overlap for v in qc.values()):
        raise ValueError('Bidirectional overlap below threshold: '+json.dumps(qc))
    props = [(n,'f8' if n in NAMES else bt[n]) for n in b.dtype.names]
    dtype = np.dtype(props).newbyteorder('<')
    out_types = {'i1':'char','u1':'uchar','i2':'short','u2':'ushort','i4':'int','u4':'uint','f4':'float','f8':'double'}
    output.mkdir(exist_ok=False)
    merged = output/'merged.ply'
    with merged.open('xb') as f:
        header = ['ply','format binary_little_endian 1.0',*dict.fromkeys(hints),f'element vertex {len(a)+len(b)}']
        header += [f'property {out_types[t]} {n}' for n,t in props]+['end_header']
        f.write(('\n'.join(header)+'\n').encode('ascii'))
        for data,points,rotate in ((b,pb,False),(a,pa,True)):
            for i in range(0,len(data),100000):
                chunk=data[i:i+100000]
                out=np.empty(len(chunk),dtype=dtype)
                for n in dtype.names:
                    out[n]=chunk[n]
                for j,n in enumerate(NAMES):
                    out[n]=points[i:i+len(chunk),j]
                if rotate and all(n in bt for n in NORMALS):
                    normal=xyz(chunk,NORMALS) @ r.T
                    for j,n in enumerate(NORMALS):
                        out[n]=normal[:,j]
                out.tofile(f)
    if hashes != [digest(p) for p in (source,target,transform)]:
        raise ValueError('Inputs changed; no completion report published')
    result={'schema':'spatial.research.ply-merge.v1','status':'qc_passed_not_validated',
            'source_frame':source_frame,'target_frame':target_frame,'inputs_sha256':dict(zip(['source','target','transform'],hashes)),
            'matrix':m.tolist(),'source_points':len(a),'target_points':len(b),'merged_points':len(a)+len(b),
            'distance_target_units':distance,'minimum_overlap_each_direction':min_overlap,'qc':qc,
            'sample_limit':sample_limit,'seed':42,'output_sha256':digest(merged),
            'numpy':np.__version__,'scipy':scipy.__version__,
            'limitations':['Sampled nearest-neighbor QC is not independent survey validation','No deduplication or pose graph optimization','Frame identity is asserted by operator']}
    tmp=output/'report.json.tmp'
    tmp.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    tmp.rename(output/'report.json')
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('source','target','transform','output'):
        p.add_argument(n,type=Path)
    p.add_argument('--source-frame',required=True)
    p.add_argument('--target-frame',required=True)
    p.add_argument('--distance',required=True,type=float)
    p.add_argument('--min-overlap',required=True,type=float)
    p.add_argument('--point-limit',type=int,default=5000000)
    p.add_argument('--sample-limit',type=int,default=100000)
    try:
        print(json.dumps(merge(**vars(p.parse_args())),indent=2,allow_nan=False))
    except (OSError,ValueError,TypeError,KeyError) as e:
        p.exit(1,f'Merge failed: {e}\n')


if __name__=='__main__':
    main()
