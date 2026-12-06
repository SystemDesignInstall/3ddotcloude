from pathlib import Path
import json
import tempfile
import unittest

from initial_depth_shards import (partition,make_plan,validate_plan,copy_maps,shard_record,
                                  collect_shards,SHARD_SCHEMA,BARRIER_SCHEMA)
from test_depth_checkpoint import make_map


class InitialDepthShardsTests(unittest.TestCase):
    def plan(self):
        return make_plan({"job_id":"test-job","quality":"fast"},[1,2,3,4],{"engine":"test"},[1,1],2)

    def test_weighted_partition_complete_and_bounded(self):
        ids = list(range(1,101))
        shards = partition(ids,[8,2],7)
        self.assertEqual(sorted(c for s in shards for c in s["camera_ids"]),ids)
        self.assertTrue(all(1 <= len(s["camera_ids"]) <= 7 for s in shards))
        self.assertEqual(sum(len(s["camera_ids"]) for s in shards if s["worker_slot"]==0),80)
        with self.assertRaises(ValueError):
            partition([1,1],[1])
        with self.assertRaises(ValueError):
            partition(ids,[0])

    def test_plan_must_match_exact_contract(self):
        plan = self.plan()
        validate_plan(plan,{"job_id":"test-job","quality":"fast"},[1,2,3,4],{"engine":"test"})
        plan["shards"][0]["camera_ids"] = [2,3]
        with self.assertRaises(ValueError):
            validate_plan(plan,{"job_id":"test-job","quality":"fast"},[1,2,3,4],{"engine":"test"})

    def create_results(self,root,plan):
        sources = []
        for shard in plan["shards"]:
            raw = root/f"raw-{shard['index']}"
            raw.mkdir()
            for cid in shard["camera_ids"]:
                # Neighbor may be assigned to a different worker.
                make_map(raw/f"depth{cid:04d}.dmap",cid,cid%4+1)
            folder = root/f"shard-{shard['index']}"
            folder.mkdir()
            entries = copy_maps(raw,folder/"maps",set(shard["camera_ids"]),set(plan["camera_ids"]),lambda:None)
            report = shard_record(plan,shard["index"],entries,1.0)
            (folder/"shard.json").write_text(json.dumps(report),encoding="utf-8")
            sources.append(folder)
        return sources

    def test_complete_initial_barrier_and_duplicate_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = self.plan()
            sources = self.create_results(root,plan)
            result = collect_shards(plan,list(reversed(sources)),root/"barrier")
            self.assertEqual(result["schema"],BARRIER_SCHEMA)
            self.assertTrue(result["requires_global_refinement"])
            self.assertEqual(len(result["maps"]),4)
            with self.assertRaisesRegex(ValueError,"Incomplete"):
                collect_shards(plan,sources[:1],root/"incomplete")
            with self.assertRaisesRegex(ValueError,"Duplicate"):
                collect_shards(plan,[sources[0],sources[0]],root/"duplicate")
            path = next((sources[0]/"maps").glob("*.dmap"))
            data = path.read_bytes()
            path.write_bytes(data[:-1]+bytes([data[-1]^1]))
            with self.assertRaisesRegex(ValueError,"checksum"):
                collect_shards(plan,sources,root/"changed")

    def test_cross_plan_and_out_of_assignment_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = self.plan()
            sources = self.create_results(root,plan)
            manifest = sources[1]/"shard.json"
            report = json.loads(manifest.read_text())
            report["plan_id"] = "another-plan"
            manifest.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError,"another plan"):
                collect_shards(plan,sources,root/"wrong")
            raw = root/"unexpected"
            raw.mkdir()
            make_map(raw/"depth0004.dmap",4,1)
            with self.assertRaisesRegex(ValueError,"assignment"):
                copy_maps(raw,root/"bad",{1},{1,2,3,4},lambda:None)


if __name__ == "__main__":
    unittest.main()
