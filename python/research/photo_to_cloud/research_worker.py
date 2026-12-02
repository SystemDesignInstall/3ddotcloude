"""Isolated entry point for Photo Cloud research operations."""
import argparse
import json
from pathlib import Path


def run_merge(source, target, output, *, distance, min_overlap, source_scale=1.0, transform=None):
    from auto_registration import run
    from merge_clouds import merge
    output = Path(output)
    if transform is None:
        output.mkdir(exist_ok=False)
        transform = output / 'transform.json'
        run(source, target, transform, source_frame='A', target_frame='B',
            distance=distance, min_overlap=min_overlap, source_scale=source_scale)
        return merge(source, target, transform, output / 'merge', source_frame='A', target_frame='B',
                     distance=distance, min_overlap=min_overlap)
    # A user-supplied report carries the original frame identifiers.
    data = json.loads(Path(transform).read_bytes())
    output.mkdir(exist_ok=False)
    return merge(source, target, transform, output / 'merge', source_frame=data['source_frame'],
                 target_frame=data['target_frame'], distance=distance, min_overlap=min_overlap)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='operation', required=True)
    video = sub.add_parser('video')
    video.add_argument('source', type=Path)
    video.add_argument('output', type=Path)
    combined = sub.add_parser('merge')
    for name in ('source', 'target', 'output'):
        combined.add_argument(name, type=Path)
    combined.add_argument('--distance', type=float, required=True)
    combined.add_argument('--min-overlap', type=float, required=True)
    combined.add_argument('--source-scale', type=float, default=1.0)
    combined.add_argument('--transform', type=Path)
    cleanup = sub.add_parser('clean')
    cleanup.add_argument('source', type=Path)
    cleanup.add_argument('output', type=Path)
    cleanup.add_argument('--voxel', type=float, default=0.0)
    cleanup.add_argument('--radius', type=float, default=0.0)
    cleanup.add_argument('--min-neighbors', type=int, default=3)
    args = vars(p.parse_args(argv))
    operation = args.pop('operation')
    try:
        if operation == 'video':
            from video_keyframes import select_video
            report = select_video(**args)
            report = {k: v for k, v in report.items() if k != 'frames'}
        elif operation == 'merge':
            report = run_merge(**args)
        else:
            from clean_cloud import clean
            report = clean(**args, deduplicate=True)
        print(json.dumps(report, indent=2, allow_nan=False), flush=True)
        return 0
    except Exception as error:
        print(f'Research operation failed: {error}', flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
