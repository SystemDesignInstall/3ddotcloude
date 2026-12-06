import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from merge_clouds import digest, merge, read_ply, xyz


class MergeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a, self.b, self.t = [self.root / n for n in ('a.ply','b.ply','transform.json')]
        self.r = np.array([[0,-1,0],[1,0,0],[0,0,1]])
        self.p = np.random.default_rng(42).normal(size=(120,3))
        self.q = 2.5 * self.p @ self.r.T + [4,-2,1]
        self.write(self.a,self.p,normal=[1,0,0],color=25)
        self.write(self.b,self.q,normal=[0,1,0],color=120)
        m = np.eye(4); m[:3,:3]=2.5*self.r; m[:3,3]=[4,-2,1]
        self.report=dict(schema='spatial.research.control-registration.v1',status='proposed',direction='source_to_target',source_frame='A',target_frame='B',model='Sim3',scale=2.5,matrix=m.tolist())
        self.t.write_text(json.dumps(self.report))

    def write(self,path,points,normal=(1,0,0),color=25,endian='<',rgb=True):
        props=[(n,endian+'f8') for n in ('x','y','z','nx','ny','nz')]
        if rgb: props += [(n,'u1') for n in ('red','green','blue')]
        data=np.zeros(len(points),dtype=props)
        for i,n in enumerate(('x','y','z')): data[n]=points[:,i]
        for i,n in enumerate(('nx','ny','nz')): data[n]=normal[i]
        if rgb:
            for n in ('red','green','blue'): data[n]=color
        fmt='binary_little_endian' if endian=='<' else 'binary_big_endian'
        header=['ply',f'format {fmt} 1.0','comment SpatialPhotoCloud units meters',f'element vertex {len(points)}']
        header += [f'property {"double" if t.endswith("f8") else "uchar"} {n}' for n,t in props]+['end_header']
        path.write_bytes(('\n'.join(header)+'\n').encode()+data.tobytes())

    def run_merge(self,**kwargs):
        opts=dict(source_frame='A',target_frame='B',distance=1e-8,min_overlap=.95)
        opts.update(kwargs)
        return merge(self.a,self.b,self.t,self.root/'out',**opts)

    def test_merge_and_attributes(self):
        before=[digest(p) for p in (self.a,self.b,self.t)]
        report=self.run_merge()
        out=self.root/'out'/'merged.ply'
        data,_,hints=read_ply(out,1000)
        self.assertEqual(len(data),240)
        np.testing.assert_allclose(xyz(data)[:120],self.q,atol=1e-12)
        np.testing.assert_allclose(xyz(data)[120:],self.q,atol=1e-12)
        np.testing.assert_allclose(data['ny'],1)
        self.assertTrue(np.all(data['red'][:120]==120))
        self.assertTrue(np.all(data['red'][120:]==25))
        self.assertIn('comment SpatialPhotoCloud units meters',hints)
        self.assertEqual(report['output_sha256'],digest(out))
        self.assertEqual(before,[digest(p) for p in (self.a,self.b,self.t)])
        self.assertEqual(report['qc']['source_to_target']['overlap'],1)
        self.assertEqual(report['qc']['target_to_source']['overlap'],1)

    def test_big_endian(self):
        self.write(self.a,self.p,endian='>')
        self.assertEqual(self.run_merge()['merged_points'],240)

    def test_wrong_transform(self):
        self.report['matrix'][0][3]+=100
        self.t.write_text(json.dumps(self.report))
        with self.assertRaisesRegex(ValueError,'overlap'): self.run_merge()
        self.assertFalse((self.root/'out').exists())

    def test_reflection(self):
        self.report['matrix'][0][1]*=-1
        self.t.write_text(json.dumps(self.report))
        with self.assertRaisesRegex(ValueError,'proper'): self.run_merge()

    def test_wrong_frame(self):
        with self.assertRaisesRegex(ValueError,'frame'): self.run_merge(source_frame='C')

    def test_no_overwrite(self):
        self.run_merge()
        with self.assertRaises(ValueError): self.run_merge()

    def test_schema_mismatch(self):
        self.write(self.a,self.p,rgb=False)
        with self.assertRaisesRegex(ValueError,'schemas'): self.run_merge()

    def test_truncated(self):
        self.a.write_bytes(self.a.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError,'payload'): self.run_merge()

    def test_point_limit(self):
        with self.assertRaisesRegex(ValueError,'limit'): self.run_merge(point_limit=100)


if __name__=='__main__': unittest.main()
