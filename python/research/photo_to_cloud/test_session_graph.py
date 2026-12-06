import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from session_graph import digest, plan, solve


def matrix(scale=1, shift=(0, 0, 0), rotate=False):
    m = np.eye(4)
    m[:3, :3] = scale * (np.array([[0,-1,0],[1,0,0],[0,0,1]]) if rotate else np.eye(3))
    m[:3, 3] = shift
    return m


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.poses = {'A': np.eye(4), 'B': matrix(2.5, (3,1,0), True), 'C': matrix(.4, (-3,2,1))}
        self.edges = [dict(source=a,target=b,matrix=(np.linalg.inv(self.poses[b])@self.poses[a]).tolist())
                      for a,b in [('B','A'),('B','C'),('C','A')]]
        self.opts = dict(translation_limit=.001, rotation_limit_deg=.01, log_scale_limit=.001)

    def solve(self, edges):
        return solve(list(self.poses),edges,'A',**self.opts)

    def test_triangle(self):
        result = self.solve(self.edges)
        self.assertEqual(result['independent_cycles'],1)
        for n,m in self.poses.items():
            np.testing.assert_allclose(result['node_to_anchor'][n],m,atol=1e-12)

    def test_chain_inverse(self):
        result = self.solve(self.edges[:2])
        self.assertEqual(result['independent_cycles'],0)
        np.testing.assert_allclose(result['node_to_anchor']['C'],self.poses['C'],atol=1e-12)

    def test_disconnected(self):
        with self.assertRaisesRegex(ValueError,'Disconnected'):
            self.solve(self.edges[:1])

    def test_conflicting_cycle(self):
        for mode in ('translation','rotation','scale'):
            edges=json.loads(json.dumps(self.edges))
            m=np.array(edges[1]['matrix'])
            if mode=='translation': m[0,3]+=1
            elif mode=='rotation': m=matrix(rotate=True)@m
            else: m[:3,:3]*=1.1
            edges[1]['matrix']=m.tolist()
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError,'Inconsistent'):
                self.solve(edges)

    def test_duplicate_and_reflection(self):
        with self.assertRaisesRegex(ValueError,'duplicate'):
            self.solve(self.edges+[self.edges[0]])
        edges=json.loads(json.dumps(self.edges)); edges[0]['matrix'][0][1]*=-1
        with self.assertRaisesRegex(ValueError,'similarity'):
            self.solve(edges)

    def test_opt_in_refinement(self):
        from test_graph_optimize import transform
        edges=[dict(source=a,target=b,matrix=m.tolist()) for a,b,m in
               [('B','A',transform(1)),('C','A',transform(2)),('C','B',transform(1.03,.15))]]
        opts=dict(translation_limit=.1,rotation_limit_deg=1.,log_scale_limit=1e-6)
        result=solve(['A','B','C'],edges,'A',optimize=True,**opts)
        self.assertEqual(result['optimization']['status'],'refined')
        self.assertLess(result['optimization']['weighted_squared_residual_after'],
                        result['optimization']['weighted_squared_residual_before'])
        np.testing.assert_array_equal(result['node_to_anchor']['A'],np.eye(4))
        self.assertTrue(all(c['passed'] for c in result['constraints']))
        edges[2]['matrix'][0][3]+=10
        with self.assertRaisesRegex(ValueError,'Inconsistent'):
            solve(['A','B','C'],edges,'A',optimize=True,**opts)

    def test_manifest_hash_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            clouds={n:f'{n}.ply' for n in self.poses}
            # Graph planner binds bytes only; PLY geometry is not read here.
            for n,p in clouds.items(): (root/p).write_bytes(n.encode())
            links=[]
            for i,e in enumerate(self.edges):
                a,b=e['source'],e['target']; name=f'edge{i}.json'
                report=dict(schema='spatial.research.auto-registration.v1',status='proposed',direction='source_to_target',
                            model='Sim3',scale=float(np.linalg.norm(np.array(e['matrix'])[:3,0])),matrix=e['matrix'],
                            cloud_sha256={'source':digest(root/clouds[a]),'target':digest(root/clouds[b])})
                (root/name).write_text(json.dumps(report)); links.append(dict(source=a,target=b,report=name))
            manifest=root/'manifest.json'; out=root/'graph.json'
            manifest.write_text(json.dumps(dict(schema='spatial.research.session-graph-input.v1',clouds=clouds,anchor='A',constraints=links,tolerances=self.opts)))
            result=plan(manifest,out); self.assertEqual(result['independent_cycles'],1)
            with self.assertRaises(FileExistsError): plan(manifest,out)
            (root/clouds['B']).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'hash'):
                plan(manifest,root/'invalid.json')
            self.assertFalse((root/'invalid.json').exists())


if __name__=='__main__': unittest.main()
