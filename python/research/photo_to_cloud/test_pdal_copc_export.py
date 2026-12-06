from pathlib import Path
import copy
import json
import tempfile
import unittest

import laspy
import numpy as np

from pdal_copc_export import export_copc, inspect, verify_headers
from reconstruct import ReconstructionCancelled, ReconstructionError


class CopcExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source.las"
        h = laspy.LasHeader(point_format=7, version="1.4")
        h.scales = np.array([.001, .001, .001])
        h.offsets = np.array([100., 200., 300.])
        las = laspy.LasData(h)
        las.x, las.y, las.z = [100.,101.], [200.,202.], [300.,303.]
        las.red = [123,456]
        las.write(self.source)
        self.original = self.source.read_bytes()
        self.out = self.root / "visual.copc.laz"
        self.exe = self.root / "pdal.exe"
        self.exe.write_bytes(b"test double")
        self.before = inspect(self.source)
        self.after = copy.deepcopy(self.before)
        self.after.update(copc=True, compressed=True)
        self.calls = []

    def runner(self, args, cwd, cancel):
        self.calls.append(args)
        pipeline = json.loads(Path(args[2]).read_text())
        self.assertTrue(Path(pipeline[0]["filename"]).samefile(self.source))
        self.assertEqual(pipeline[1]["type"], "writers.copc")
        self.assertEqual(pipeline[1]["forward"], "all")
        self.assertEqual(pipeline[1]["extra_dims"], "all")
        Path(pipeline[1]["filename"]).write_bytes(b"fake COPC")

    def inspector(self, path, require_copc=False):
        return self.after if require_copc else inspect(path)

    def run_export(self, **kw):
        return export_copc(self.source, self.out, self.exe,
                           runner=kw.pop("runner", self.runner),
                           inspector=self.inspector, **kw)

    def test_real_input_header(self):
        self.assertEqual(self.before["points"], 2)
        self.assertEqual(self.before["scales"], [.001]*3)
        self.assertEqual(self.before["mins"], [100.,200.,300.])
        self.assertIn("red", self.before["dimensions"])
        with self.assertRaises(ValueError):
            inspect(self.source, require_copc=True)

    def test_contract(self):
        report = self.run_export()
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.out.read_bytes(), b"fake COPC")
        self.assertEqual(report["validation"], "header_only_not_pointwise_validated")
        self.assertFalse(report["metric_scale_verified"])
        json.dumps(report)

    def test_reject_changed_headers(self):
        for key, value in (("points", 1), ("point_format", 6), ("dimensions", []),
                           ("scales", [.01]*3), ("offsets", [0.]*3),
                           ("mins", [0.]*3), ("maxs", [0.]*3), ("crs_vlrs", [(2112,"x")])):
            with self.subTest(key=key):
                after = copy.deepcopy(self.after)
                after[key] = value
                with self.assertRaises(ValueError):
                    verify_headers(self.before, after)

    def test_invalid_export_not_published(self):
        self.after["points"] = 1
        with self.assertRaises(ValueError):
            self.run_export()
        self.assertFalse(self.out.exists())

    def test_existing_output_protected(self):
        self.out.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            self.run_export()
        self.assertEqual(self.out.read_bytes(), b"keep")
        self.assertEqual(self.calls, [])

    def test_cancel_before_publication(self):
        marker = self.root/"cancel"
        def runner(args, cwd, cancel):
            self.runner(args,cwd,cancel)
            marker.touch()
        with self.assertRaises(ReconstructionCancelled):
            self.run_export(runner=runner,cancel_file=marker)
        self.assertFalse(self.out.exists())

    def test_engine_failure(self):
        def runner(args,cwd,cancel):
            raise ReconstructionError("failed")
        with self.assertRaises(ReconstructionError):
            self.run_export(runner=runner)
        self.assertFalse(self.out.exists())

    def test_invalid_threads(self):
        with self.assertRaises(ValueError):
            self.run_export(threads=0)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
