from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from feature_cache import fingerprint, publish, restore


class FeatureCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / "cache"
        self.names = ["a.jpg", "b.jpg"]
        for name in self.names:
            (self.root / name).write_bytes(name.encode())
        self.db = self.root / "source.db"
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript("""
                CREATE TABLE images (image_id INTEGER, name TEXT);
                INSERT INTO images VALUES (1,'a.jpg'), (2,'b.jpg');
                CREATE TABLE keypoints (image_id INTEGER);
                INSERT INTO keypoints VALUES (1), (2);
                CREATE TABLE descriptors (image_id INTEGER);
                INSERT INTO descriptors VALUES (1), (2);
                CREATE TABLE matches (pair_id INTEGER);
                CREATE TABLE two_view_geometries (pair_id INTEGER);
            """)

    def key(self, threads=2):
        return fingerprint(self.root, self.names, threads, "4.2.1", 2000, lambda: None)

    def test_key_changes_on_content_or_options(self):
        key = self.key()
        self.assertNotEqual(key, self.key(4))
        (self.root / "a.jpg").write_bytes(b"edited")
        self.assertNotEqual(key, self.key())

    def test_roundtrip_immutable_and_corrupt_rejected(self):
        key = self.key()
        self.assertTrue(publish(self.cache, key, self.db, self.names, lambda: None))
        self.assertFalse(publish(self.cache, key, self.db, self.names, lambda: None))
        result = self.root / "result.db"
        self.assertTrue(restore(self.cache, key, result, self.names, lambda: None))
        with closing(sqlite3.connect(result)) as db, db:
            db.execute("INSERT INTO matches VALUES (1)")
        other = self.root / "other.db"
        self.assertTrue(restore(self.cache, key, other, self.names, lambda: None))
        with closing(sqlite3.connect(other)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM matches").fetchone()[0], 0)
        with (self.cache / key / "features.db").open("ab") as stream:
            stream.write(b"bad")
        rejected = self.root / "rejected.db"
        with self.assertRaisesRegex(ValueError, "checksum"):
            restore(self.cache, key, rejected, self.names, lambda: None)
        self.assertFalse(rejected.exists())

    def test_no_post_matching_snapshot(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO matches VALUES (1)")
        with self.assertRaisesRegex(ValueError, "pre-matching"):
            publish(self.cache, self.key(), self.db, self.names, lambda: None)
        self.assertFalse((self.cache / self.key()).exists())


if __name__ == "__main__":
    unittest.main()
