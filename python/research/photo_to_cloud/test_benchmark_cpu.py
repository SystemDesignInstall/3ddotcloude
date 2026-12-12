import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from benchmark_cpu import sweep
from lan_features import PAIRING_ENV


class CpuSweepTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.images = self.root / "images"
        self.images.mkdir()
        self.names = ["a.jpg", "b.jpg", "c.jpg"]
        for name in self.names:
            (self.images / name).write_bytes(name.encode())
        self.engines = self.root / "engines"
        self.engines.mkdir()
        self.output = self.root / "results"
        self.calls = []
        engine_patch = patch("benchmark_cpu.engine_identity", return_value={"DensifyPointCloud": "fixture"})
        engine_patch.start()
        self.addCleanup(engine_patch.stop)

    def fake_worker(self, command, **kwargs):
        self.assertNotIn(PAIRING_ENV, kwargs["env"])
        self.assertNotIn("--reuse-features", command)
        self.assertEqual(command[command.index("--matching-strategy") + 1], "exhaustive")
        count = int(command[command.index("--threads") + 1])
        self.calls.append(count)
        folder = Path(command[command.index("--output") + 1])
        folder.mkdir()
        report = {"status": "succeeded", "input_images": self.names, "mode": "dense-cpu",
                  "threads": count, "registered_images": 3, "point_count": 123,
                  "feature_cache": {"status": "disabled"}, "matching_cache": {"status": "disabled"},
                  "matching_strategy": {"requested": "exhaustive", "effective": "exhaustive"},
                  "dense_settings": {"profile": "fast", "resolution_level": 2,
                                     "min_resolution_px": 320, "max_resolution_px": 1280},
                  "feature_extraction_seconds": 1.0,
                  "reconstruction_quality": {"registered_fraction": 1.0}}
        model = {"status": "succeeded", "stage": "complete", "elapsed_seconds": 100 / count,
                 "mesh_faces": 45, "quality_profile": "fast"}
        (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
        (folder / "model-report.json").write_text(json.dumps(model), encoding="utf-8")
        (folder / "model.glb").write_bytes(b"fixture")
        (folder / "dense.ply").touch()
        return subprocess.CompletedProcess(command, 0)

    def test_round_order_medians_and_no_lan(self):
        with patch.dict(os.environ, {PAIRING_ENV: "not-used"}), patch(
                "benchmark_cpu.subprocess.run", side_effect=self.fake_worker):
            result = sweep(self.images, self.output, self.engines, [16, 24, 32])
        self.assertEqual(self.calls, [16, 24, 32, 32, 24, 16])
        self.assertEqual(result["groups"][1]["median_seconds"]["elapsed_seconds"], 100 / 24)
        self.assertIsNone(result["groups"][1]["median_seconds"]["mesh_seconds"])
        self.assertTrue((self.output / "sweep.json").is_file())
        self.assertTrue((self.output / "comparison" / "benchmark.csv").is_file())
        self.assertEqual(len(list(self.output.glob("*.log"))), 6)

    def test_reject_input_change_during_run(self):
        def changed(command, **kwargs):
            result = self.fake_worker(command, **kwargs)
            (self.images / "a.jpg").write_bytes(b"changed")
            return result
        with patch("benchmark_cpu.subprocess.run", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "Input image bytes"):
                sweep(self.images, self.output, self.engines, [16, 24])
        self.assertFalse((self.output / "sweep.json").exists())

    def test_failed_worker_preserves_log_without_success_summary(self):
        with patch("benchmark_cpu.subprocess.run", return_value=subprocess.CompletedProcess([], 9)):
            with self.assertRaisesRegex(RuntimeError, "Worker failed"):
                sweep(self.images, self.output, self.engines, [16, 24])
        self.assertTrue((self.output / "r01-t16.log").exists())
        self.assertFalse((self.output / "sweep.json").exists())

    def test_invalid_threads_and_destination_are_rejected(self):
        for threads, output in [([16, 16], self.output), ([16, 65], self.output),
                                ([16, 24], self.images / "results")]:
            with self.assertRaises(ValueError):
                sweep(self.images, output, self.engines, threads)
        self.assertFalse(self.output.exists())

    def test_reject_cached_run(self):
        def cached(command, **kwargs):
            result = self.fake_worker(command, **kwargs)
            report = Path(command[command.index("--output") + 1]) / "report.json"
            value = json.loads(report.read_text(encoding="utf-8"))
            value["matching_cache"]["status"] = "hit"
            report.write_text(json.dumps(value), encoding="utf-8")
            return result
        with patch("benchmark_cpu.subprocess.run", side_effect=cached):
            with self.assertRaisesRegex(ValueError, "settings differ"):
                sweep(self.images, self.output, self.engines, [16, 24])
        self.assertFalse((self.output / "sweep.json").exists())


if __name__ == "__main__":
    unittest.main()
