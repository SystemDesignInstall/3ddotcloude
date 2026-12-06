import unittest
import numpy as np
from scipy.spatial.transform import Rotation
from graph_optimize import refine


def transform(x=0., angle=0.):
    m=np.eye(4)
    m[:3,3]=[x,0,0]
    m[:3,:3]=Rotation.from_euler('z',angle,degrees=True).as_matrix()
    return m


class RefinementTests(unittest.TestCase):
    def setUp(self):
        self.poses={'A':transform(),'B':transform(1),'C':transform(2)}
        self.links=[('B','A',transform(1)),('C','A',transform(2)),('C','B',transform(1.03,.15))]
        self.opts=dict(translation_limit=.1,rotation_limit_deg=1.)

    def test_refine(self):
        candidate,info=refine(self.poses,self.links,'A',**self.opts)
        self.assertEqual(info['status'],'refined')
        self.assertLess(info['weighted_squared_residual_after'],info['weighted_squared_residual_before'])
        np.testing.assert_array_equal(candidate['A'],np.eye(4))
        self.assertGreater(candidate['C'][0,3],2.)
        self.assertLess(candidate['B'][0,3],1.)
        np.testing.assert_array_equal(self.poses['C'],transform(2))

    def test_tree(self):
        _,info=refine(self.poses,self.links[:2],'A',**self.opts)
        self.assertEqual(info['reason'],'no redundant cycle')

    def test_exact(self):
        _,info=refine(self.poses,self.links[:2]+[('C','B',transform(1))],'A',**self.opts)
        self.assertEqual(info['reason'],'already consistent')

    def test_scale_rejected(self):
        m=transform(1);m[:3,:3]*=2
        with self.assertRaisesRegex(ValueError,'SE3'):
            refine(self.poses,self.links[:2]+[('C','B',m)],'A',**self.opts)


if __name__=='__main__': unittest.main()
