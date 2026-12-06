from pathlib import Path
import tempfile
import unittest
from shard_workspace_cache import WorkspaceCache
from portable_dense import create_job, read_job


class WorkspaceCacheTests(unittest.TestCase):
    def make_job(self,root,name,content):
        ws = root/(name+"-ws")
        (ws/"images").mkdir(parents=True)
        (ws/"sparse").mkdir()
        for filename in ("a.jpg","b.jpg","c.jpg"):
            (ws/"images"/filename).write_bytes(content)
        for filename in ("cameras.bin","images.bin","points3D.bin"):
            (ws/"sparse"/filename).write_bytes(b"model")
        job = root/name
        return job,create_job(ws,job,"fast")

    def test_replace_and_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/"cache"
            folder.mkdir()
            a,ma = self.make_job(root,"a",b"first")
            b,mb = self.make_job(root,"b",b"second")
            cache = WorkspaceCache(folder,1024**2)
            self.assertIsNone(cache.lookup(ma))
            stored = cache.remember(a,ma,lambda:None)
            self.assertEqual(read_job(stored),ma)
            self.assertEqual(cache.lookup(ma),stored)
            cache.remember(b,mb,lambda:None)
            self.assertIsNone(cache.lookup(ma))
            self.assertEqual(read_job(cache.lookup(mb)),mb)
            cache.clear()
            self.assertIsNone(cache.lookup(mb))
            small = WorkspaceCache(folder,1)
            self.assertEqual(small.remember(a,ma,lambda:None),a)
            self.assertIsNone(small.current)

    def test_changed_input_not_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/"cache"
            folder.mkdir()
            job,manifest = self.make_job(root,"job",b"first")
            (job/"workspace/images/a.jpg").write_bytes(b"corrupt")
            cache = WorkspaceCache(folder,1024**2)
            with self.assertRaisesRegex(ValueError,"checksum"):
                cache.remember(job,manifest,lambda:None)
            self.assertIsNone(cache.current)
            self.assertEqual(list(folder.iterdir()),[])
