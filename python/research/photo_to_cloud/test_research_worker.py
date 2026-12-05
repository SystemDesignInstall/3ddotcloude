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
                    '--translation-limit','.001','--rotation-limit-deg','.01')
        report = json.loads((out/'merge'/'report.json').read_text())
        self.assertEqual(report['merged_points'],2400)
        self.assertEqual(report['independent_cycles'],1)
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

    def test_android_capture_import(self):
        import gzip, hashlib, struct, zipfile
        archive = self.root/'android scan.zip'
        session = dict(format='spatial-capture', format_version=1, pose_direction='world_from_camera_cv',
                       matrix_layout='column-major', distance_unit='meter', world_frame_id='test/world',
                       camera_frame_id='test/camera', time_domain='ARCore device monotonic', metric_basis='estimated')
        payload = {'depth.u16le':struct.pack('<HHHH',1000,1000,0,1000), 'confidence.u8':bytes([255,255,255,0]),
                   'color.nv21.gz':gzip.compress(bytes([235]*4+[128]*2)), 'color.jpg':b'jpeg-fixture'}
        frame = dict(index=0, tracking_state='TRACKING', camera_timestamp_ns='1000000001', depth_timestamp_ns='1000000001',
                     depth_width=2, depth_height=2, color_width=2, color_height=2,
                     depth_intrinsics_fx_fy_cx_cy=[2,2,0,0], image_intrinsics_fx_fy_cx_cy=[2,2,0,0],
                     world_from_camera_cv=[1,0,0,0,0,-1,0,0,0,0,-1,0,10,2,3,1],
                     texture_to_image_corners=[0,0,2,0,0,2,2,2], sha256={k:hashlib.sha256(v).hexdigest() for k,v in payload.items()})
        def write_archive(path, corrupt=False):
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('session.json', json.dumps(session))
                z.writestr('frames/000000/frame.json', json.dumps(frame))
                for name, data in payload.items():
                    z.writestr('frames/000000/'+name, data+b'x' if corrupt and name=='depth.u16le' else data)
        write_archive(archive)
        before = digest(archive)
        out = self.root/'android result'
        self.invoke('android', archive, out)
        report = json.loads((out/'import_report.json').read_text(encoding='utf-8'))
        self.assertEqual((report['frames'], report['points'], report['recovered']), (1,2,True))
        self.assertFalse(report['core_imported'])
        self.assertEqual(digest(archive), before)
        self.assertTrue((out/'images/000000.jpg').is_file())
        cloud = (out/'cloud.ply').read_bytes().split(b'end_header\n')[1]
        self.assertEqual(struct.unpack('<fffBBBB', cloud[:16]), (10,2,2,255,255,255,255))
        self.invoke('android', archive, out, expected=1)
        corrupt = self.root/'corrupt.zip'
        write_archive(corrupt, True)
        rejected = self.root/'rejected'
        self.invoke('android', corrupt, rejected, expected=1)
        self.assertFalse(rejected.exists())

    def test_invalid_input(self):
        out = self.root/'missing result'
        self.invoke('video', self.root/'missing.avi', out, expected=1)
        self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
