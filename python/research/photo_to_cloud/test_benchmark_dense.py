from pathlib import Path
import hashlib
import struct
import tempfile
import unittest
from unittest.mock import patch

from benchmark_dense import benchmark, validate_gpu
from portable_dense import canonical, sha_file

PLY = (b"ply\nformat binary_little_endian 1.0\nelement vertex 4\n"
       b"property float x\nproperty float y\nproperty float z\nend_header\n"
       + struct.pack("<12f", 0,0,0, 1,0,0, 0,1,0, 0,0,1))


class DenseBenchmarkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ws = self.root / "source"
        for name in ("images", "sparse", "stereo/depth_maps"):
            (self.ws / name).mkdir(parents=True)
        for name in ("a.jpg", "b.jpg", "c.jpg"):
            (self.ws / "images" / name).write_bytes(name.encode())
        for name in ("cameras.bin", "images.bin", "points3D.bin"):
            (self.ws / "sparse" / name).write_bytes(name.encode())
        (self.ws / "stereo/patch-match.cfg").write_text("a.jpg\n__all__\nb.jpg\n__all__\nc.jpg\n__all__\n")
        (self.ws / "stereo/fusion.cfg").write_text("a.jpg\nb.jpg\nc.jpg\n")
        (self.ws / "stereo/depth_maps/old.bin").write_bytes(b"old")
        self.engines = self.root / "engines"
        self.engines.mkdir()
        self.output = self.root / "results"
        self.cpu = {"point_count": 4, "densify_seconds": 10, "elapsed_seconds": 12}

    def cpu_worker(self, job, destination, *args):
        destination.mkdir()
        (destination / "dense.ply").write_bytes(PLY)
        return self.cpu

    def fake_gpu(self, source, destination, engine, **kwargs):
        self.assertNotEqual(source, self.ws)
        self.assertFalse((source / "stereo/depth_maps/old.bin").exists())
        self.assertFalse(kwargs["geometric"])
        files = {f.relative_to(source).as_posix(): sha_file(f, lambda: None)
                 for f in source.rglob("*") if f.is_file()}
        destination.mkdir()
        (destination / "dense.ply").write_bytes(PLY)
        return {"input_files": files, "input_identity": hashlib.sha256(canonical(files)).hexdigest(),
                "output": sha_file(destination / "dense.ply", lambda: None), "point_count": 4,
                "settings": {"max_image_size": kwargs["max_image_size"], "threads": kwargs["threads"],
                             "iterations": kwargs["iterations"], "geometric": kwargs["geometric"]},
                "patch_match_seconds": 2, "stereo_fusion_seconds": 1, "elapsed_seconds": 4}

    def run_benchmark(self, gpu):
        with patch("benchmark_dense.execute_job", side_effect=self.cpu_worker), patch(
                "benchmark_dense.verify_result", return_value=self.cpu), patch(
                "benchmark_dense.replay", side_effect=gpu):
            return benchmark(self.ws, self.output, self.engines, hip=self.engines / "colmap")

    def test_same_workspace_and_geometry(self):
        result = self.run_benchmark(self.fake_gpu)
        self.assertTrue(result["gpu"][0]["geometry_vs_cpu"]["passed"])
        self.assertFalse(result["gpu"][0]["device_log_verified"])
        self.assertEqual(result["gpu"][0]["patch_plus_fusion_seconds"], 3)
        self.assertTrue((self.output / "comparison.json").is_file())
        self.assertEqual((self.ws / "stereo/depth_maps/old.bin").read_bytes(), b"old")

    def test_wrong_camera_identity_blocks_summary(self):
        def wrong(*args, **kwargs):
            result = self.fake_gpu(*args, **kwargs)
            result["input_identity"] = "wrong"
            return result
        with self.assertRaisesRegex(ValueError, "snapshot"):
            self.run_benchmark(wrong)
        self.assertFalse((self.output / "comparison.json").exists())
        self.assertTrue((self.output / "cpu/dense.ply").exists())

    def test_tampered_gpu_output_blocks_summary(self):
        def wrong(*args, **kwargs):
            result = self.fake_gpu(*args, **kwargs)
            (args[1] / "dense.ply").write_bytes(b"changed")
            return result
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.run_benchmark(wrong)
        self.assertFalse((self.output / "comparison.json").exists())

    def test_requires_gpu_and_new_destination(self):
        with self.assertRaises(ValueError):
            benchmark(self.ws, self.output, self.engines)
        self.output.mkdir()
        with self.assertRaises(ValueError):
            benchmark(self.ws, self.output, self.engines, hip=self.engines / "colmap")


if __name__ == "__main__":
    unittest.main()
