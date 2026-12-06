from pathlib import Path
import struct
import tempfile
import unittest

from depth_checkpoint import inspect_dmap, stage_maps


def make_map(path, camera, neighbor, payload=b"\0"*8):
    name = b"images/frame.jpg"
    path.write_bytes(struct.pack("<2sBBIIIIff",b"DR",1,0,2,1,2,1,0.1,10.0)
                     +struct.pack("<H",len(name))+name+struct.pack("<III",2,camera,neighbor)
                     +struct.pack("<21d",*([1.0]*21))+payload)


class DepthCheckpointTests(unittest.TestCase):
    def test_map_roundtrip_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"source"
            source.mkdir()
            make_map(source/"depth0001.dmap",1,2)
            make_map(source/"depth0002.dmap",2,1)
            first = stage_maps(source,root/"saved",{1,2},lambda:None)
            self.assertEqual(inspect_dmap(source/"depth0001.dmap")["camera_id"],1)
            self.assertEqual(stage_maps(root/"saved",root/"restored",{1,2},lambda:None,first),first)
            make_map(root/"saved/depth0001.dmap",1,2,payload=b"\x01"*8)
            with self.assertRaisesRegex(ValueError,"checksum"):
                stage_maps(root/"saved",root/"bad",{1,2},lambda:None,first)

    def test_invalid_or_missing_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"source"
            source.mkdir()
            path = source/"depth0001.dmap"
            make_map(path,1,2)
            with self.assertRaisesRegex(ValueError,"Incomplete"):
                stage_maps(source,root/"missing",{1,2},lambda:None)
            make_map(path,9,2)
            with self.assertRaisesRegex(ValueError,"camera ID"):
                inspect_dmap(path)
            make_map(path,1,2,payload=b"\0")
            with self.assertRaisesRegex(ValueError,"payload size"):
                inspect_dmap(path)


if __name__ == "__main__":
    unittest.main()
