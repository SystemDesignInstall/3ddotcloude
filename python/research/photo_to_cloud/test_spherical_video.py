import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
from spherical_video import VIEWS, digest, extract, projection


def video(path, width=320, height=160):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 10, (width,height))
    if not writer.isOpened():
        raise RuntimeError('MJPG encoder unavailable')
    try:
        rng = np.random.default_rng(42)
        for _ in range(10):
            writer.write(rng.integers(0,256,(height,width,3),dtype=np.uint8))
    finally:
        writer.release()


class SphericalVideoTests(unittest.TestCase):
    def test_axes_and_intrinsics(self):
        expected = [[0,0,1],[1,0,0],[0,0,-1],[-1,0,0],[0,-1,0],[0,1,0]]
        for (_,yaw,pitch), direction in zip(VIEWS,expected):
            u,v,r,k = projection(320,160,65,100,yaw,pitch)
            np.testing.assert_allclose(r[:,2],direction,atol=1e-12)
            np.testing.assert_allclose(r.T@r,np.eye(3),atol=1e-12)
            self.assertAlmostEqual(np.linalg.det(r),1.)
            self.assertEqual(k[2:], [32,32])
            self.assertTrue(np.all((v>=0)&(v<=159)))
        u,v,_,_ = projection(320,160,65,100,90,0)
        self.assertAlmostEqual(float(u[32,32]),240.5)
        self.assertAlmostEqual(float(v[32,32]),79.5)

    def test_seam(self):
        u,_,_,_ = projection(320,160,65,100,180,0)
        self.assertLess(float(u.min()),5.)
        self.assertGreater(float(u.max()),315.)
        self.assertTrue(np.all((u>=1)&(u<321)))

    def test_extraction(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); source=root/'clip.avi'; output=root/'out'
            video(source); before=digest(source)
            report=extract(source,output,sample_seconds=.5,size=64)
            self.assertEqual(report['selected_groups'],2)
            self.assertEqual(report['selected_frames'],12)
            self.assertEqual([g['frame_index'] for g in report['groups']],[0,5])
            self.assertEqual(len(report['virtual_cameras']),6)
            self.assertEqual(digest(source),before)
            self.assertEqual(json.loads((output/'manifest.json').read_text()),report)
            for group in report['groups']:
                for item in group['views']:
                    path=output/item['file']
                    self.assertEqual(digest(path),item['sha256'])
                    self.assertEqual(cv2.imread(str(path)).shape,(64,64,3))
            with self.assertRaises(ValueError): extract(source,output)

    def test_non_erp_and_raw_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); source=root/'clip.avi'; output=root/'out'
            video(source,320,240)
            with self.assertRaises(ValueError): extract(source,output)
            raw=root/'clip.insv'; raw.write_bytes(b'raw')
            with self.assertRaises(ValueError): extract(raw,output)
            self.assertFalse(output.exists())

    def test_limit_no_completion(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); source=root/'clip.avi'; output=root/'out'
            video(source)
            with self.assertRaisesRegex(ValueError,'Group limit'):
                extract(source,output,sample_seconds=.5,size=64,max_groups=1)
            self.assertFalse((output/'manifest.json').exists())


if __name__=='__main__': unittest.main()
