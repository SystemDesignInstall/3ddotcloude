"""Exercise actual checkpoint persistence and dispatcher using synthetic DMAPs."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from initial_depth_shards import make_plan, copy_maps, shard_record, write_report
from portable_dense import create_job, read_job
from resumable_depth import coordinate_resumable
from test_depth_checkpoint import make_map


class ResumableCoordinatorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        ws = self.root/"workspace"
        (ws/"images").mkdir(parents=True)
        (ws/"sparse").mkdir()
        for name in ("a.jpg","b.jpg","c.jpg"):
            (ws/"images"/name).write_bytes(name.encode())
        for name in ("images.bin","cameras.bin","points3D.bin"):
            (ws/"sparse"/name).write_bytes(name.encode())
        self.job,self.checkpoint = self.root/"job",self.root/"checkpoint"
        manifest = create_job(ws,self.job,"fast")
        self.engines = {"engine":"test"}
        self.plan = make_plan(manifest,[1,2,3],self.engines,[2],1)
        self.calls = []
        self.fail_refine = False
        for target,kwargs in [
            ("engine_identity",{"return_value":(None,None,self.engines)}),
            ("create_plan",{"side_effect":self.create_plan}),
            ("checked_plan",{"return_value":(self.plan,None)}),
            ("run_shard",{"side_effect":self.run_shard}),
            ("assemble",{"side_effect":self.assemble}),
            ("refine",{"side_effect":self.refine}),
            ("verify_result",{"return_value":{"job_id":manifest["job_id"]}})]:
            p = patch("resumable_depth."+target,**kwargs)
            p.start()
            self.addCleanup(p.stop)

    def create_plan(self,job,folder,*args):
        folder.mkdir()
        write_report(folder,"plan.json",self.plan)
        return self.plan

    def run_shard(self,job,plan,target,engine,index,threads,cancel):
        self.calls.append(index)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            raw = Path(tmp)
            ids = self.plan["shards"][index]["camera_ids"]
            for cid in ids:
                make_map(raw/f"depth{cid:04d}.dmap",cid,cid%3+1)
            target.mkdir()
            entries = copy_maps(raw,target/"maps",set(ids),{1,2,3},lambda:None)
            report = shard_record(self.plan,index,entries,1.0)
            write_report(target,"shard.json",report)
            return report

    def assemble(self,job,plan,paths,out,engine,cancel):
        self.assertEqual(len(paths),3)
        self.assertTrue(all((p/"shard.json").is_file() for p in paths))
        out.mkdir()
        return {"initial_map_bytes":100}

    def refine(self,job,plan,barrier,out,engine,threads,cancel):
        if self.fail_refine:
            raise ValueError("synthetic refinement failure")
        out.mkdir()
        return {"point_count":20,"global_refinement_and_fusion_seconds":1.0}

    def coordinate(self,name="result",batch=1):
        return coordinate_resumable(self.job,self.root/name,self.root,[],2,batch,self.checkpoint)

    def test_refine_failure_preserves_checkpoints_and_retry_reuses(self):
        self.fail_refine = True
        with self.assertRaisesRegex(ValueError,"refinement failure"):
            self.coordinate()
        self.assertEqual(self.calls,[0,1,2])
        self.assertFalse((self.root/"result").exists())
        self.assertFalse((self.checkpoint/".coordinator-lock").exists())
        self.fail_refine = False
        report = self.coordinate()
        self.assertEqual(report["reused_shards"],3)
        self.assertEqual(self.calls,[0,1,2])
        self.assertTrue((self.root/"result/coordinator.json").is_file())

    def test_corrupted_checkpoint_refuses_resume(self):
        self.coordinate()
        path = next(self.checkpoint.glob("shards/*/shard-000000/maps/*.dmap"))
        data = path.read_bytes()
        path.write_bytes(data[:-1]+bytes([data[-1]^1]))
        with self.assertRaisesRegex(ValueError,"checksum"):
            self.coordinate("retry")
        self.assertEqual(self.calls,[0,1,2])
        self.assertFalse((self.root/"retry").exists())

    def test_lock_and_batch_mismatch(self):
        self.checkpoint.mkdir()
        lock = self.checkpoint/".coordinator-lock"
        lock.mkdir()
        with self.assertRaisesRegex(ValueError,"locked"):
            self.coordinate()
        self.assertTrue(lock.exists())
        lock.rmdir()
        self.coordinate()
        with self.assertRaisesRegex(ValueError,"original batch size"):
            self.coordinate("retry",batch=2)
        self.assertEqual(self.calls,[0,1,2])


if __name__ == "__main__":
    unittest.main()
