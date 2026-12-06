import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from merge_clouds import digest, read_ply, xyz
from session_export import export_sessions


def fixture(root):
    root = Path(root)
    rng = np.random.default_rng(42)
    world = rng.uniform(-3,3,(1200,3))
    # A and C share no points; B connects both.
    sets = {'A':world[:400], 'B':world[200:1000], 'C':world[800:]}
    r = np.array([[0,-1,0],[1,0,0],[0,0,1]])
    poses = {'A':np.eye(4),'B':np.eye(4),'C':np.eye(4)}
    poses['B'][:3,:3] = 2.5*r; poses['B'][:3,3] = [4,-2,1]
    poses['C'][:3,:3] = .4*np.eye(3); poses['C'][:3,3] = [-3,2,1]
    clouds = {}
    for i,(n,pts) in enumerate(sets.items()):
        m=poses[n]
        local=(pts-m[:3,3]) @ np.linalg.inv(m[:3,:3]).T
        dtype=[(k,'<f8') for k in ('x','y','z','nx','ny','nz')]+[('red','u1')]
        data=np.zeros(len(pts),dtype=dtype)
        for j,k in enumerate(('x','y','z')): data[k]=local[:,j]
        normal=np.array([0,1,0]) @ (m[:3,:3]/np.linalg.norm(m[:3,0]))
        for j,k in enumerate(('nx','ny','nz')): data[k]=normal[j]
        data['red']=i+10
        path=root/f'{n}.ply'; clouds[n]=path.name
        header=['ply','format binary_little_endian 1.0',f'element vertex {len(data)}']
        header += [f'property {"double" if t=="<f8" else "uchar"} {k}' for k,t in dtype]+['end_header']
        path.write_bytes(('\n'.join(header)+'\n').encode()+data.tobytes())
    constraints=[]
    for a,b in [('B','A'),('C','B')]:
        m=np.linalg.inv(poses[b])@poses[a]
        report=dict(schema='spatial.research.auto-registration.v1',status='proposed',
                    direction='source_to_target',model='Sim3',scale=float(np.linalg.norm(m[:3,0])),
                    matrix=m.tolist(),cloud_sha256={'source':digest(root/clouds[a]),'target':digest(root/clouds[b])})
        name=f'{a}-{b}.json'; (root/name).write_text(json.dumps(report))
        constraints.append(dict(source=a,target=b,report=name))
    manifest=root/'sessions.json'
    manifest.write_text(json.dumps(dict(schema='spatial.research.session-graph-input.v1',
        clouds=clouds,anchor='A',constraints=constraints,
        tolerances=dict(translation_limit=.001,rotation_limit_deg=.01,log_scale_limit=.001))))
    return manifest,sets


class SessionExportTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.manifest,self.sets=fixture(self.root)
        self.out=self.root/'out'

    def run_export(self,**kwargs):
        options=dict(distance=1e-8,min_overlap=.24)
        options.update(kwargs)
        return export_sessions(self.manifest,self.out,**options)

    def test_chain_export(self):
        before={p.name:digest(p) for p in self.root.glob('*.ply')}
        report=self.run_export()
        data,_,_=read_ply(self.out/'merged.ply',2000)
        np.testing.assert_allclose(xyz(data),np.concatenate(list(self.sets.values())),atol=1e-12)
        np.testing.assert_allclose(data['nx'],0,atol=1e-12)
        np.testing.assert_allclose(data['ny'],1,atol=1e-12)
        np.testing.assert_array_equal(data['red'],np.repeat([10,11,12],[400,800,400]))
        self.assertEqual(report['merged_points'],1600)
        self.assertEqual(report['independent_cycles'],0)
        self.assertEqual(report['output_sha256'],digest(self.out/'merged.ply'))
        self.assertEqual(report['graph_sha256'],digest(self.out/'graph.json'))
        self.assertEqual(report['session_ranges'][2],dict(session='C',start=1200,count=400))
        self.assertEqual(before,{p.name:digest(p) for p in self.root.glob('*.ply')})
        self.assertEqual(len(report['edge_geometry_checks']),2)
        with self.assertRaises(ValueError): self.run_export()

    def test_wrong_transform_rejected(self):
        path=self.root/'C-B.json'
        report=json.loads(path.read_text()); report['matrix'][0][3]+=100
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError,'Geometry overlap'): self.run_export()
        self.assertFalse(self.out.exists())

    def test_hash_rejected(self):
        p=self.root/'B.ply'; p.write_bytes(p.read_bytes()+b'x')
        with self.assertRaisesRegex(ValueError,'hash'): self.run_export()
        self.assertFalse(self.out.exists())

    def test_point_limits(self):
        for opts in ({'point_limit':500},{'total_limit':1500}):
            with self.subTest(opts=opts),self.assertRaises(ValueError): self.run_export(**opts)
            self.assertFalse(self.out.exists())

    def test_disconnected_rejected(self):
        doc=json.loads(self.manifest.read_text())
        doc['constraints']=doc['constraints'][:1]
        self.manifest.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError,'Disconnected'): self.run_export()
        self.assertFalse(self.out.exists())


if __name__=='__main__': unittest.main()
