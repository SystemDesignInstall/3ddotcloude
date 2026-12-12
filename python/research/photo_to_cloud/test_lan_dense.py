from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile, ZIP_STORED
from lan_dense import archive_files, unpack, safe_name


class DenseTransportTests(unittest.TestCase):
    def test_unsafe_paths(self):
        for name in ("../escape", "/absolute", "a/../b", "a\\b", "a/CON.txt", "a/a."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_name(name)

    def test_result_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("result.json", "dense.ply"):
                (root / name).write_bytes(name.encode())
            archive = root / "result.zip"
            archive_files(archive, [(name, root / name) for name in ("result.json", "dense.ply")], lambda: None)
            unpack(archive, root / "unpacked", "result")
            self.assertEqual((root / "unpacked/dense.ply").read_bytes(), b"dense.ply")

    def test_traversal_and_duplicate_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "bad.zip"
            with ZipFile(archive, "w", compression=ZIP_STORED) as out:
                out.writestr("job.json", "{}")
                out.writestr("workspace/images/../../escape", "bad")
            with self.assertRaises(ValueError):
                unpack(archive, root / "unpacked", "job")
            self.assertFalse((root / "escape").exists())
            with ZipFile(archive, "w", compression=ZIP_STORED) as out:
                out.writestr("job.json", "{}")
                out.writestr("workspace/images/a.jpg", "a")
                out.writestr("workspace/images/A.jpg", "b")
            with self.assertRaises(ValueError):
                unpack(archive, root / "duplicate", "job")


if __name__ == "__main__":
    unittest.main()
