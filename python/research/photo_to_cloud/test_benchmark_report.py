from pathlib import Path
import csv
import json
import tempfile
import unittest

from benchmark_report import compare, dataset_identity


class BenchmarkReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.images = self.root / "photos"
        self.images.mkdir()
        self.names = ["0.jpg", "1.jpg", "2.jpg"]
        for name in self.names:
            (self.images / name).write_bytes(name.encode())

    def run_folder(self, name, seconds, names=None):
        folder = self.root / name
        folder.mkdir()
        report = {"status": "succeeded", "input_images": self.names if names is None else names,
                  "registered_images": 3, "point_count": 123, "feature_extraction_seconds": 1.0,
                  "reconstruction_quality": {"registered_fraction": 1.0}}
        model = {"status": "succeeded", "stage": "complete", "elapsed_seconds": seconds,
                 "mesh_faces": 45, "quality_profile": name}
        for filename, data in (("report.json", report), ("model-report.json", model)):
            (folder / filename).write_text(json.dumps(data), encoding="utf-8")
        (folder / "model.glb").write_bytes(b"fixture")
        (folder / "dense.ply").touch()
        return folder

    def test_comparison_and_missing_values(self):
        a, b = self.run_folder("fast", 10), self.run_folder("detail", 20)
        output = self.root / "comparison"
        result = compare(self.images, [a,b], output)
        self.assertEqual(result["runs"][1]["speed_ratio_vs_first"], 0.5)
        self.assertIsNone(result["runs"][0]["mesh_seconds"])
        with (output / "benchmark.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 2)

    def test_reject_other_inputs(self):
        a = self.run_folder("bad", 10, ["other.jpg"])
        output = self.root / "comparison"
        with self.assertRaisesRegex(ValueError, "Different input"):
            compare(self.images, [a], output)
        self.assertFalse(output.exists())

    def test_dataset_hash_changes_with_bytes(self):
        before, _ = dataset_identity(self.images)
        (self.images / "0.jpg").write_bytes(b"changed")
        after, _ = dataset_identity(self.images)
        self.assertNotEqual(before, after)


if __name__ == "__main__":
    unittest.main()
