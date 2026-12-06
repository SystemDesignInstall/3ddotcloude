"""External Open3D contract plus optional native source/frozen integration."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from clean_cloud import validate_indices
from merge_clouds import digest, read_ply, xyz
from open3d_bridge import external_indices
from reconstruct import ReconstructionCancelled
from test_clean_cloud import write


class BridgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.p = np.arange(60, dtype=float).reshape(20,3)

    def test_ipc_contract(self):
        def runner(args, cwd, cancel):
            self.assertEqual(args[1:4], ['-I','-u','-c'])
            np.testing.assert_array_equal(np.load(args[5], allow_pickle=False), self.p)
            np.save(args[6], np.array([3,1,2],dtype=np.int64), allow_pickle=False)
        indices = external_indices(self.p, 3, 2., Path(sys.executable), runner=runner)
        np.testing.assert_array_equal(validate_indices(indices,len(self.p)), [1,2,3])

    def test_reject_invalid_array(self):
        for result in (np.array([[1]]), np.array([1.5]), np.arange(21,dtype=np.int64)):
            with self.subTest(result=result):
                def runner(args, cwd, cancel):
                    np.save(args[6], result, allow_pickle=False)
                with self.assertRaises(ValueError):
                    external_indices(self.p,3,2.,Path(sys.executable),runner=runner)
        for indices in ([1,1], [-1], [20]):
            with self.assertRaises(ValueError):
                validate_indices(indices,20)

    def test_missing_result_rejected(self):
        with self.assertRaises(ValueError):
            external_indices(self.p,3,2.,Path(sys.executable),runner=lambda *a: None)

    def test_cancellation_before_spawn(self):
        marker = self.root/'cancel'
        marker.touch()
        with patch('open3d_bridge.launch') as launch:
            with self.assertRaises(ReconstructionCancelled):
                external_indices(self.p,3,2.,Path(sys.executable),cancel_file=marker)
            launch.assert_not_called()

    @unittest.skipUnless(sys.version_info[:2] == (3,12) and importlib.util.find_spec('open3d'),
                         'optional Open3D 0.19.0 Python 3.12 environment required')
    def test_native_external_worker(self):
        p = np.vstack([np.random.default_rng(42).normal(0,.1,(1000,3)),[100,100,100]])
        source, out = self.root/'original.ply', self.root/'cleaned'
        write(source,p)
        before = digest(source)
        exe = os.environ.get('SPATIAL_RESEARCH_EXE')
        command = ([exe,'--research-worker'] if exe else
                   [sys.executable,str(Path(__file__).with_name('research_worker.py'))])
        result = subprocess.run(command+['clean-statistical',str(source),str(out),
            '--open3d-python',sys.executable,'--statistical-neighbors','20',
            '--statistical-std-ratio','2','--min-retained','.85'],
            capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=180)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        import json
        report = json.loads((out/'report.json').read_text(encoding='utf-8'))
        data, _, _ = read_ply(out/'cleaned.ply',2000)
        self.assertEqual(report['statistical_execution'],'external_python')
        self.assertGreater(len(data),950)
        self.assertLess(float(np.max(xyz(data))),1.)
        self.assertEqual(digest(source),before)
        self.assertEqual(report['output_sha256'],digest(out/'cleaned.ply'))
        # Selected coordinates retain exact original colors and normals.
        expected = {tuple(point): i%256 for i,point in enumerate(p)}
        self.assertTrue(all(expected[tuple(point)] == int(red) for point,red in zip(xyz(data),data['red'])))
        np.testing.assert_array_equal(data['ny'], np.ones(len(data)))


if __name__ == '__main__':
    unittest.main()
