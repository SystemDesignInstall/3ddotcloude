import unittest
import numpy as np
from scale_hint import propose_scale


class ScaleHintTests(unittest.TestCase):
    def setUp(self):
        p = np.random.default_rng(42).uniform(-2, 2, (1000, 3))
        self.a = p[:800]
        self.b = p[200:] @ np.array([[0,1,0],[-1,0,0],[0,0,1]]) + [4,-2,1]

    def test_partial_scaled(self):
        for scale in (.4, 2.5, 10):
            with self.subTest(scale=scale):
                result = propose_scale(self.a / scale, self.b)
                self.assertAlmostEqual(result['scale'], scale, places=10)
                self.assertGreaterEqual(result['dominant_scale_matches'], 8)

    def test_noise(self):
        b = self.b + np.random.default_rng(9).normal(0, .0001, self.b.shape)
        self.assertAlmostEqual(propose_scale(self.a / 2.5, b)['scale'], 2.5, places=3)

    def test_unrelated(self):
        with self.assertRaises(ValueError):
            propose_scale(self.a, np.random.default_rng(5).uniform(-2,2,(800,3)))

    def test_bounds(self):
        with self.assertRaisesRegex(ValueError, 'bounds'):
            propose_scale(self.a / 2.5, self.b, min_scale=.5, max_scale=2)

    def test_degenerate(self):
        with self.assertRaises(ValueError):
            propose_scale(np.zeros((100,3)), self.b)

    def test_bad_settings(self):
        for kwargs in ({'min_scale':0}, {'max_scale':float('inf')}, {'keypoints':12}):
            with self.assertRaises(ValueError):
                propose_scale(self.a, self.b, **kwargs)


if __name__ == '__main__':
    unittest.main()
