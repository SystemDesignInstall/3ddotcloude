import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from clean_cloud import clean, select_vertices
from merge_clouds import digest, read_ply, xyz
from test_clean_cloud import write


class StatisticalCleanupTests(unittest.TestCase):
    def test_preserve_original_attributes_and_order(self):
        points = np.array([[0,0,0], [1,1,1], [2,2,2], [100,100,100]], dtype=float)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, out = root/'source.ply', root/'result'
            write(source, points)
            before = digest(source)
            with patch('clean_cloud.open3d_statistical_indices', return_value=np.array([0,1,2])) as engine:
                report = clean(source, out, statistical_neighbors=2)
            engine.assert_called_once()
            data, _, hints = read_ply(out/'cleaned.ply', 100)
            np.testing.assert_array_equal(xyz(data), points[:3])
            np.testing.assert_array_equal(data['red'], [0,1,2])
            np.testing.assert_array_equal(data['ny'], [1,1,1])
            self.assertEqual(digest(source), before)
            self.assertIn('comment SpatialPhotoCloud units meters', hints)
            self.assertEqual(report['counts']['after_statistical'], 3)
            self.assertEqual(report['output_sha256'], digest(out/'cleaned.ply'))

    def test_retention_rejects_excessive_removal(self):
        with patch('clean_cloud.open3d_statistical_indices', return_value=np.array([0])):
            with self.assertRaisesRegex(ValueError, 'remove too many'):
                select_vertices(np.zeros((10,3)), statistical_neighbors=2, min_retained=.5)

    def test_insufficient_points(self):
        with self.assertRaisesRegex(ValueError, 'Too few'):
            select_vertices([[0,0,0],[1,1,1]], statistical_neighbors=2)

    def test_invalid_settings(self):
        points = np.zeros((5,3))
        for kw in ({'statistical_neighbors':1}, {'statistical_neighbors':257},
                   {'statistical_neighbors':2,'statistical_std_ratio':0},
                   {'statistical_neighbors':2,'statistical_std_ratio':float('nan')}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                select_vertices(points, **kw)

    def test_no_dependency_when_disabled(self):
        with patch('clean_cloud.open3d_statistical_indices') as engine:
            select_vertices([[0,0,0],[1,1,1]], deduplicate=True)
            engine.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec('open3d'), 'optional native Open3D not installed')
    def test_native_removes_isolated_outlier(self):
        cloud = np.random.default_rng(42).normal(0, .1, (1000,3))
        p = np.vstack([cloud, [100,100,100]])
        ids, counts = select_vertices(p, statistical_neighbors=20, statistical_std_ratio=2)
        self.assertNotIn(1000, ids)
        self.assertGreater(len(ids), 950)
        self.assertEqual(counts['after_statistical'], len(ids))


if __name__ == '__main__':
    unittest.main()
