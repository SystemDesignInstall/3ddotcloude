"""Exercise the research worker in source mode or through the frozen executable."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import cv2
import numpy as np

from merge_clouds import digest, read_ply


def write_cloud(path, points):
    header = (f'ply\nformat binary_little_endian 1.0\nelement vertex {len(points)}\n'
              'property double x\nproperty double y\nproperty double z\nend_header\n')
    path.write_bytes(header.encode() + points.astype('<f8').tobytes())


class ResearchWorkerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='spatial research ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        executable = os.environ.get('SPATIAL_RESEARCH_EXE')
        self.command = ([executable, '--research-worker'] if executable else
                        [sys.executable, str(Path(__file__).with_name('research_worker.py'))])

    def invoke(self, *args, expected=0):
        result = subprocess.run(self.command + [str(a) for a in args], capture_output=True,
                                text=True, encoding='utf-8', errors='replace', timeout=120)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def test_merge_and_clean(self):
        a, b = self.root/'a.ply', self.root/'b.ply'
        points = np.random.default_rng(42).uniform(-2, 2, (1000,3))
        r = np.array([[0,-1,0],[1,0,0],[0,0,1]])
        write_cloud(a, points[:800]); write_cloud(b, points[200:]@r.T+[4,-2,1])
        before = [digest(a), digest(b)]
        out = self.root/'merge result'
        self.invoke('merge', a, b, out, '--distance', '.001', '--min-overlap', '.7')
        report = json.loads((out/'merge'/'report.json').read_text())
        self.assertEqual(report['merged_points'], 1600)
        self.assertEqual(report['qc']['source_to_target']['overlap'], .75)
        clean = self.root/'clean result'
        self.invoke('clean', out/'merge'/'merged.ply', clean, '--voxel', '.0001')
        self.assertEqual(len(read_ply(clean/'cleaned.ply', 2000)[0]), 1000)
        self.assertEqual([digest(a), digest(b)], before)
        self.invoke('clean', out/'merge'/'merged.ply', clean, expected=1)

    def test_automatic_scale_and_merge(self):
        a, b = self.root/'a.ply', self.root/'b.ply'
        points = np.random.default_rng(42).uniform(-2, 2, (1000,3))
        r = np.array([[0,-1,0],[1,0,0],[0,0,1]])
        target = 2.5 * (points @ r.T) + [4,-2,1]
        write_cloud(a, points[:800]); write_cloud(b, target[200:])
        out = self.root/'automatic scale result'
        self.invoke('merge', a, b, out, '--distance', '.001', '--min-overlap', '.7',
                    '--auto-scale', '--min-scale', '1', '--max-scale', '4')
        report = json.loads((out/'transform.json').read_text())
        self.assertAlmostEqual(report['scale'], 2.5)
        self.assertIsNotNone(report['scale_estimation'])
        self.assertEqual(json.loads((out/'merge'/'report.json').read_text())['merged_points'], 1600)
        self.invoke('merge', a, b, self.root/'bad bounds', '--distance', '.001', '--min-overlap', '.7',
                    '--auto-scale', '--min-scale', '1', '--max-scale', '2', expected=1)
        self.assertFalse((self.root/'bad bounds'/'merge').exists())

    def test_manual_scale_and_merge(self):
        a, b = self.root/'a.ply', self.root/'b.ply'
        points = np.random.default_rng(42).uniform(-2, 2, (1000,3))
        r = np.array([[0,-1,0],[1,0,0],[0,0,1]])
        target = 2.5 * (points @ r.T) + [4,-2,1]
        write_cloud(a, points[:800]); write_cloud(b, target[200:])
        pairs = np.column_stack((points[200:208], target[200:208])).tolist()
        out = self.root/'manual result'
        self.invoke('merge', a, b, out, '--distance', '.001', '--min-overlap', '.7',
                    '--control-pairs', json.dumps(pairs), '--estimate-scale')
        report = json.loads((out/'transform.json').read_text())
        self.assertAlmostEqual(report['scale'], 2.5)
        self.assertEqual(report['cloud_sha256'], {'source':digest(a),'target':digest(b)})
        self.assertEqual(json.loads((out/'merge'/'report.json').read_text())['merged_points'], 1600)
        b.write_bytes(b.read_bytes()+b'x')
        self.invoke('merge', a, b, self.root/'invalid', '--distance', '.001', '--min-overlap', '.7',
                    '--transform', out/'transform.json', expected=1)
        self.assertFalse((self.root/'invalid'/'merge').exists())

    def test_session_project_export(self):
        from test_session_export import fixture
        manifest, sets = fixture(self.root)
        out = self.root/'session result'
        self.invoke('sessions', manifest, out, '--distance', '0.000001', '--min-overlap', '.24')
        report = json.loads((out/'report.json').read_text())
        self.assertEqual(report['merged_points'],1600)
        self.assertEqual(report['output_sha256'],digest(out/'merged.ply'))
        data,_,_=read_ply(out/'merged.ply',2000)
        from merge_clouds import xyz
        np.testing.assert_allclose(xyz(data),np.concatenate(list(sets.values())),atol=1e-12)

    def test_auto_session_project(self):
        from test_auto_sessions import fixture
        from merge_clouds import xyz
        paths, sets = fixture(self.root)
        out = self.root/'auto session result'
        self.invoke('auto-sessions',out,*paths,'--distance','.001','--min-overlap','.7',
                    '--translation-limit','.001','--rotation-limit-deg','.01','--optimize')
        report = json.loads((out/'merge'/'report.json').read_text())
        self.assertEqual(report['merged_points'],2400)
        self.assertEqual(report['independent_cycles'],1)
        self.assertIn(report['optimization']['status'],('unchanged','refined'))
        data,_,_=read_ply(out/'merge'/'merged.ply',3000)
        np.testing.assert_allclose(xyz(data),np.concatenate(sets),atol=1e-10)

    def test_video(self):
        source = self.root/'clip.avi'
        writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*'MJPG'), 10, (160,120))
        self.assertTrue(writer.isOpened())
        rng = np.random.default_rng(42)
        a = rng.integers(0,256,(120,160,3),dtype=np.uint8)
        b = rng.integers(0,256,(120,160,3),dtype=np.uint8)
        for frame in [a]*10+[b]*10+[np.zeros_like(a)]*10+[b]*10:
            writer.write(frame)
        writer.release()
        before = digest(source)
        out = self.root/'frames'
        self.invoke('video', source, out)
        manifest = json.loads((out/'manifest.json').read_text())
        self.assertGreaterEqual(manifest['selected_frames'], 2)
        self.assertEqual(digest(source), before)
        for frame in manifest['frames']:
            self.assertEqual(digest(out/frame['file']), frame['sha256'])

    def test_erp_video(self):
        from test_spherical_video import video
        source = self.root/'sphere.avi'
        video(source)
        before = digest(source)
        out = self.root/'sphere views'
        self.invoke('erp-video',source,out,'--sample-seconds','.5','--size','64')
        report = json.loads((out/'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(report['status'],'prepared_not_reconstructed')
        self.assertEqual(report['selected_frames'],12)
        self.assertEqual(report['source_sha256'],before)
        self.assertEqual(digest(source),before)
        for group in report['groups']:
            for view in group['views']:
                self.assertEqual(digest(out/view['file']),view['sha256'])
        self.invoke('erp-video',source,out,expected=1)

    def test_erp_rig_export(self):
        from test_spherical_video import video
        import pycolmap
        source = self.root/'rig sphere.avi'
        video(source)
        prepared = self.root/'prepared'
        self.invoke('erp-video',source,prepared,'--sample-seconds','.25','--size','64')
        out = self.root/'rig result'
        self.invoke('erp-rig',prepared/'manifest.json',out,'--window','1')
        report = json.loads((out/'rig_report.json').read_text(encoding='utf-8'))
        self.assertEqual(report['groups'],5)
        self.assertEqual(report['images'],30)
        self.assertEqual(report['candidate_pairs'],144)
        config = pycolmap.read_rig_config(out/'rig_config.json')
        self.assertEqual(len(config),1)
        self.assertEqual(len(config[0].cameras),6)
        self.assertEqual(sum(c.ref_sensor for c in config[0].cameras),1)
        for c in config[0].cameras:
            self.assertIsNotNone(c.camera)
            np.testing.assert_allclose(c.camera.params[2:],[32,32])
            if not c.ref_sensor:
                np.testing.assert_allclose(c.cam_from_rig.translation,[0,0,0])
        self.assertEqual(digest(out/'rig_config.json'),report['rig_config_sha256'])
        self.invoke('erp-rig',prepared/'manifest.json',out,expected=1)

    def test_invalid_input(self):
        out = self.root/'missing result'
        self.invoke('video', self.root/'missing.avi', out, expected=1)
        self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
