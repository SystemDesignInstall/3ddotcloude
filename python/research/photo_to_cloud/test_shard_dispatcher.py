from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from initial_depth_shards import make_plan, copy_maps, shard_record, write_report
from lan_features import Pairing, NodeError
from portable_dense import create_job
from shard_dispatcher import dispatch
from test_depth_checkpoint import make_map


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        ws = self.root/"workspace"
        (ws/"images").mkdir(parents=True)
        (ws/"sparse").mkdir()
        for name in ("a.jpg","b.jpg","c.jpg"):
            (ws/"images"/name).write_bytes(name.encode())
        for name in ("cameras.bin","images.bin","points3D.bin"):
            (ws/"sparse"/name).write_bytes(name.encode())
        self.job,self.plan_dir,self.output = (self.root/n for n in ("job","plan","results"))
        manifest = create_job(ws,self.job,"fast")
        self.engines = {"engine":"test"}
        self.plan = make_plan(manifest,[1,2,3,4],self.engines,[1,1],1)
        self.plan_dir.mkdir()
        write_report(self.plan_dir,"plan.json",self.plan)
        self.nodes = [Pairing("127.0.0.1",p,str(p-8000)*64,"b"*32) for p in (8001,8002)]
        self.calls = []
        self.lock = threading.Lock()
        self.fail = set()
        self.disabled = set()

    def health(self,node):
        return {"enabled":node.port not in self.disabled,"engine_binaries":self.engines}

    def submit(self,job,plan,index,target,node,check):
        check()
        with self.lock:
            self.calls.append((index,node.port))
        if node.port in self.fail:
            raise NodeError("test disconnect")
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            raw = Path(tmp)
            ids = self.plan["shards"][index]["camera_ids"]
            for cid in ids:
                make_map(raw/f"depth{cid:04d}.dmap",cid,cid%4+1)
            target.mkdir()
            entries = copy_maps(raw,target/"maps",set(ids),{1,2,3,4},check)
            write_report(target,"shard.json",shard_record(self.plan,index,entries,1.0))

    def run_dispatch(self):
        with patch("shard_dispatcher.capability",side_effect=self.health), patch("shard_dispatcher.submit_shard",side_effect=self.submit):
            return dispatch(self.job,self.plan_dir,self.output,self.nodes)

    def test_complete_and_resume(self):
        result = self.run_dispatch()
        self.assertTrue(result["complete"])
        self.assertEqual(sorted(i for i,_ in self.calls),[0,1,2,3])
        again = self.run_dispatch()
        self.assertEqual(len(self.calls),4)
        self.assertTrue(all(x["state"]=="reused" for x in again["shards"]))

    def test_failed_node_reassigned(self):
        self.fail.add(8001)
        result = self.run_dispatch()
        self.assertTrue(result["complete"])
        self.assertEqual(sorted(i for i,p in self.calls if p==8002),[0,1,2,3])

    def test_no_compatible_nodes(self):
        self.disabled = {8001,8002}
        result = self.run_dispatch()
        self.assertFalse(result["complete"])
        self.assertEqual(result["missing"],[0,1,2,3])
        self.assertEqual(self.calls,[])

    def test_local_worker_can_finish_when_all_remotes_disabled(self):
        self.disabled = {8001,8002}
        def local(index,target):
            self.submit(self.job,self.plan_dir,index,target,
                        Pairing("127.0.0.1",9000,"c"*64,"d"*32),lambda:None)
        with patch("shard_dispatcher.capability",side_effect=self.health):
            result = dispatch(self.job,self.plan_dir,self.output,self.nodes,local_execute=local)
        self.assertTrue(result["complete"])
        self.assertEqual(sorted(self.calls),[(i,9000) for i in range(4)])

    def test_duplicate_node_rejected(self):
        self.nodes = [self.nodes[0],self.nodes[0]]
        with self.assertRaisesRegex(ValueError,"Duplicate"):
            self.run_dispatch()

    def test_corrupt_previous_output_blocks_resume(self):
        result = self.run_dispatch()
        path = next((Path(result["shards"][0]["path"])/"maps").glob("*.dmap"))
        data = path.read_bytes()
        path.write_bytes(data[:-1]+bytes([data[-1]^1]))
        with self.assertRaisesRegex(ValueError,"checksum"):
            self.run_dispatch()
        self.assertEqual(len(self.calls),4)


if __name__ == "__main__":
    unittest.main()
