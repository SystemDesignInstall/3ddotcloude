from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from initial_depth_shards import make_plan, BARRIER_SCHEMA
from initial_depth_refine import validate_barrier, validate_reuse, refine, native_reuse_log
from portable_dense import verify_result
from test_portable_dense import PortableDenseTests
from test_depth_checkpoint import make_map
from initial_depth_shards import copy_maps, write_report, assemble, shard_record


class RefineTests(unittest.TestCase):
    def test_exact_native_reuse_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp)/"log"
            log.write_bytes(b"Spatial cached initial depth-map: 3\nSpatial cached initial depth-map: 1\n")
            self.assertEqual(validate_reuse(log,{1,3}),[1,3])
            for text in (b"", b"Spatial cached initial depth-map: 1\n",
                         b"Spatial cached initial depth-map: 1\nSpatial cached initial depth-map: 1\nSpatial cached initial depth-map: 3\n"):
                log.write_bytes(text)
                with self.assertRaises(ValueError):
                    validate_reuse(log,{1,3})

    def test_native_log_requires_one_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"refinement.log").write_text("not native")
            with self.assertRaises(ValueError):
                native_reuse_log(root)
            path = root/"DensifyPointCloud-first.log"
            path.touch()
            self.assertEqual(native_reuse_log(root),path)
            (root/"DensifyPointCloud-other.log").touch()
            with self.assertRaises(ValueError):
                native_reuse_log(root)

    def test_mock_refine_and_reject_corruption(self):
        fixture = PortableDenseTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manifest = fixture.create()
        root = fixture.root
        engines = {"interface":{"size":6,"sha256":"mock"},"densifier":{"size":6,"sha256":"mock"}}
        ids = {1,2,3}
        plan = make_plan(manifest,sorted(ids),engines,[1,1])
        pd = root/"plan"
        pd.mkdir()
        write_report(pd,"plan.json",plan)
        folders = []
        for shard in plan["shards"]:
            raw = root/f"raw-{shard['index']}"
            raw.mkdir()
            for cid in shard["camera_ids"]:
                make_map(raw/f"depth{cid:04d}.dmap",cid,cid%3+1)
            folder = root/f"shard-{shard['index']}"
            folder.mkdir()
            entries = copy_maps(raw,folder/"maps",set(shard["camera_ids"]),ids,lambda:None)
            write_report(folder,"shard.json",shard_record(plan,shard["index"],entries,1))
            folders.append(folder)
        barrier = root/"barrier"
        def fake_logged(args,cwd,log,cancel):
            self.assertEqual(args[args.index("--geometric-iters")+1],"2")
            self.assertNotIn("--spatial-reference-ids",args)
            log.write_text("Console progress only\n")
            (cwd/"DensifyPointCloud-test.log").write_text("".join(f"Spatial cached initial depth-map: {i}\n" for i in sorted(ids)))
            fixture.fake_run(args,cwd,cancel)
        with patch("initial_depth_shards.camera_ids",return_value=ids), \
             patch("initial_depth_shards.engine_identity",return_value=(fixture.engine,fixture.engine,engines)), \
             patch("initial_depth_refine.engine_identity",return_value=(fixture.engine,fixture.engine,engines)), \
             patch("initial_depth_refine.run_program",side_effect=fixture.fake_run), \
             patch("initial_depth_refine.run_logged",side_effect=fake_logged) as runner:
            assemble(fixture.job,pd,folders,barrier,root)
            report = refine(fixture.job,pd,barrier,fixture.result,root,2)
            self.assertEqual(report["cached_initial_camera_ids"],[1,2,3])
            self.assertEqual(verify_result(fixture.job,fixture.result)["point_count"],1)
            path = next((barrier/"maps").glob("*.dmap"))
            data = path.read_bytes()
            path.write_bytes(data[:-1]+bytes([data[-1]^1]))
            with self.assertRaisesRegex(ValueError,"checksum"):
                refine(fixture.job,pd,barrier,root/"bad",root,2)
            self.assertEqual(runner.call_count,1)
            self.assertFalse((root/"bad").exists())


if __name__ == "__main__":
    unittest.main()
