from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from initial_depth_shards import make_plan, copy_maps, shard_record, verify_shard, write_report
from reconstruct import ReconstructionCancelled
from shard_slot_runner import run_slot
from test_depth_checkpoint import make_map


class SlotRunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.job,self.plan_dir,self.output = [self.root/n for n in ("job","plan","results")]
        self.job.mkdir()
        self.plan_dir.mkdir()
        self.engines = {"engine":"test"}
        self.plan = make_plan({"job_id":"test-job","quality":"fast"},
                              [1,2,3,4],self.engines,[1,1],1)
        write_report(self.plan_dir,"plan.json",self.plan)
        for name,value in (("engine_identity",(None,None,self.engines)),
                           ("checked_plan",(self.plan,None))):
            patcher = patch("shard_slot_runner."+name,return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.calls = []

    def make_shard(self,job,plan_dir,folder,engine,index,threads,cancel):
        self.calls.append(index)
        raw = self.root/f"raw-{index}"
        raw.mkdir()
        assigned = self.plan["shards"][index]["camera_ids"]
        for cid in assigned:
            make_map(raw/f"depth{cid:04d}.dmap",cid,cid%4+1)
        folder.mkdir()
        entries = copy_maps(raw,folder/"maps",set(assigned),set(self.plan["camera_ids"]),lambda:None)
        write_report(folder,"shard.json",shard_record(self.plan,index,entries,1.0))

    def run_slot(self,slot=0,cancel=None):
        with patch("shard_slot_runner.run_shard",side_effect=self.make_shard):
            return run_slot(self.job,self.plan_dir,self.output,self.root,slot,2,cancel)

    def test_complete_slot_and_resume(self):
        result = self.run_slot()
        self.assertEqual(self.calls,[0,1])
        self.assertEqual([x["state"] for x in result["shards"]],["computed","computed"])
        again = self.run_slot()
        self.assertEqual(self.calls,[0,1])
        self.assertEqual([x["state"] for x in again["shards"]],["reused","reused"])
        self.assertTrue(again["all_slot_assignments_verified"])

    def test_other_slot_has_disjoint_assignments(self):
        self.run_slot(0)
        self.run_slot(1)
        self.assertEqual(self.calls,[0,1,2,3])

    def test_corruption_stops_without_replacement(self):
        result = self.run_slot()
        folder = Path(result["shards"][0]["path"])
        path = next((folder/"maps").glob("*.dmap"))
        data = path.read_bytes()
        path.write_bytes(data[:-1]+bytes([data[-1]^1]))
        with self.assertRaisesRegex(ValueError,"checksum"):
            self.run_slot()
        self.assertEqual(self.calls,[0,1])
        self.assertNotEqual(path.read_bytes(),data)

    def test_cancel_between_shards_then_resume(self):
        marker = self.root/"cancel"
        def interrupt(*args):
            self.make_shard(*args)
            marker.touch()
        with patch("shard_slot_runner.run_shard",side_effect=interrupt):
            with self.assertRaises(ReconstructionCancelled):
                run_slot(self.job,self.plan_dir,self.output,self.root,0,2,marker)
        self.assertEqual(self.calls,[0])
        marker.unlink()
        result = self.run_slot()
        self.assertEqual(self.calls,[0,1])
        self.assertEqual([x["state"] for x in result["shards"]],["reused","computed"])

    def test_invalid_slot_no_output(self):
        with self.assertRaises(ValueError):
            self.run_slot(99)
        self.assertFalse(self.output.exists())

    def test_unexpected_map_rejected(self):
        result = self.run_slot()
        folder = Path(result["shards"][0]["path"])
        (folder/"maps"/"extra.txt").touch()
        with self.assertRaisesRegex(ValueError,"Unexpected"):
            verify_shard(self.plan,folder,0)


if __name__ == "__main__":
    unittest.main()
