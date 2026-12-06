"""Local preferences for explicitly selected external research engines.

Paths are convenience hints, not authorization or evidence of GPU support.
Never launch a program during discovery and never search the working directory.
"""
from pathlib import Path
import json
import os
import tempfile

LABELS = {'hip': 'COLMAP HIP', 'gltfpack': 'gltfpack', 'pdal': 'PDAL', 'open3d_python': 'Open3D Python'}
SCHEMA = 'spatial.photo.engine-preferences.v1'
MAX_BYTES = 64 * 1024


def preferences_path():
    root = os.environ.get('LOCALAPPDATA') if os.name == 'nt' else os.environ.get('XDG_CONFIG_HOME')
    base = Path(root) if root and Path(root).is_absolute() else Path.home()/('.config' if os.name != 'nt' else 'AppData/Local')
    return base/'SpatialPhotoCloud'/'external-engines.json'


def native_path(value, *, preserve_path=False):
    """Return canonical path only for an existing, plausible native program."""
    if not isinstance(value, (str, Path)) or not str(value) or len(str(value)) > 4096:
        return None
    try:
        path = Path(value).expanduser()
        if not path.is_absolute():
            return None
        resolved = path.resolve(strict=True)
        if not resolved.is_file() or path.suffix.casefold() in ('.bat', '.cmd', '.ps1', '.sh', '.py', '.lnk'):
            return None
        if os.name == 'nt' and path.suffix.casefold() != '.exe':
            return None
        if os.name != 'nt' and not os.access(path, os.X_OK):
            return None
        return path if preserve_path else resolved
    except (OSError, RuntimeError, ValueError):
        return None


def load(path=None):
    path = Path(path) if path is not None else preferences_path()
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_BYTES+1)
        if len(raw) > MAX_BYTES:
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get('schema') != SCHEMA or not isinstance(data.get('paths'), dict):
            return {}
        return {key: value for key, value in data['paths'].items()
                if key in LABELS and isinstance(value, str) and 0 < len(value) <= 4096
                and Path(value).is_absolute()}
    except (OSError, ValueError, TypeError):
        return {}


def save(paths, path=None):
    path = Path(path) if path is not None else preferences_path()
    clean = {key: str(value) for key, value in paths.items() if key in LABELS
             and isinstance(value, (str, Path)) and Path(value).is_absolute() and len(str(value)) <= 4096}
    raw = json.dumps({'schema': SCHEMA, 'paths': clean}, ensure_ascii=False, indent=2).encode('utf-8')
    if len(raw) > MAX_BYTES:
        raise ValueError('Preferences exceed size limit')
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.external-engines-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def inventory(paths):
    """Local availability only. Do not execute discovered paths."""
    result = {}
    for key in LABELS:
        value = paths.get(key)
        result[key] = {'configured': bool(value), 'available': native_path(value, preserve_path=key == 'open3d_python') is not None,
                       'path': value or '', 'verified': False}
    return result
