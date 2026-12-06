from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openmvs_shard_patch import apply_edits, build_patch, git_blob, SPECS


class OpenMVSShardPatchTests(unittest.TestCase):
    def test_exact_anchors(self):
        self.assertEqual(apply_edits("one two", [("two","three")]),"one three")
        for text in ("one","two two"):
            with self.assertRaises(ValueError):
                apply_edits(text,[("two","three")])

    def test_patch_generation_and_source_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = b"before\nold\nafter\n"
            path = root/"test.cpp"
            path.write_bytes(data)
            fixture = [{"path":"test.cpp","blob":git_blob(data),"edits":[["old","new"]]}]
            with patch("openmvs_shard_patch.SPECS",fixture):
                result = build_patch(root)
                self.assertIn("--- a/test.cpp",result)
                self.assertIn("+++ b/test.cpp",result)
                self.assertIn("-old\n+new\n",result)
                path.write_bytes(data.replace(b"\n",b"\r\n"))
                self.assertEqual(build_patch(root),result)
                path.write_bytes(b"modified")
                with self.assertRaisesRegex(ValueError,"Unrecognized"):
                    build_patch(root)

    def test_pinned_patch_has_explicit_initial_stage_guard(self):
        changes = "\n".join(new for spec in SPECS for old,new in spec["edits"])
        self.assertIn("nEstimationGeometricIters != 0",changes)
        self.assertIn("nOptimize != 0",changes)
        self.assertIn("data.images.CopyOf(selected)",changes)
        self.assertIn("requested.erase(images[idx].ID)",changes)
        self.assertIn("spatial-reference-ids",changes)
