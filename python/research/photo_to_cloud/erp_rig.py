"""Validate spherical extraction and export a COLMAP virtual rig dataset."""
import hashlib
import json
import math
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

from spherical_video import VIEWS, digest

NAMES = tuple(name for name, _, _ in VIEWS)


def export_rig(manifest, output, *, window=3):
    manifest, output = Path(manifest).resolve(strict=True), Path(output).resolve()
    root = manifest.parent
    if output.exists() or output.is_relative_to(root):
        raise ValueError('Choose a new output directory outside the extraction')
    if type(window) is not int or not 1 <= window <= 10:
        raise ValueError('Matching window must be 1–10 groups')
    raw = manifest.read_bytes()
    doc = json.loads(raw)
    if (doc.get('schema') != 'spatial.research.erp-virtual-views.v1' or
            doc.get('status') != 'prepared_not_reconstructed' or
            doc.get('projection') != 'equirectangular_operator_declared'):
        raise ValueError('Expected completed ERP extraction manifest')
    size = doc['parameters']['size']
    fov = doc['parameters']['fov_deg']
    if type(size) is not int or not 16 <= size <= 2048 or not math.isfinite(fov) or not 90 <= fov <= 120:
        raise ValueError('Invalid virtual calibration')
    f = size / (2 * math.tan(math.radians(fov) / 2))
    c = (size - 1) / 2
    cameras = doc['virtual_cameras']
    if len(cameras) != 6 or {cam['view'] for cam in cameras} != set(NAMES):
        raise ValueError('Expected six distinct camera directions')
    by_name = {cam['view']: cam for cam in cameras}
    config = []
    for name, yaw, pitch in VIEWS:
        cam = by_name[name]
        # Same rotation convention as the ERP projection, independently checked.
        expected = Rotation.from_euler('y', yaw, degrees=True).as_matrix() @ Rotation.from_euler('x', pitch, degrees=True).as_matrix()
        r = np.asarray(cam['erp_from_camera'], dtype=float)
        k = np.asarray(cam['pinhole_fx_fy_cx_cy'], dtype=float)
        t = np.asarray(cam['translation'], dtype=float)
        if (r.shape != (3,3) or k.shape != (4,) or t.shape != (3,) or
                not np.allclose(r, expected, atol=1e-10, rtol=0) or not np.array_equal(t, np.zeros(3)) or
                not np.allclose(k, [f,f,c,c], atol=1e-8, rtol=0) or
                cam['width'] != size or cam['height'] != size):
            raise ValueError(f'Invalid virtual calibration: {name}')
        entry = dict(image_prefix=name+'/', camera_model_name='PINHOLE',
                     camera_params=[f,f,c+.5,c+.5])
        if name == 'front':
            entry['ref_sensor'] = True
        else:
            # Manifest maps camera to ERP, COLMAP expects rig to camera.
            q = Rotation.from_matrix(r.T).as_quat()
            entry.update(cam_from_rig_rotation=q[[3,0,1,2]].tolist(), cam_from_rig_translation=[0,0,0])
        config.append(entry)
    groups = doc['groups']
    if (not 2 <= len(groups) <= 1000 or doc['selected_groups'] != len(groups) or
            doc['selected_frames'] != 6*len(groups)):
        raise ValueError('Expected at least two complete groups with consistent counts')
    entries, previous = [], -1
    for group in groups:
        idx = group['frame_index']
        if type(idx) is not int or not previous < idx < doc['decoded_frames'] or idx > 999999999:
            raise ValueError('Invalid frame index order')
        previous = idx
        views = group['views']
        if len(views) != 6 or {v['view'] for v in views} != set(NAMES):
            raise ValueError('Incomplete or duplicate views')
        row = []
        for item in sorted(views, key=lambda x:NAMES.index(x['view'])):
            name = item['view']
            relative = f'views/frame_{idx:09d}_{name}.jpg'
            if item['file'] != relative:
                raise ValueError('Unexpected view path')
            src = root/relative
            if src.resolve(strict=True) != src or not src.is_file():
                raise ValueError('View must be a regular file within extraction')
            h = item['sha256']
            if not isinstance(h,str) or len(h)!=64 or any(x not in '0123456789abcdef' for x in h):
                raise ValueError('Invalid view hash')
            row.append((src,f'{name}/frame_{idx:09d}.jpg',h))
        entries.append(row)
    output.mkdir(exist_ok=False)
    for name in NAMES:
        (output/'images'/name).mkdir(parents=True)
    for row in entries:
        for src, name, expected_hash in row:
            # Hash the exact bytes that are copied; no re-encoding.
            if src.stat().st_size > 32*1024*1024:
                raise ValueError('View exceeds byte limit')
            data = src.read_bytes()
            if len(data)>32*1024*1024 or hashlib.sha256(data).hexdigest()!=expected_hash:
                raise ValueError('View hash mismatch or byte limit exceeded')
            img = cv2.imdecode(np.frombuffer(data,dtype=np.uint8),cv2.IMREAD_COLOR)
            if img is None or img.shape != (size,size,3):
                raise ValueError('Invalid virtual image dimensions')
            (output/'images'/name).write_bytes(data)
    config_path = output/'rig_config.json'
    config_path.write_text(json.dumps([{'cameras':config}],indent=2,allow_nan=False)+'\n',encoding='utf-8')
    pairs_path = output/'pairs.txt'
    count = 0
    with pairs_path.open('x',encoding='utf-8',newline='\n') as stream:
        for i,row in enumerate(entries):
            for other in entries[i+1:i+1+window]:
                for _,a,_ in row:
                    for _,b,_ in other:
                        stream.write(f'{a} {b}\n')
                        count += 1
    if manifest.read_bytes() != raw:
        raise ValueError('Manifest changed during export')
    result = dict(schema='spatial.research.erp-rig-export.v1',status='prepared_not_reconstructed',
                  input_manifest_sha256=hashlib.sha256(raw).hexdigest(),
                  rig_config_sha256=digest(config_path),pairs_sha256=digest(pairs_path),
                  virtual_cameras=6,groups=len(entries),images=6*len(entries),
                  matching_window=window,candidate_pairs=count,
                  images_by_group=[[dict(file='images/'+name,sha256=h) for _,name,h in row] for row in entries],
                  limitations=['No feature matching or reconstruction performed',
                               'All views within a group share one center; metric scale unknown',
                               'Pair list is a proposal, not measured overlap'])
    pending = output/'rig_report.json.tmp'
    pending.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    pending.rename(output/'rig_report.json')
    return result
