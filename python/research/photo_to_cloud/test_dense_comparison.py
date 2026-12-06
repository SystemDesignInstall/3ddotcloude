from pathlib import Path
import tempfile
import unittest
import numpy as np
from dense_comparison import compare_points, read_dense_xyz
import struct


class DenseComparisonTests(unittest.TestCase):
    def setUp(self):
        self.points = np.random.default_rng(42).uniform(0,1,(2000,3))

    def test_identity_permutation(self):
        result = compare_points(self.points,self.points[::-1])
        self.assertTrue(result["passed"])
        self.assertEqual(result["reference_to_candidate"]["p95"],0)
        self.assertEqual(result["candidate_to_reference"]["overlap"],1)

    def test_translation_rejected_without_alignment(self):
        result = compare_points(self.points,self.points+[2,0,0])
        self.assertFalse(result["passed"])
        self.assertEqual(result["reference_to_candidate"]["overlap"],0)

    def test_missing_region_rejected_bidirectionally(self):
        result = compare_points(self.points,self.points[self.points[:,0]<.5])
        self.assertFalse(result["passed"])
        self.assertEqual(result["candidate_to_reference"]["overlap"],1)
        self.assertLess(result["reference_to_candidate"]["overlap"],.95)

    def test_invalid_and_deterministic_sampling(self):
        with self.assertRaises(ValueError):
            compare_points(np.zeros((10,3)),self.points)
        with self.assertRaises(ValueError):
            compare_points(self.points,self.points,relative_tolerance=float("nan"))
        a = compare_points(self.points,self.points+.001,sample_limit=50)
        self.assertEqual(a,compare_points(self.points,self.points+.001,sample_limit=50))


class OpenMVSPlyTests(unittest.TestCase):
    def test_native_view_lists(self):
        for endian,label in (("<","little"),(">","big")):
            with self.subTest(endian=endian), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)/"dense.ply"
                header = ("ply\nformat binary_"+label+"_endian 1.0\n"
                          "element vertex 3\nproperty float32 x\nproperty float32 y\nproperty float32 z\n"
                          "property uint8 red\nproperty list uint8 uint32 view_indices\n"
                          "property list uint8 float32 view_weights\nproperty float32 confidence\nend_header\n")
                payload = b""
                for i,n in enumerate((2,3,1)):
                    payload += struct.pack(endian+"fffB",i,i+1,i+2,255)
                    payload += struct.pack("B",n)+struct.pack(endian+"I"*n,*range(n))
                    payload += struct.pack("B",n)+struct.pack(endian+"f"*n,*([.5]*n))
                    payload += struct.pack(endian+"f",.9)
                path.write_bytes(header.encode()+payload)
                np.testing.assert_array_equal(read_dense_xyz(path),[[0,1,2],[1,2,3],[2,3,4]])
                with self.assertRaises(ValueError):
                    read_dense_xyz(path,limit=2)
                path.write_bytes(header.encode()+payload[:-1])
                with self.assertRaisesRegex(ValueError,"Truncated"):
                    read_dense_xyz(path)
                path.write_bytes(header.encode()+payload+b"x")
                with self.assertRaisesRegex(ValueError,"trailing"):
                    read_dense_xyz(path)

    def test_reject_other_list_properties(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"dense.ply"
            path.write_bytes(b"ply\nformat binary_little_endian 1.0\nelement vertex 1\n"
                             b"property float x\nproperty float y\nproperty float z\n"
                             b"property list uchar int arbitrary\nend_header\n")
            with self.assertRaisesRegex(ValueError,"Unsupported"):
                read_dense_xyz(path)
