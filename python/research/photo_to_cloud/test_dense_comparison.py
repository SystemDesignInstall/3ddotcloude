from pathlib import Path
import tempfile
import unittest
import numpy as np
from dense_comparison import compare_points


class DenseComparisonTests(unittest.TestCase):
    def setUp(self):
        self.points = np.random.default_rng(42).uniform(0,1,(2000,3))

    def test_identity_permutation(self):
        result = compare_points(self.points,self.points[::-1])
        self.assertTrue(result["passed"])
        self.assertEqual(result["reference_to_candidate"]["p95"],0)
        self.assertEqual(result["candidate_to_reference"]["overlap"],1)

    def test_translation_rejected_without_alignment(self):
        result = compare_points(self.points,self.points+[2,0,0])
        self.assertFalse(result["passed"])
        self.assertEqual(result["reference_to_candidate"]["overlap"],0)

    def test_missing_region_rejected_bidirectionally(self):
        result = compare_points(self.points,self.points[self.points[:,0]<.5])
        self.assertFalse(result["passed"])
        self.assertEqual(result["candidate_to_reference"]["overlap"],1)
        self.assertLess(result["reference_to_candidate"]["overlap"],.95)

    def test_invalid_and_deterministic_sampling(self):
        with self.assertRaises(ValueError):
            compare_points(np.zeros((10,3)),self.points)
        with self.assertRaises(ValueError):
            compare_points(self.points,self.points,relative_tolerance=float("nan"))
        a = compare_points(self.points,self.points+.001,sample_limit=50)
        self.assertEqual(a,compare_points(self.points,self.points+.001,sample_limit=50))
