import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from auto_registration import register_auto, run
from merge_clouds import merge, read_ply


class AutoTests(unittest.TestCase):
    def setUp(self):
        self.p = np.random.default_rng(42).uniform(-2, 2, (1000, 3))
        self.r = np.array([[0,-1,0],[1,0,0],[0,0,1]])
        self.t = np.array([4,-2,1])
        self.a, self.b = self.p[:800], self.p[200:] @ self.r.T + self.t

    def estimate(self, a, b, **kwargs):
        opts = dict(distance=.001, min_overlap=.7, trials=200)
        opts.update(kwargs)
        return register_auto(a, b, **opts)

    def test_partial_overlap(self):
        result = self.estimate(self.a, self.b)
        np.testing.assert_allclose(np.array(result['matrix'])[:3,:3], self.r, atol=1e-10)
        np.testing.assert_allclose(np.array(result['matrix'])[:3,3], self.t, atol=1e-10)
        self.assertEqual(result['final_qc']['source_to_target']['overlap'], .75)
        self.assertEqual(result['final_qc']['target_to_source']['overlap'], .75)

    def test_known_scale(self):
        result = self.estimate(self.a / 2.5, self.b, source_scale=2.5)
        np.testing.assert_allclose(np.array(result['matrix'])[:3,:3], 2.5*self.r, atol=1e-10)
        self.assertEqual(result['model'], 'Sim3')

    def test_noise(self):
        noise = np.random.default_rng(9).normal(0, .0001, self.b.shape)
        result = self.estimate(self.a, self.b + noise, distance=.003)
        self.assertGreaterEqual(result['final_qc']['source_to_target']['overlap'], .74)
        self.assertLess(result['final_qc']['source_to_target']['inlier_rmse'], .001)

    def test_reject_unrelated(self):
        b = np.random.default_rng(5).uniform(-2, 2, (800,3))
        with self.assertRaises(ValueError):
            self.estimate(self.a, b)

    def test_reject_bad_inputs(self):
        for a in (self.a[:12], self.a * np.nan):
            with self.assertRaises(ValueError):
                self.estimate(a, self.b)
        with self.assertRaises(ValueError):
            self.estimate(self.a, self.b, source_scale=-1)

    def test_pipeline_and_hash_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a,b,t = [root/n for n in ('a.ply','b.ply','transform.json')]
            for path, points in ((a,self.a),(b,self.b)):
                header = f'ply\nformat binary_little_endian 1.0\nelement vertex {len(points)}\nproperty double x\nproperty double y\nproperty double z\nend_header\n'
                path.write_bytes(header.encode()+points.astype('<f8').tobytes())
            opts = dict(source_frame='A',target_frame='B',distance=.001,min_overlap=.7)
            run(a,b,t,trials=200,**opts)
            report = merge(a,b,t,root/'out',**opts)
            self.assertEqual(report['merged_points'],1600)
            self.assertEqual(len(read_ply(root/'out'/'merged.ply',2000)[0]),1600)
            with self.assertRaises(FileExistsError):
                with t.open('x'):
                    pass
            with self.assertRaises(ValueError):
                run(a,b,t,trials=200,**opts)
            doc = json.loads(t.read_text()); doc['cloud_sha256']['source']='0'*64
            t.write_text(json.dumps(doc))
            with self.assertRaisesRegex(ValueError,'hash mismatch'):
                merge(a,b,t,root/'bad',**opts)
            self.assertFalse((root/'bad').exists())


if __name__ == '__main__':
    unittest.main()
