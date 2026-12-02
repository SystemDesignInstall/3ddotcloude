import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from video_keyframes import select_video, sha256


class KeyframeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'input.avi'
        writer = cv2.VideoWriter(str(self.source), cv2.VideoWriter_fourcc(*'MJPG'), 10, (160, 120))
        self.assertTrue(writer.isOpened(), 'MJPG encoder required for synthetic fixture')
        rng = np.random.default_rng(42)
        a = rng.integers(0, 256, (120, 160, 3), dtype=np.uint8)
        b = rng.integers(0, 256, (120, 160, 3), dtype=np.uint8)
        for frame in [a]*10 + [b]*10 + [np.zeros_like(a)]*10 + [b]*10:
            writer.write(frame)
        writer.release()

    def test_select_and_provenance(self):
        out = self.root / 'out'
        digest = sha256(self.source)
        result = select_video(self.source, out, sample_seconds=0.2, max_gap=1.0, min_change=7)
        self.assertEqual(result['decoded_frames'], 40)
        self.assertEqual(result['sampled_frames'], 20)
        self.assertEqual(result['rejected_blur'], 5)
        self.assertEqual([x['frame_index'] for x in result['frames']], [0, 10, 30])
        self.assertEqual(sha256(self.source), digest)
        self.assertEqual(result, json.loads((out / 'manifest.json').read_text()))
        for frame in result['frames']:
            self.assertEqual(sha256(out / frame['file']), frame['sha256'])

    def test_no_overwrite(self):
        out = self.root / 'out'
        out.mkdir()
        with self.assertRaises(FileExistsError):
            select_video(self.source, out)

    def test_no_usable_frames(self):
        out = self.root / 'out'
        with self.assertRaises(RuntimeError):
            select_video(self.source, out, min_sharpness=1e12)
        self.assertFalse((out / 'manifest.json').exists())

    def test_bad_parameters(self):
        out = self.root / 'out'
        with self.assertRaises(ValueError):
            select_video(self.source, out, sample_seconds=float('nan'))
        self.assertFalse(out.exists())

    def test_bad_source(self):
        out = self.root / 'out'
        with self.assertRaises(ValueError):
            select_video(self.root / 'absent.mp4', out)
        self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
