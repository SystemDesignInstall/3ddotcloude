"""Optional external Open3D process for the frozen desktop, with no pickle IPC."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import numpy as np
from reconstruct import check_cancel, ReconstructionError

WORKER = r"""
import sys
import numpy as np
import open3d as o3d
if sys.version_info[:2] != (3, 12) or o3d.__version__ != '0.19.0':
    raise RuntimeError('Open3D 0.19.0 and Python 3.12 required')
points = np.load(sys.argv[1], allow_pickle=False)
cloud = o3d.geometry.PointCloud()
cloud.points = o3d.utility.Vector3dVector(points)
_, indices = cloud.remove_statistical_outlier(nb_neighbors=int(sys.argv[3]), std_ratio=float(sys.argv[4]))
np.save(sys.argv[2], np.asarray(indices, dtype=np.int64), allow_pickle=False)
"""


def launch(args, cwd):
    env = dict(os.environ)
    for key in ('PYTHONHOME', 'PYTHONPATH'):
        env.pop(key, None)
    if getattr(sys, 'frozen', False):
        if 'LD_LIBRARY_PATH_ORIG' in env:
            env['LD_LIBRARY_PATH'] = env['LD_LIBRARY_PATH_ORIG']
        else:
            env.pop('LD_LIBRARY_PATH', None)
    kwargs = dict(cwd=cwd, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if os.name != 'nt':
        kwargs['start_new_session'] = True
    if os.name == 'nt' and getattr(sys, 'frozen', False):
        # PyInstaller's private DLL search directory must not leak into an
        # independently installed interpreter. This worker launches serially.
        import ctypes
        kernel = ctypes.windll.kernel32
        if not kernel.SetDllDirectoryW(None):
            raise OSError('Cannot reset frozen DLL search directory')
        try:
            return subprocess.Popen(args, **kwargs)
        finally:
            kernel.SetDllDirectoryW(str(sys._MEIPASS))
    return subprocess.Popen(args, **kwargs)


def stop(process):
    if process.poll() is not None:
        return
    if os.name == 'nt':
        # A Windows venv redirector may spawn the real interpreter.
        tool = Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32'/'taskkill.exe'
        try:
            subprocess.run([str(tool), '/PID', str(process.pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if os.name != 'nt':
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.kill()
        process.wait()


def run(args, cwd, cancel_file):
    check_cancel(cancel_file)
    process = launch(args, cwd)
    deadline = time.monotonic() + 3600
    try:
        while process.poll() is None:
            check_cancel(cancel_file)
            if time.monotonic() >= deadline:
                raise ReconstructionError('External Open3D timed out')
            time.sleep(.1)
        check_cancel(cancel_file)
        if process.returncode:
            raise ReconstructionError('External Open3D failed; verify Python 3.12 / Open3D 0.19.0 in the selected environment')
    finally:
        stop(process)


def external_indices(points, neighbors, std_ratio, python, cancel_file=None, runner=run):
    from engine_preferences import native_path
    executable = native_path(python, preserve_path=True)
    if executable is None:
        raise ValueError('Select a trusted Python 3.12 executable with Open3D 0.19.0')
    check_cancel(cancel_file)
    with tempfile.TemporaryDirectory(prefix='spatial-open3d-') as tmp:
        folder = Path(tmp)
        source, target = folder/'points.npy', folder/'indices.npy'
        np.save(source, np.ascontiguousarray(points, dtype=np.float64), allow_pickle=False)
        runner([str(executable), '-I', '-u', '-c', WORKER, str(source), str(target),
                str(neighbors), str(std_ratio)], folder, cancel_file)
        check_cancel(cancel_file)
        if not target.is_file() or target.stat().st_size > len(points)*8 + 65536:
            raise ValueError('Invalid external Open3D result size')
        data = np.load(target, allow_pickle=False, mmap_mode='r', max_header_size=10000)
        try:
            if data.ndim != 1 or data.dtype != np.dtype('int64') or len(data) > len(points):
                raise ValueError('Invalid external Open3D index array')
            return np.array(data)
        finally:
            del data
