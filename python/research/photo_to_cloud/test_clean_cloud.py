import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from clean_cloud import clean, select_vertices
from merge_clouds import digest, read_ply, xyz, merge
from auto_registration import run


def write(path, points):
    dtype = [(n,'>f8') for n in ('x','y','z','nx','ny','nz')] + [('red','u1')]
    data = np.zeros(len(points),dtype=dtype)
    for i,n in enumerate(('x','y','z')): data[n]=points[:,i]
    data['ny']=1
    data['red']=np.arange(len(points))%256
    header=['ply','format binary_big_endian 1.0','comment SpatialPhotoCloud units meters',f'element vertex {len(points)}']
    header += [f'property {"double" if t==">f8" else "uchar"} {n}' for n,t in dtype]+['end_header']
    path.write_bytes(('\n'.join(header)+'\n').encode()+data.tobytes())


class CleanTests(unittest.TestCase):
    def test_exact(self):
        p = [[0,0,0],[1,1,1],[0,0,0],[2,2,2]]
        ids,c = select_vertices(p,deduplicate=True)
        np.testing.assert_array_equal(ids,[0,1,3]); self.assertEqual(c['output'],3)

    def test_voxel(self):
        p = [[.1,0,0],[.4,0,0],[.8,0,0],[-.2,0,0],[1.3,0,0]]
        ids,_ = select_vertices(p,voxel=1)
        np.testing.assert_array_equal(ids,[1,3,4])

    def test_radius(self):
        p = [[0,0,0],[.1,0,0],[0,.1,0],[10,10,10]]
        ids,_ = select_vertices(p,radius=.2,min_neighbors=2)
        np.testing.assert_array_equal(ids,[0,1,2])

    def test_bad_settings(self):
        for kwargs in ({},{'voxel':-1},{'radius':float('nan')},{'voxel':1e-300}):
            with self.assertRaises(ValueError): select_vertices([[1,2,3]],**kwargs)

    def test_retention(self):
        with self.assertRaises(ValueError): select_vertices(np.zeros((10,3)),deduplicate=True,min_retained=.5)

    def test_attributes_and_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); a=root/'a.ply'; out=root/'out'
            p=np.array([[0,0,0],[1,1,1],[0,0,0]])
            write(a,p); before=digest(a)
            report=clean(a,out,deduplicate=True)
            data,_,hints=read_ply(out/'cleaned.ply',100)
            np.testing.assert_array_equal(xyz(data),p[:2]); np.testing.assert_array_equal(data['red'],[0,1]); np.testing.assert_array_equal(data['ny'],[1,1])
            self.assertIn('comment SpatialPhotoCloud units meters',hints)
            self.assertEqual(digest(a),before); self.assertEqual(report['output_sha256'],digest(out/'cleaned.ply'))
            with self.assertRaises(ValueError): clean(a,out,deduplicate=True)

    def test_parent_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); a=root/'a.ply'; r=root/'r.json'
            write(a,np.array([[0,0,0],[0,0,0]])); r.write_text('{}')
            with self.assertRaisesRegex(ValueError,'does not match'): clean(a,root/'out',deduplicate=True,merge_report=r)
            self.assertFalse((root/'out').exists())

    def test_full_pipeline(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); a,b,t=[root/n for n in ('a.ply','b.ply','t.json')]
            p=np.random.default_rng(42).uniform(-2,2,(1000,3)); r=np.array([[0,-1,0],[1,0,0],[0,0,1]])
            write(a,p[:800]); write(b,p[200:]@r.T+[4,-2,1])
            opts=dict(source_frame='A',target_frame='B',distance=.001,min_overlap=.7)
            run(a,b,t,trials=200,**opts); merge(a,b,t,root/'merged',**opts)
            # Floating-point alignment does not promise bit-exact equality.
            result=clean(root/'merged'/'merged.ply',root/'clean',voxel=.0001,merge_report=root/'merged'/'report.json')
            self.assertEqual(result['counts']['input'],1600)
            self.assertEqual(result['counts']['output'],1000)
            self.assertEqual(result['parent_merge_report_sha256'],digest(root/'merged'/'report.json'))


if __name__=='__main__': unittest.main()
