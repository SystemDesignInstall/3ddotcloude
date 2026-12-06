from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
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

    def test_fifo_same_timestamp_and_clock_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root / "job"
            job.mkdir()
            q = DenseQueue(root / "queue.sqlite")
            with patch("dense_queue.time.time", side_effect=[100.0,100.0,99.0]):
                with patch("dense_queue.uuid.uuid4") as generate:
                    generate.side_effect = [type("ID", (), {"hex": v})() for v in ("zzz","aaa","bbb")]
                    keys = [q.add(job,root,x) for x in ("first","second","third")]
            self.assertEqual([r["id"] for r in q.rows()],keys)
            reopened = DenseQueue(q.path)
            self.assertEqual([r["id"] for r in reopened.rows()],keys)
            reopened.remove(keys[1])
            self.assertEqual([r["id"] for r in reopened.rows()],[keys[0],keys[2]])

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


class ParallelQueueTests(unittest.TestCase):
    def test_distinct_nodes_and_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root / "job"
            job.mkdir()
            q = DenseQueue(root / "queue.sqlite")
            a,b,c = [q.add(job,root,x) for x in ("one","two","one")]
            first = q.claim(a,"pc1:8462")
            with self.assertRaises(ValueError):
                q.claim(b,"pc1:8462")
            second = q.claim(b,"pc2:8462")
            with self.assertRaises(ValueError):
                q.claim(c,"pc3:8462")
            q.finish(a,first["attempts"],"succeeded")
            q.claim(c,"pc1:8462")
            q.finish(b,second["attempts"],"failed")

    def test_migrates_old_database_without_replaying(self):
        import sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root / "job"
            job.mkdir()
            q = DenseQueue(root / "queue.sqlite")
            a,b = [q.add(job,root,x) for x in ("one","two")]
            q.claim(a)
            with closing(sqlite3.connect(q.path)) as db, db:
                db.execute("DROP INDEX one_running_per_node")
                db.execute("DROP INDEX one_running_per_job")
                db.execute("ALTER TABLE jobs DROP COLUMN node")
                db.execute("CREATE UNIQUE INDEX one_running ON jobs(status) WHERE status='running'")
            reopened = DenseQueue(q.path)
            self.assertIsNone(reopened.rows()[0]["node"])
            with self.assertRaises(ValueError):
                reopened.claim(b,"pc2")
            reopened.mark_interrupted(a,1)
            reopened.claim(b,"pc2")


if __name__ == "__main__":
    unittest.main()
