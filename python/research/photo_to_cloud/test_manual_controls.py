import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from manual_controls import manual_report, parse_pairs, validate_pairs


class ManualControlsTests(unittest.TestCase):
    def setUp(self):
        self.a = np.array([[0,0,0],[1,0,0],[0,1,0],[0,0,1],[1,2,3]], dtype=float)
        self.b = self.a * 2.5 + [4,-2,1]
        self.pairs = np.column_stack((self.a, self.b)).tolist()

    def test_parser(self):
        text = '\n'.join(' '.join(map(str,row)) for row in self.pairs)
        self.assertEqual(parse_pairs('\n'+text+'\n'), self.pairs)

    def test_reject_invalid(self):
        for text in ('0 1 2', '1,2 0 0 0 0 0', 'nan 0 0 0 0 0', ''):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_pairs(text)
        with self.assertRaises(ValueError): validate_pairs(self.pairs + [self.pairs[0]])
        with self.assertRaises(ValueError): validate_pairs([[True,0,0,0,0,0]]*4)

    def test_real_math_and_binding(self):
        from merge_clouds import digest
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); a=root/'a.ply'; b=root/'b.ply'; out=root/'out'
            for path, points in ((a,self.a),(b,self.b)):
                self.write_cloud(path,points)
            report = manual_report(a,b,self.pairs,out,threshold=.001,estimate_scale=True)
            self.assertAlmostEqual(report['scale'],2.5)
            self.assertEqual(report['cloud_sha256'],{'source':digest(a),'target':digest(b)})
            self.assertEqual(report['controls_sha256'],digest(out/'controls.json'))
            self.assertEqual(json.loads((out/'transform.json').read_text()),report)
            with self.assertRaises(ValueError):
                manual_report(a,b,self.pairs,out,threshold=.001,estimate_scale=True)

    def test_controls_off_cloud(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); a=root/'a.ply'; b=root/'b.ply'; out=root/'out'
            self.write_cloud(a,self.a); self.write_cloud(b,self.b)
            pairs=np.column_stack((self.a+50,self.b+125)).tolist()
            with self.assertRaisesRegex(ValueError,'not near'):
                manual_report(a,b,pairs,out,threshold=.001,estimate_scale=True)
            self.assertFalse(out.exists())

    @staticmethod
    def write_cloud(path, points):
        header=f'ply\nformat binary_little_endian 1.0\nelement vertex {len(points)}\nproperty double x\nproperty double y\nproperty double z\nend_header\n'
        path.write_bytes(header.encode()+points.astype('<f8').tobytes())


if __name__ == '__main__':
    unittest.main()
