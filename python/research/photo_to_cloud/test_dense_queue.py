from pathlib import Path
import tempfile
import unittest
from dense_queue import DenseQueue


class QueueTests(unittest.TestCase):
    def test_persistence_retry_and_stale_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root / "job"
            job.mkdir()
            q = DenseQueue(root / "queue.sqlite")
            a = q.add(job,root,"content-id")
            b = q.add(job,root,"other-id")
            first = q.claim(a)
            with self.assertRaises(ValueError):
                q.claim(b)
            reopened = DenseQueue(q.path)
            self.assertEqual(reopened.rows()[0]["status"],"running")
            reopened.mark_interrupted(a,first["attempts"])
            second = reopened.claim(a)
            self.assertNotEqual(first["result"],second["result"])
            self.assertEqual(second["attempts"],2)
            with self.assertRaises(ValueError):
                q.finish(a,first["attempts"],"succeeded")
            q.finish(a,second["attempts"],"succeeded")
            with self.assertRaises(ValueError):
                q.claim(a)
            q.remove(a)
            self.assertTrue(job.exists())
            self.assertEqual(q.rows()[0]["id"],b)

    def test_cancel_and_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root / "job"
            job.mkdir()
            q = DenseQueue(root / "queue.sqlite")
            key = q.add(job,root,"id")
            row = q.claim(key)
            q.finish(key,row["attempts"],"cancelled")
            self.assertEqual(q.claim(key)["attempts"],2)


if __name__ == "__main__":
    unittest.main()
