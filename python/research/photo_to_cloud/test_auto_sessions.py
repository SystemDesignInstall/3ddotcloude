import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from auto_sessions import discover, bridges
from merge_clouds import digest, read_ply, xyz


def fixture(root):
    root=Path(root)
    p=np.random.default_rng(42).uniform(-2,2,(1000,3))
    sets=[p[:800],p[100:900],p[200:]]
    r=np.array([[0,-1,0],[1,0,0],[0,0,1]])
    local=[sets[0],sets[1]@r.T+[4,-2,1],sets[2]+[-3,2,1]]
    paths=[]
    for i,points in enumerate(local):
        path=root/f'{i}.ply'
        header=(f'ply\nformat binary_little_endian 1.0\nelement vertex {len(points)}\n'
                'property double x\nproperty double y\nproperty double z\nend_header\n')
        path.write_bytes(header.encode()+points.astype('<f8').tobytes())
        paths.append(path)
    return paths, sets


class AutoSessionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.paths,self.sets=fixture(self.root)

    def invoke(self,paths=None,**kwargs):
        opts=dict(distance=.001,min_overlap=.7,translation_limit=.001,
                  rotation_limit_deg=.01,trials=200)
        opts.update(kwargs)
        return discover(self.paths if paths is None else paths,self.root/'out',**opts)

    def test_triangle(self):
        hashes=[digest(p) for p in self.paths]
        result=self.invoke()
        self.assertEqual(result['accepted_pairs'],3)
        self.assertEqual(result['independent_cycles'],1)
        self.assertEqual(result['bridge_edges'],[])
        data,_,_=read_ply(self.root/'out'/'merge'/'merged.ply',3000)
        np.testing.assert_allclose(xyz(data),np.concatenate(self.sets),atol=1e-10)
        self.assertEqual([digest(p) for p in self.paths],hashes)

    def test_bridge_guard(self):
        with self.assertRaisesRegex(ValueError,'bridge'):
            self.invoke(self.paths[:2])
        self.assertFalse((self.root/'out'/'merge').exists())
        self.assertEqual(len(json.loads((self.root/'out'/'graph_risk.json').read_text())['bridge_edges']),1)

    def test_allow_bridge(self):
        result=self.invoke(self.paths[:2],allow_bridges=True)
        self.assertEqual(result['merged_points'],1600)
        self.assertEqual(len(result['bridge_edges']),1)

    def test_invalid_inputs(self):
        for paths in ([self.paths[0]], [self.paths[0]]*2):
            with self.assertRaises(ValueError):
                self.invoke(paths)
        self.assertFalse((self.root/'out').exists())

    def test_bridge_detection(self):
        nodes=['A','B','C','D']
        edges=[dict(source=a,target=b) for a,b in [('A','B'),('B','C'),('C','A'),('C','D')]]
        self.assertEqual(bridges(nodes,edges),[edges[-1]])


if __name__=='__main__': unittest.main()
