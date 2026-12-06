"""Isolated entry point for Photo Cloud research operations."""
import argparse
import json
from pathlib import Path


def run_merge(source, target, output, *, distance, min_overlap, source_scale=1.0, transform=None,
              control_pairs=None, estimate_scale=False, auto_scale=False,
              min_scale=.01, max_scale=100.):
    from auto_registration import run
    from merge_clouds import merge
    output = Path(output)
    if auto_scale and (transform is not None or control_pairs is not None or source_scale != 1.0):
        raise ValueError('Automatic scale cannot be combined with manual controls, transform or explicit scale')
    if estimate_scale and control_pairs is None:
        raise ValueError('Scale estimation requires manual control pairs')
    if control_pairs is not None:
        if transform is not None or source_scale != 1.0:
            raise ValueError('Manual controls cannot be combined with a transform or known scale')
        from manual_controls import manual_report
        manual_report(source, target, json.loads(control_pairs), output,
                      threshold=distance, estimate_scale=estimate_scale)
        return merge(source, target, output / 'transform.json', output / 'merge',
                     source_frame='A', target_frame='B', distance=distance, min_overlap=min_overlap)
    if transform is None:
        output.mkdir(exist_ok=False)
        transform = output / 'transform.json'
        run(source, target, transform, source_frame='A', target_frame='B',
            distance=distance, min_overlap=min_overlap, source_scale=source_scale,
            auto_scale=auto_scale, min_scale=min_scale, max_scale=max_scale)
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
    erp = sub.add_parser('erp-video')
    erp.add_argument('source', type=Path)
    erp.add_argument('output', type=Path)
    erp.add_argument('--sample-seconds', type=float, default=1.)
    erp.add_argument('--size', type=int, default=640)
    erp.add_argument('--fov', type=float, default=100.)
    erp.add_argument('--max-groups', type=int, default=200)
    rig = sub.add_parser('erp-rig')
    rig.add_argument('manifest', type=Path)
    rig.add_argument('output', type=Path)
    rig.add_argument('--window', type=int, default=3)
    combined = sub.add_parser('merge')
    for name in ('source', 'target', 'output'):
        combined.add_argument(name, type=Path)
    combined.add_argument('--distance', type=float, required=True)
    combined.add_argument('--min-overlap', type=float, required=True)
    scale_method = combined.add_mutually_exclusive_group()
    scale_method.add_argument('--source-scale', type=float, default=1.0)
    scale_method.add_argument('--auto-scale', action='store_true')
    combined.add_argument('--min-scale', type=float, default=.01)
    combined.add_argument('--max-scale', type=float, default=100.)
    method = combined.add_mutually_exclusive_group()
    method.add_argument('--transform', type=Path)
    method.add_argument('--control-pairs', help='JSON array of paired A/B XYZ rows')
    combined.add_argument('--estimate-scale', action='store_true')
    sessions = sub.add_parser('sessions')
    sessions.add_argument('manifest', type=Path)
    sessions.add_argument('output', type=Path)
    sessions.add_argument('--distance', required=True, type=float)
    sessions.add_argument('--min-overlap', required=True, type=float)
    automatic = sub.add_parser('auto-sessions')
    automatic.add_argument('output', type=Path)
    automatic.add_argument('clouds', type=Path, nargs='+')
    automatic.add_argument('--distance', required=True, type=float)
    automatic.add_argument('--min-overlap', required=True, type=float)
    automatic.add_argument('--translation-limit', required=True, type=float)
    automatic.add_argument('--rotation-limit-deg', required=True, type=float)
    automatic.add_argument('--allow-bridges', action='store_true')
    automatic.add_argument('--optimize', action='store_true')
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
        elif operation == 'erp-video':
            from spherical_video import extract
            report = extract(**args)
            report = {k:v for k,v in report.items() if k != 'groups'}
        elif operation == 'erp-rig':
            from erp_rig import export_rig
            report = export_rig(**args)
            report = {k:v for k,v in report.items() if k != 'images_by_group'}
        elif operation == 'merge':
            report = run_merge(**args)
        elif operation == 'auto-sessions':
            from auto_sessions import discover
            report = discover(**args)
        elif operation == 'sessions':
            from session_export import export_sessions
            report = export_sessions(**args)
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
