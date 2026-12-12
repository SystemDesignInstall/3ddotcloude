from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from portable_dense import create_job, execute_job, read_job, verify_result


class PortableDenseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "workspace"
        (self.ws / "images").mkdir(parents=True)
        (self.ws / "sparse").mkdir()
        for name in ("a.jpg", "b.jpg", "c.jpg"):
            (self.ws / "images" / name).write_bytes(name.encode())
        for name in ("cameras.bin", "images.bin", "points3D.bin"):
            (self.ws / "sparse" / name).write_bytes(name.encode())
        self.job = self.root / "job"
        self.result = self.root / "result"
        self.engine = self.root / "engine"
        self.engine.write_bytes(b"engine")

    def create(self):
        return create_job(self.ws, self.job, "fast")

    def fake_run(self, args, cwd, cancel):
        output = Path(args[args.index("-o") + 1])
        output.write_bytes(b"scene")
        if output.name == "dense.mvs":
            output.with_suffix(".ply").write_bytes(
                b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\n"
                b"property float y\nproperty float z\nend_header\n0 0 0\n")

    def test_roundtrip(self):
        manifest = self.create()
        self.assertEqual(read_job(self.job)["job_id"], manifest["job_id"])
        with patch("portable_dense.executable", return_value=self.engine), patch("portable_dense.run_program", side_effect=self.fake_run):
            result = execute_job(self.job, self.result, self.root, 2)
        self.assertEqual(result["point_count"], 1)
        self.assertEqual(verify_result(self.job, self.result)["job_id"], manifest["job_id"])
        (self.result / "dense.ply").write_bytes(b"modified")
        with self.assertRaises(ValueError):
            verify_result(self.job, self.result)

    def test_changed_input_never_launches_engine(self):
        self.create()
        (self.job / "workspace/images/a.jpg").write_bytes(b"changed")
        with patch("portable_dense.executable", return_value=self.engine), patch("portable_dense.run_program") as runner:
            with self.assertRaisesRegex(ValueError, "checksum"):
                execute_job(self.job, self.result, self.root, 2)
            runner.assert_not_called()
        self.assertFalse(self.result.exists())

    def test_reject_existing_output(self):
        self.create()
        with self.assertRaises(ValueError):
            self.create()


if __name__ == "__main__":
    unittest.main()
