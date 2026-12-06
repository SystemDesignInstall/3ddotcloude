"""Experimental video-to-photo import, independent of AIM-SLAM and COLMAP."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import cv2
import numpy as np


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def select_video(source, output, *, sample_seconds=0.25, max_gap=2.0,
                 min_sharpness=35.0, min_change=7.0):
    source, output = Path(source), Path(output)
    values = (sample_seconds, max_gap, min_sharpness, min_change)
    if not all(math.isfinite(v) for v in values) or not (
            0 < sample_seconds <= max_gap and min_sharpness >= 0 and 0 <= min_change <= 255):
        raise ValueError('Invalid selection thresholds')
    if not source.is_file():
        raise ValueError('Video file not found')
    original_hash = sha256(source)
    cap = cv2.VideoCapture(str(source))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS))
        if not cap.isOpened() or not math.isfinite(fps) or fps <= 0:
            raise ValueError('Cannot open video or determine frame rate')
        stride = max(1, round(sample_seconds * fps))
        gap_frames = max(stride, math.ceil(max_gap * fps))
        output.mkdir(parents=False, exist_ok=False)
        images = output / 'images'
        images.mkdir()
        selected = []
        previous = None
        last_index = None
        index = sampled = rejected_blur = rejected_change = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if index % stride == 0:
                sampled += 1
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                height, width = gray.shape
                factor = min(1.0, 640 / max(height, width))
                scaled = cv2.resize(gray, (max(1, round(width * factor)), max(1, round(height * factor))), interpolation=cv2.INTER_AREA)
                sharpness = float(cv2.Laplacian(scaled, cv2.CV_64F).var())
                thumb = cv2.resize(scaled, (96, 96), interpolation=cv2.INTER_AREA)
                change = None if previous is None else float(cv2.absdiff(thumb, previous).mean())
                gap = last_index is None or index - last_index >= gap_frames
                if sharpness < min_sharpness:
                    rejected_blur += 1
                elif previous is not None and not gap and change < min_change:
                    rejected_change += 1
                else:
                    name = f'frame_{index:09d}.jpg'
                    ok, data = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
                    if not ok:
                        raise RuntimeError('JPEG encoding failed')
                    (images / name).write_bytes(data.tobytes())
                    selected.append({'file': f'images/{name}', 'frame_index': index,
                                     'estimated_seconds': index / fps, 'sharpness': sharpness,
                                     'change': change, 'reason': 'first' if previous is None else 'max_gap' if gap else 'change',
                                     'width': width, 'height': height,
                                     'sha256': sha256(images / name)})
                    previous, last_index = thumb, index
            index += 1
        if not selected:
            raise RuntimeError('No usable frames; no success manifest written')
        if original_hash != sha256(source):
            raise RuntimeError('Source changed during extraction')
        manifest = {'schema': 'spatial.research.video-keyframes.v1', 'source': str(source.resolve()),
                    'source_sha256': original_hash, 'opencv': cv2.__version__, 'nominal_fps': fps,
                    'timestamp_basis': 'frame_index / nominal_fps (estimate, not PTS)',
                    'parameters': dict(sample_seconds=sample_seconds, max_gap=max_gap,
                                       min_sharpness=min_sharpness, min_change=min_change),
                    'decoded_frames': index, 'sampled_frames': sampled, 'rejected_blur': rejected_blur,
                    'rejected_change': rejected_change, 'selected_frames': len(selected), 'frames': selected}
        temporary = output / 'manifest.json.tmp'
        temporary.write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding='utf-8')
        temporary.replace(output / 'manifest.json')
        return manifest
    finally:
        cap.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('video', type=Path)
    parser.add_argument('output', type=Path, help='New directory; existing directories are never overwritten')
    parser.add_argument('--sample-seconds', type=float, default=0.25)
    parser.add_argument('--max-gap', type=float, default=2.0)
    parser.add_argument('--min-sharpness', type=float, default=35.0)
    parser.add_argument('--min-change', type=float, default=7.0)
    args = parser.parse_args()
    try:
        result = select_video(args.video, args.output, sample_seconds=args.sample_seconds,
                              max_gap=args.max_gap, min_sharpness=args.min_sharpness, min_change=args.min_change)
    except (ValueError, RuntimeError, OSError, cv2.error) as error:
        parser.exit(1, f'Extraction failed: {error}\n')
    print(json.dumps({key: value for key, value in result.items() if key != 'frames'}, indent=2))


if __name__ == '__main__':
    main()
