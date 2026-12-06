from pathlib import Path
import json
import tempfile
import unittest
from threading import Barrier, Event
from unittest.mock import patch

from distributed_depth import dispatch, parse_pool, probe_workers, coordinate
from reconstruct import ReconstructionCancelled


def code(i):
    return f"127.0.0.{i}:8462/" + str(i)*64 + "." + "a"*32


class CoordinatorTests(unittest.TestCase):
    def test_pool_and_engine_gate(self):
        pairings = parse_pool(json.dumps([code(1),code(2)]))
        with self.assertRaises(ValueError):
            parse_pool(json.dumps([code(1),code(1)]))
        with patch("distributed_depth.capability",return_value={
                "enabled":True,"engine_binaries":{"a":1},"threads":8}):
            self.assertEqual(probe_workers(pairings,{"a":1},16),[16,8,8])
            with self.assertRaisesRegex(ValueError,"incompatible"):
                probe_workers(pairings,{"a":2},16)

    def test_concurrent_slots_sequential_within_slot(self):
        plan = {"shards":[{"index":0,"worker_slot":0},{"index":1,"worker_slot":0},
                          {"index":2,"worker_slot":1},{"index":3,"worker_slot":1}]}
        sync = Barrier(2,timeout=5)
        events = {0:[],1:[]}
        def execute(slot,task):
            events[slot].append(task["index"])
            sync.wait()
            return {"index":task["index"]}
        result = dispatch(plan,execute,lambda:None,lambda:None)
        self.assertEqual(events,{0:[0,1],1:[2,3]})
        self.assertEqual([x["index"] for x in result],list(range(4)))

    def test_abort_siblings(self):
        plan = {"shards":[{"index":0,"worker_slot":0},{"index":1,"worker_slot":1},
                          {"index":2,"worker_slot":1}]}
        stopped = Event()
        def check():
            if stopped.is_set():
                raise ReconstructionCancelled("cancel")
        def execute(slot,task):
            if slot==0:
                raise ValueError("failed")
            self.assertTrue(stopped.wait(5))
            check()
        with self.assertRaises((ValueError,ReconstructionCancelled)):
            dispatch(plan,execute,stopped.set,check)
        self.assertTrue(stopped.is_set())

    def test_coordinate_calls_all_stages_and_publishes_only_verified_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root/"job"
            job.mkdir()
            pairings = parse_pool(json.dumps([code(1)]))
            plan = {"job_id":"j","plan_id":"p","camera_ids":[1,2,3],
                    "engine_binaries":{"e":1},
                    "shards":[{"index":0,"worker_slot":0,"camera_ids":[1,3]},
                              {"index":1,"worker_slot":1,"camera_ids":[2]}]}
            def make_plan(job,path,*args):
                path.mkdir()
                return plan
            def local(job,pd,out,engine,index,threads,cancel):
                out.mkdir()
                return {"assignment":plan["shards"][index],"elapsed_seconds":1.0}
            def remote(job,pd,index,out,pairing,check):
                out.mkdir()
                return {"assignment":plan["shards"][index],"elapsed_seconds":2.0}
            def merge(job,pd,paths,out,engine,cancel):
                self.assertTrue(all(p.is_dir() for p in paths))
                out.mkdir()
                return {"initial_map_bytes":100}
            def finish(job,pd,barrier,out,engine,threads,cancel):
                out.mkdir()
                return {"point_count":100,"global_refinement_and_fusion_seconds":.5}
            with patch("distributed_depth.engine_identity",return_value=(None,None,{"e":1})), \
                 patch("distributed_depth.probe_workers",return_value=[16,8]), \
                 patch("distributed_depth.create_plan",side_effect=make_plan), \
                 patch("distributed_depth.run_shard",side_effect=local), \
                 patch("distributed_depth.submit_shard",side_effect=remote), \
                 patch("distributed_depth.assemble",side_effect=merge), \
                 patch("distributed_depth.refine",side_effect=finish) as refine_mock, \
                 patch("distributed_depth.verify_result",return_value={"job_id":"j"}) as verify:
                result = coordinate(job,root/"result",root,pairings,16)
                self.assertEqual(result["point_count"],100)
                self.assertTrue((root/"result/coordinator.json").is_file())
                verify.assert_called_once()
                refine_mock.reset_mock()
                with patch("distributed_depth.submit_shard",side_effect=ValueError("remote failed")):
                    with self.assertRaises((ValueError,ReconstructionCancelled)):
                        coordinate(job,root/"failed",root,pairings,16)
                refine_mock.assert_not_called()
                self.assertFalse((root/"failed").exists())
