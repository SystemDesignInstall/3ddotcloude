import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from erp_rig import export_rig
from spherical_video import extract, digest
from test_spherical_video import video


class ErpRigTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        source=self.root/'clip.avi'
        video(source)
        extract(source,self.root/'extraction',sample_seconds=.25,size=64)
        self.manifest=self.root/'extraction'/'manifest.json'
        self.out=self.root/'rig'

    def test_export(self):
        original=self.manifest.read_bytes()
        doc=json.loads(original)
        report=export_rig(self.manifest,self.out,window=1)
        self.assertEqual(report['groups'],5)
        self.assertEqual(report['images'],30)
        self.assertEqual(report['candidate_pairs'],144)
        cfg=json.loads((self.out/'rig_config.json').read_text())[0]['cameras']
        self.assertEqual(sum(bool(x.get('ref_sensor')) for x in cfg),1)
        for c,src in zip(cfg,doc['virtual_cameras']):
            self.assertEqual(c['camera_params'][2:],[32,32])
            if not c.get('ref_sensor'):
                q=np.array(c['cam_from_rig_rotation'])
                np.testing.assert_allclose(Rotation.from_quat(q[[1,2,3,0]]).as_matrix(),np.array(src['erp_from_camera']).T,atol=1e-12)
                self.assertEqual(c['cam_from_rig_translation'],[0,0,0])
        for group in report['images_by_group']:
            for item in group:
                self.assertEqual(digest(self.out/item['file']),item['sha256'])
        pairs=(self.out/'pairs.txt').read_text().splitlines()
        self.assertEqual(len(set(pairs)),144)
        for line in pairs:
            a,b=map(Path,line.split())
            self.assertNotEqual(a.name,b.name)
        self.assertEqual(self.manifest.read_bytes(),original)
        with self.assertRaises(ValueError): export_rig(self.manifest,self.out)

    def mutate(self,change):
        doc=json.loads(self.manifest.read_text())
        change(doc)
        self.manifest.write_text(json.dumps(doc))

    def test_invalid_calibration(self):
        self.mutate(lambda d:d['virtual_cameras'][1].update(translation=[1,0,0]))
        with self.assertRaisesRegex(ValueError,'calibration'): export_rig(self.manifest,self.out)
        self.assertFalse(self.out.exists())

    def test_missing_view(self):
        self.mutate(lambda d:d['groups'][0]['views'].pop())
        with self.assertRaisesRegex(ValueError,'views'): export_rig(self.manifest,self.out)
        self.assertFalse(self.out.exists())

    def test_path_rejected(self):
        self.mutate(lambda d:d['groups'][0]['views'][0].update(file='../outside.jpg'))
        with self.assertRaisesRegex(ValueError,'path'): export_rig(self.manifest,self.out)
        self.assertFalse(self.out.exists())

    def test_modified_bytes(self):
        doc=json.loads(self.manifest.read_text())
        p=self.manifest.parent/doc['groups'][0]['views'][0]['file']
        p.write_bytes(p.read_bytes()+b'x')
        with self.assertRaisesRegex(ValueError,'hash'): export_rig(self.manifest,self.out)
        self.assertFalse((self.out/'rig_report.json').exists())

    def test_output_inside_input(self):
        with self.assertRaises(ValueError): export_rig(self.manifest,self.manifest.parent/'rig')


if __name__=='__main__': unittest.main()
