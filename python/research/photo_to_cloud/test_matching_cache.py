from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from matching_cache import feature_identity, matching_key, publish_matches, restore_matches


class MatchingCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / "cache"
        self.names = ["a.jpg", "b.jpg"]
        self.db = self.make("source.db")

    def make(self, name):
        path = self.root / name
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE images (image_id INTEGER PRIMARY KEY, name TEXT);
                INSERT INTO images VALUES (1,'a.jpg'), (2,'b.jpg');
                CREATE TABLE keypoints (image_id INTEGER PRIMARY KEY, data BLOB);
                INSERT INTO keypoints VALUES (1,X'01'), (2,X'02');
                CREATE TABLE descriptors (image_id INTEGER PRIMARY KEY, data BLOB);
                INSERT INTO descriptors VALUES (1,X'03'), (2,X'04');
                CREATE TABLE matches (pair_id INTEGER PRIMARY KEY, rows INTEGER);
                CREATE TABLE two_view_geometries (pair_id INTEGER PRIMARY KEY, rows INTEGER);
            """)
        return path

    def identity(self, path):
        return feature_identity(path, lambda: None)

    def test_roundtrip_preserves_features(self):
        identity = self.identity(self.db)
        key = matching_key(identity, "4.2.1", 2)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO matches VALUES (1, 8)")
            db.execute("INSERT INTO two_view_geometries VALUES (1, 6)")
        self.assertEqual(self.identity(self.db), identity)
        self.assertTrue(publish_matches(self.cache, key, self.db, self.names, identity, lambda: None))
        dest = self.make("dest.db")
        self.assertTrue(restore_matches(self.cache, key, dest, self.names, identity, lambda: None))
        self.assertEqual(self.identity(dest), identity)
        with closing(sqlite3.connect(dest)) as db:
            self.assertEqual(db.execute("SELECT * FROM two_view_geometries").fetchall(), [(1, 6)])
        self.assertNotEqual(key, matching_key(identity, "4.2.1", 4))

    def test_changed_feature_rejects_snapshot(self):
        identity = self.identity(self.db)
        key = matching_key(identity, "4.2.1", 2)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO matches VALUES (1, 8)")
            db.execute("INSERT INTO two_view_geometries VALUES (1, 6)")
        self.assertTrue(publish_matches(self.cache, key, self.db, self.names, identity, lambda: None))
        dest = self.make("changed.db")
        with closing(sqlite3.connect(dest)) as db, db:
            db.execute("UPDATE keypoints SET data=X'FF' WHERE image_id=1")
        changed = self.identity(dest)
        self.assertNotEqual(identity, changed)
        with self.assertRaisesRegex(ValueError, "identity"):
            restore_matches(self.cache, key, dest, self.names, changed, lambda: None)
        with closing(sqlite3.connect(dest)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM matches").fetchone()[0], 0)

    def test_second_table_failure_rolls_back_first(self):
        identity = self.identity(self.db)
        key = matching_key(identity, "4.2.1", 2)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO matches VALUES (1, 8)")
            db.execute("INSERT INTO two_view_geometries VALUES (1, 6)")
        publish_matches(self.cache, key, self.db, self.names, identity, lambda: None)
        dest = self.make("occupied.db")
        with closing(sqlite3.connect(dest)) as db, db:
            db.execute("INSERT INTO two_view_geometries VALUES (2, 1)")
        with self.assertRaisesRegex(ValueError, "already contains"):
            restore_matches(self.cache, key, dest, self.names, identity, lambda: None)
        with closing(sqlite3.connect(dest)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM matches").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT * FROM two_view_geometries").fetchall(), [(2, 1)])


if __name__ == "__main__":
    unittest.main()
