"""Optional gltfpack visual-export adapter; never replaces measured geometry."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import time

from mesh_worker import publish_without_replacement
from texture_worker import inspect_glb, _run_program, _check_cancel, TextureError


def sha256(path, cancel_file=None):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            _check_cancel(cancel_file)
            digest.update(chunk)
    return digest.hexdigest()


def summary(path):
    textures = inspect_glb(path)
    with path.open("rb") as stream:
        stream.seek(12)
        length, kind = struct.unpack("<II", stream.read(8))
        if kind != 0x4E4F534A or length > 64 * 1024 * 1024:
            raise TextureError("Invalid GLB JSON chunk")
        document = json.loads(stream.read(length))
    accessors = document.get("accessors", [])
    triangles = 0
    for mesh in document.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            if primitive.get("mode", 4) != 4:
                raise TextureError("Only triangle-list meshes are supported")
            attrs = primitive.get("attributes", {})
            if "POSITION" not in attrs:
                raise TextureError("Mesh primitive has no positions")
            index = primitive.get("indices", attrs["POSITION"])
            if type(index) is not int or not 0 <= index < len(accessors):
                raise TextureError("Invalid geometry accessor")
            count = accessors[index].get("count")
            if type(count) is not int or count < 3 or count % 3:
                raise TextureError("Invalid triangle count")
            triangles += count // 3
    if not triangles:
        raise TextureError("GLB has no triangle mesh")
    return {**textures, "triangles_in_meshes": triangles,
            "bytes": path.stat().st_size,
            "required_extensions": sorted(document.get("extensionsRequired", []))}


def optimize(source: Path, output: Path, executable: Path, *,
             ratio: float = 1.0, cancel_file: Path | None = None,
             runner=_run_program) -> dict:
    """Create a separate visual GLB using a user-installed native gltfpack."""
    if not 0 < ratio <= 1:
        raise ValueError("Triangle ratio must be in (0, 1]")
    source = source.expanduser().resolve(strict=True)
    executable = executable.expanduser().resolve(strict=True)
    output = output.expanduser().absolute()
    if (source.suffix.lower() != ".glb" or output.suffix.lower() != ".glb"
            or not source.is_file() or not executable.is_file()
            or executable.suffix.lower() in ('.bat', '.cmd', '.ps1', '.sh', '.py', '.lnk')):
        raise ValueError("Choose a GLB input/output and a native gltfpack executable")
    if output.exists() or output.is_symlink() or output.resolve() == source:
        raise FileExistsError("Output must be a new GLB")
    if not output.parent.is_dir():
        raise ValueError("Output directory does not exist")
    if cancel_file is not None:
        cancel_file = cancel_file.absolute()
    _check_cancel(cancel_file)
    started = time.monotonic()
    before = summary(source)
    source_hash = sha256(source, cancel_file)
    executable_hash = sha256(executable, cancel_file)
    # No quantization or compression extensions by default; do not silently
    # simplify the engineering mesh. All output is a visual derivative.
    options = ["-noq", "-kn", "-km", "-ke"]
    if ratio < 1:
        options += ["-si", format(ratio, ".12g")]
    with tempfile.TemporaryDirectory(prefix=".spatial-gltfpack-", dir=output.parent) as temp:
        workspace = Path(temp)
        candidate = workspace / "optimized.glb"
        runner([str(executable), "-i", str(source), "-o", str(candidate), *options],
               workspace, cancel_file)
        _check_cancel(cancel_file)
        after = summary(candidate)
        if set(after["required_extensions"]) - set(before["required_extensions"]):
            raise TextureError("Optimization introduced a required glTF extension")
        if ratio == 1 and after["triangles_in_meshes"] != before["triangles_in_meshes"]:
            raise TextureError("Triangle count changed in no-simplification mode")
        if sha256(source, cancel_file) != source_hash:
            raise TextureError("Input changed during export")
        if sha256(executable, cancel_file) != executable_hash:
            raise TextureError("Optimizer executable changed during export")
        result = {
            "backend": "meshoptimizer/gltfpack",
            "representation": "visual_only",
            "source_sha256": source_hash,
            "output_sha256": sha256(candidate, cancel_file),
            "executable_sha256": executable_hash,
            "requested_triangle_ratio": ratio,
            "options": options,
            "before": before,
            "after": after,
            "elapsed_seconds": time.monotonic() - started,
            "size_reduction_percent": 100 * (1 - after["bytes"] / before["bytes"]),
        }
        _check_cancel(cancel_file)
        publish_without_replacement(candidate, output)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--gltfpack", type=Path, required=True)
    parser.add_argument("--ratio", type=float, default=1.0)
    parser.add_argument("--cancel-file", type=Path)
    args = parser.parse_args()
    try:
        report = optimize(args.input, args.output, args.gltfpack,
                          ratio=args.ratio, cancel_file=args.cancel_file)
    except (OSError, ValueError, TextureError) as exc:
        parser.exit(1, f"GLB export failed: {exc}\n")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
