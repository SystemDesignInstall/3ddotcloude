from pathlib import Path
import tempfile
import unittest

from hip_dense_replay import replay
from reconstruct import ReconstructionError, ReconstructionCancelled

PLY = (b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\n"
       b"property float y\nproperty float z\nend_header\n0 0 0\n")


class DenseReplayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ws = self.root / "source"
        for folder in ("images", "sparse", "stereo/depth_maps"):
            (self.ws / folder).mkdir(parents=True)
        for name in ("a.jpg", "b.jpg", "c.jpg"):
            (self.ws / "images" / name).write_bytes(name.encode())
        for name in ("cameras.bin", "images.bin", "points3D.bin"):
            (self.ws / "sparse" / name).write_bytes(name.encode())
        (self.ws / "stereo/patch-match.cfg").write_text("a.jpg\n__auto__, 20\nb.jpg\na.jpg, c.jpg\nc.jpg\n__all__\n")
        (self.ws / "stereo/fusion.cfg").write_text("a.jpg\nb.jpg\nc.jpg\n")
        (self.ws / "stereo/depth_maps/old.bin").write_bytes(b"old")
        self.exe = self.root / "colmap"
        self.exe.write_bytes(b"trusted test double")
        self.out = self.root / "output"
        self.calls = []

    def runner(self, args, cwd, cancel):
        self.calls.append(args)
        self.assertNotEqual(cwd, self.ws)
        self.assertFalse((cwd / "stereo/depth_maps/old.bin").exists())
        if args[1] == "stereo_fusion":
            Path(args[args.index("--output_path") + 1]).write_bytes(PLY)

    def run_replay(self, **kw):
        return replay(self.ws, self.out, self.exe, runner=kw.pop("runner", self.runner), **kw)

    def test_roundtrip(self):
        result = self.run_replay(gpu_index=2, max_image_size=1280, threads=4)
        self.assertEqual([x[1] for x in self.calls], ["patch_match_stereo", "stereo_fusion"])
        self.assertIn("2", self.calls[0])
        self.assertIn("1280", self.calls[0])
        self.assertIn("geometric", self.calls[1])
        self.assertEqual(result["point_count"], 1)
        self.assertFalse(result["gpu_verified"])
        self.assertFalse(result["metric_scale_verified"])
        self.assertEqual((self.out / "dense.ply").read_bytes(), PLY)
        self.assertTrue((self.out / "report.json").is_file())
        self.assertEqual((self.ws / "stereo/depth_maps/old.bin").read_bytes(), b"old")
        self.assertNotIn("stereo/depth_maps/old.bin", result["input_files"])

    def test_photometric(self):
        self.run_replay(geometric=False)
        self.assertIn("photometric", self.calls[1])
        self.assertEqual(self.calls[0][-1], "0")

    def test_config_unknown_image_rejected(self):
        (self.ws / "stereo/patch-match.cfg").write_text("../outside.jpg\n__auto__, 20\n")
        with self.assertRaises(ValueError):
            self.run_replay()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.out.exists())

    def test_existing_destination_rejected(self):
        self.out.mkdir()
        with self.assertRaises(ValueError):
            self.run_replay()
        self.assertEqual(self.calls, [])

    def test_bad_gpu_index(self):
        with self.assertRaises(ValueError):
            self.run_replay(gpu_index=-1)
        self.assertEqual(self.calls, [])

    def test_failed_stage_not_published(self):
        def fail(args, cwd, cancel):
            raise ReconstructionError("failed")
        with self.assertRaises(ReconstructionError):
            self.run_replay(runner=fail)
        self.assertFalse(self.out.exists())

    def test_cancellation_between_stages(self):
        marker = self.root / "cancel"
        def cancel(args, cwd, path):
            self.runner(args, cwd, path)
            marker.touch()
        with self.assertRaises(ReconstructionCancelled):
            self.run_replay(runner=cancel, cancel_file=marker)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.out.exists())

    def test_research_worker_dispatch(self):
        from unittest.mock import patch
        from research_worker import main
        args = ['hip-replay', '--workspace', str(self.ws), '--output', str(self.out),
                '--colmap', str(self.exe), '--gpu-index', '1', '--threads', '16']
        with patch('hip_dense_replay.replay', return_value={'point_count':1}) as engine:
            self.assertEqual(main(args), 0)
            self.assertEqual(engine.call_args.kwargs['gpu_index'], 1)
            self.assertEqual(engine.call_args.kwargs['threads'], 16)
        with patch('hip_dense_replay.replay', side_effect=ReconstructionCancelled('cancelled')):
            self.assertEqual(main(args), 130)

    def test_input_identity_stable_across_gpu_settings(self):
        first = self.run_replay()
        self.out = self.root / "second"
        second = self.run_replay(gpu_index=1)
        self.assertEqual(first["input_identity"], second["input_identity"])


if __name__ == "__main__":
    unittest.main()
