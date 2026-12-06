"""Launch separately installed engines without PyInstaller's private DLL search path.

Only use for trusted external programs, never for frozen self-worker invocations.
The Windows DLL setting is process-global: callers must serialize native launches.
"""
import os
from pathlib import Path
import signal
import subprocess
import sys


def launch(args, cwd, *, clean_python=False):
    env = dict(os.environ)
    if clean_python:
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

