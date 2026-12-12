"""Isolated entry point for Photo Cloud research operations."""
import argparse
import json
from pathlib import Path
import sys


def import_android(archive, output):
    # Reuse the Android client's validator, not a second copy of its schema.
    # PyInstaller includes the same module through the desktop --paths entry.
    if not getattr(sys, 'frozen', False):
        desktop = Path(__file__).resolve().parents[3]/'mobile'/'android'/'desktop'
        sys.path.insert(0, str(desktop))
    from import_scan import import_scan
    return import_scan(archive, output)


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


def run_visual_export(operation, source, output, engine, *, cancel_file=None, ratio=1.0, threads=8):
    """Publish a derivative and its report together in a fresh directory."""
    import tempfile
    from portable_dense import new_destination, publish_directory, canonical
    from reconstruct import check_cancel
    source = source.expanduser().resolve(strict=True)
    dest = new_destination(output, source)
    check_cancel(cancel_file)
    with tempfile.TemporaryDirectory(prefix='.visual-export-', dir=dest.parent) as temp:
        stage = Path(temp)/'result'
        stage.mkdir()
        if operation == 'optimize-glb':
            from gltfpack_export import optimize
            report = optimize(source, stage/'visual.glb', engine, ratio=ratio, cancel_file=cancel_file)
        elif operation == 'export-copc':
            from pdal_copc_export import export_copc
            report = export_copc(source, stage/'cloud.copc.laz', engine, threads=threads, cancel_file=cancel_file)
        else:
            raise ValueError('Unknown export')
        (stage/'report.json').write_bytes(canonical(report))
        check_cancel(cancel_file)
        publish_directory(stage, dest)
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='operation', required=True)
    android = sub.add_parser('android')
    android.add_argument('archive', type=Path)
    android.add_argument('output', type=Path)
    video = sub.add_parser('video')
    video.add_argument('source', type=Path)
    video.add_argument('output', type=Path)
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
    cleanup = sub.add_parser('clean', aliases=['clean-statistical'])
    cleanup.add_argument('source', type=Path)
    cleanup.add_argument('output', type=Path)
    cleanup.add_argument('--voxel', type=float, default=0.0)
    cleanup.add_argument('--radius', type=float, default=0.0)
    cleanup.add_argument('--min-neighbors', type=int, default=3)
    cleanup.add_argument('--statistical-neighbors', type=int, default=0)
    cleanup.add_argument('--statistical-std-ratio', type=float, default=2.0)
    cleanup.add_argument('--min-retained', type=float, default=.1)
    cleanup.add_argument('--open3d-python', type=Path)
    cleanup.add_argument('--cancel-file', type=Path)
    for name in ('optimize-glb', 'export-copc'):
        export = sub.add_parser(name)
        for arg in ('source', 'output', 'engine'):
            export.add_argument(arg, type=Path)
        export.add_argument('--cancel-file', type=Path)
        if name == 'optimize-glb':
            export.add_argument('--ratio', type=float, default=1.0)
        else:
            export.add_argument('--threads', type=int, default=8)
    hip = sub.add_parser('hip-replay')
    hip.add_argument('--workspace', dest='source', type=Path, required=True)
    hip.add_argument('--output', dest='destination', type=Path, required=True)
    hip.add_argument('--colmap', type=Path, required=True)
    hip.add_argument('--gpu-index', type=int, default=0)
    hip.add_argument('--max-image-size', type=int, default=1600)
    hip.add_argument('--threads', type=int, default=8)
    hip.add_argument('--cancel-file', type=Path)
    args = vars(p.parse_args(argv))
    operation = args.pop('operation')
    try:
        if operation in ('optimize-glb', 'export-copc'):
            from reconstruct import ReconstructionCancelled
            from texture_worker import TextureCancelled
            try:
                report = run_visual_export(operation, **args)
            except (ReconstructionCancelled, TextureCancelled):
                return 130
        elif operation == 'hip-replay':
            from hip_dense_replay import replay
            from reconstruct import ReconstructionCancelled
            try:
                report = replay(**args)
            except ReconstructionCancelled:
                return 130
            report = {k: v for k, v in report.items() if k != 'input_files'}
        elif operation == 'android':
            report = import_android(**args)
        elif operation == 'video':
            from video_keyframes import select_video
            report = select_video(**args)
            report = {k: v for k, v in report.items() if k != 'frames'}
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
            from reconstruct import ReconstructionCancelled, check_cancel
            try:
                if operation == 'clean-statistical':
                    import tempfile
                    from portable_dense import new_destination, publish_directory
                    dest = new_destination(args.pop('output'), args['source'].resolve())
                    with tempfile.TemporaryDirectory(prefix='.statistical-', dir=dest.parent) as temp:
                        stage = Path(temp)/'result'
                        report = clean(**args, output=stage, deduplicate=True)
                        check_cancel(args.get('cancel_file'))
                        publish_directory(stage, dest)
                else:
                    if args.get('open3d_python') is not None:
                        raise ValueError('Use clean-statistical for an external Open3D interpreter')
                    report = clean(**args, deduplicate=True)
            except ReconstructionCancelled:
                return 130
        print(json.dumps(report, indent=2, allow_nan=False), flush=True)
        return 0
    except Exception as error:
        print(f'Research operation failed: {error}', flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
