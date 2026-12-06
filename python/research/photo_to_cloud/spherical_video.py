"""Prepare perspective views from explicitly identified stitched ERP video."""
import hashlib
import json
import math
from pathlib import Path

import cv2
import numpy as np

# ERP axes: x right, y down, z forward. Positive pitch points upward.
VIEWS = (('front', 0, 0), ('right', 90, 0), ('back', 180, 0),
         ('left', -90, 0), ('up', 0, 90), ('down', 0, -90))


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def projection(width, height, size, fov, yaw, pitch):
    if width != 2 * height or height < 2 or not 16 <= size <= 2048:
        raise ValueError('Expected 2:1 ERP and view size 16–2048')
    if not math.isfinite(fov) or not 90 <= fov <= 120:
        raise ValueError('FOV must be 90–120 degrees')
    f = size / (2 * math.tan(math.radians(fov) / 2))
    c = (size - 1) / 2
    a, b = map(math.radians, (yaw, pitch))
    ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
    rotation = np.array([[ca, 0, sa], [0, 1, 0], [-sa, 0, ca]]) @ np.array(
        [[1, 0, 0], [0, cb, -sb], [0, sb, cb]])
    x, y = np.meshgrid((np.arange(size) - c) / f, (np.arange(size) - c) / f)
    rays = np.stack((x, y, np.ones_like(x)), axis=-1) @ rotation.T
    lon = np.arctan2(rays[..., 0], rays[..., 2])
    lat = np.arctan2(-rays[..., 1], np.hypot(rays[..., 0], rays[..., 2]))
    # Horizontal padding wraps the seam; latitude is clamped, never wrapped.
    u = ((lon / (2 * np.pi) + .5) * width - .5) % width + 1
    v = np.clip((.5 - lat / np.pi) * height - .5, 0, height - 1)
    return u.astype('f4'), v.astype('f4'), rotation, [f, f, c, c]


def extract(source, output, *, sample_seconds=1., size=640, fov=100., max_groups=200):
    source, output = Path(source), Path(output)
    if source.suffix.lower() not in ('.mp4', '.mov', '.avi', '.mkv') or not source.is_file():
        raise ValueError('Select an already stitched ERP video; raw INSV is not supported')
    if not math.isfinite(sample_seconds) or sample_seconds <= 0 or type(size) is not int or not 16 <= size <= 2048:
        raise ValueError('Invalid sample interval or view size')
    if not math.isfinite(fov) or not 90 <= fov <= 120 or type(max_groups) is not int or not 1 <= max_groups <= 1000:
        raise ValueError('Invalid FOV or group limit')
    if output.exists():
        raise ValueError('Output directory must be new')
    original = digest(source)
    cap = cv2.VideoCapture(str(source))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS))
        if not cap.isOpened() or not math.isfinite(fps) or fps <= 0:
            raise ValueError('Cannot decode video or determine nominal FPS')
        ok, frame = cap.read()
        if not ok:
            raise ValueError('No decodable frames')
        h, w = frame.shape[:2]
        if w != 2*h or h < 2 or w > 16384:
            raise ValueError('Expected stitched 2:1 ERP, at most 16384 pixels wide')
        maps = [(name, *projection(w, h, size, fov, yaw, pitch)) for name, yaw, pitch in VIEWS]
        stride = max(1, round(sample_seconds * fps))
        output.mkdir(exist_ok=False)
        images = output/'views'
        images.mkdir()
        groups, index = [], 0
        while ok:
            if frame.shape[:2] != (h,w):
                raise ValueError('Variable frame resolution')
            if index % stride == 0:
                if len(groups) >= max_groups:
                    raise ValueError('Group limit exceeded; use a larger sampling interval')
                padded = np.concatenate((frame[:, -1:], frame, frame[:, :1]), axis=1)
                views = []
                for name, u, v, rotation, intrinsics in maps:
                    image = cv2.remap(padded, u, v, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                    relative = f'views/frame_{index:09d}_{name}.jpg'
                    success, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 95])
                    if not success:
                        raise RuntimeError('JPEG encoding failed')
                    path = output/relative
                    path.write_bytes(data.tobytes())
                    views.append(dict(view=name, file=relative, sha256=digest(path)))
                groups.append(dict(frame_index=index, estimated_seconds=index/fps, views=views))
            index += 1
            ok, frame = cap.read()
        if digest(source) != original:
            raise ValueError('Source changed during extraction')
        result = dict(schema='spatial.research.erp-virtual-views.v1', status='prepared_not_reconstructed',
                      source_sha256=original, projection='equirectangular_operator_declared',
                      source_width=w, source_height=h, nominal_fps=fps, decoded_frames=index,
                      timestamp_basis='frame index / nominal FPS, not PTS',
                      parameters=dict(sample_seconds=sample_seconds, size=size, fov_deg=fov, max_groups=max_groups),
                      convention='column vectors; ERP x right, y down, z forward; virtual OpenCV camera axes',
                      virtual_cameras=[dict(view=n, erp_from_camera=rot.tolist(), translation=[0,0,0],
                                            pinhole_fx_fy_cx_cy=k, width=size, height=size)
                                       for n, _, _, rot, k in maps],
                      selected_groups=len(groups), selected_frames=len(groups)*len(maps), groups=groups,
                      opencv=cv2.__version__, numpy=np.__version__,
                      limitations=['Same group shares one virtual center; no physical baseline',
                                   'No stitching, calibrated rig reconstruction, metric scale or true timestamps',
                                   'Decode failure may appear as EOF; inspect coverage before use'])
        pending = output/'manifest.json.tmp'
        pending.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n', encoding='utf-8')
        pending.rename(output/'manifest.json')
        return result
    finally:
        cap.release()
