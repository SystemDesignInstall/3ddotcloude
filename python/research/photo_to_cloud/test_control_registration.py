import unittest
import numpy as np
from control_registration import register


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.a = np.random.default_rng(42).uniform(-4, 4, (20, 3))
        self.r = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
        self.t = np.array([4, -2, 1])

    def test_sim3_outliers(self):
        b = 2.5 * (self.a @ self.r.T) + self.t
        b[-4:] += [30, 50, 20]
        result = register(self.a, b, threshold=0.001, estimate_scale=True, trials=300)
        self.assertAlmostEqual(result['scale'], 2.5)
        np.testing.assert_allclose(result['rotation'], self.r, atol=1e-10)
        np.testing.assert_allclose(result['translation'], self.t, atol=1e-10)
        self.assertEqual(len(result['inlier_indices']), 16)
        self.assertLess(result['inlier_rmse_target_units'], 1e-10)

    def test_rigid(self):
        b = self.a @ self.r.T + self.t
        result = register(self.a, b, threshold=0.001, trials=100)
        self.assertEqual(result['scale'], 1)
        np.testing.assert_allclose(result['matrix'], np.block([[self.r, self.t[:, None]], [np.zeros((1, 3)), np.ones((1, 1))]]), atol=1e-10)

    def test_planar_rejected(self):
        a = self.a.copy(); a[:, 2] = 0
        with self.assertRaises(ValueError):
            register(a, a, threshold=0.001, trials=50)

    def test_reflection_rejected(self):
        with self.assertRaises(ValueError):
            register(self.a, self.a * [-1, 1, 1], threshold=0.00001, trials=100)

    def test_wrong_scale_rigid_rejected(self):
        with self.assertRaises(ValueError):
            register(self.a, self.a * 2.5, threshold=0.001, trials=100)

    def test_invalid_controls(self):
        for a in (self.a[:3], self.a * np.nan, np.repeat(self.a[:1], 20, axis=0)):
            with self.subTest(a=a.shape), self.assertRaises(ValueError):
                register(a, a, threshold=0.001)


if __name__ == '__main__':
    unittest.main()
