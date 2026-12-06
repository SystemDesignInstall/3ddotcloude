"""Adapter contract tests; the fake runner does not benchmark native gltfpack."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from gltfpack_export import optimize
from test_texture_worker import make_glb
from texture_worker import TextureError, TextureCancelled


def fixture(count=6, extensions=None):
    return make_glb({
        "asset": {"version": "2.0"},
        "images": [{"uri": "data:image/png;base64,AA=="}],
        "textures": [{"source": 0}],
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        "accessors": [{"count": count}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "extensionsRequired": extensions or [],
    })


class GltfpackExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source.glb"
        self.source.write_bytes(fixture())
        self.original = self.source.read_bytes()
        self.output = self.root / "visual.glb"
        self.exe = self.root / "gltfpack.exe"
        self.exe.write_bytes(b"test double")
        self.calls = []

    def runner(self, args, cwd, cancel):
        self.calls.append(args)
        shutil.copyfile(args[args.index("-i") + 1], args[args.index("-o") + 1])

    def run_export(self, **kwargs):
        return optimize(self.source, self.output, self.exe,
                        runner=kwargs.pop("runner", self.runner), **kwargs)

    def test_default_preserves_source_and_no_simplification(self):
        report = self.run_export()
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.output.read_bytes(), self.original)
        self.assertEqual(report["before"]["triangles_in_meshes"], 2)
        self.assertEqual(report["source_sha256"], report["output_sha256"])
        self.assertEqual(report["representation"], "visual_only")
        self.assertIn("-noq", self.calls[0])
        self.assertNotIn("-si", self.calls[0])
        json.dumps(report)

    def test_explicit_simplification(self):
        def runner(args, cwd, cancel):
            self.assertEqual(args[args.index("-si") + 1], "0.5")
            Path(args[args.index("-o") + 1]).write_bytes(fixture(3))
        self.assertEqual(self.run_export(ratio=0.5, runner=runner)["after"]["triangles_in_meshes"], 1)

    def test_existing_destination_rejected(self):
        self.output.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            self.run_export()
        self.assertEqual(self.output.read_bytes(), b"keep")

    def test_same_destination_rejected(self):
        with self.assertRaises(FileExistsError):
            optimize(self.source, self.source, self.exe, runner=self.runner)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_invalid_ratios_rejected(self):
        for ratio in (0, -1, 1.01, float("nan")):
            with self.subTest(ratio=ratio), self.assertRaises(ValueError):
                self.run_export(ratio=ratio)
        self.assertFalse(self.output.exists())

    def test_lost_triangles_rejected(self):
        def runner(args, cwd, cancel):
            Path(args[args.index("-o") + 1]).write_bytes(fixture(3))
        with self.assertRaises(TextureError):
            self.run_export(runner=runner)
        self.assertFalse(self.output.exists())

    def test_new_required_extension_rejected(self):
        def runner(args, cwd, cancel):
            Path(args[args.index("-o") + 1]).write_bytes(fixture(6, ["EXT_meshopt_compression"]))
        with self.assertRaises(TextureError):
            self.run_export(runner=runner)
        self.assertFalse(self.output.exists())

    def test_invalid_output_rejected(self):
        def runner(args, cwd, cancel):
            Path(args[args.index("-o") + 1]).write_bytes(b"bad")
        with self.assertRaises(TextureError):
            self.run_export(runner=runner)
        self.assertFalse(self.output.exists())

    def test_cancel_before_publication(self):
        marker = self.root / "cancel"
        def runner(args, cwd, cancel):
            self.runner(args, cwd, cancel)
            marker.touch()
        with self.assertRaises(TextureCancelled):
            self.run_export(runner=runner, cancel_file=marker)
        self.assertFalse(self.output.exists())

    def test_runner_failure_leaves_no_output(self):
        def runner(args, cwd, cancel):
            self.runner(args, cwd, cancel)
            raise TextureError("failed")
        with self.assertRaises(TextureError):
            self.run_export(runner=runner)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.source.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
