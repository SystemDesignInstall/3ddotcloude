"""Real loopback TLS transport with a synthetic depth-map engine, not native OpenMVS."""
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_STORED

from initial_depth_shards import make_plan, copy_maps, shard_record, write_report
from lan_dense import unpack
from lan_features import NodeServer, Pairing, NodeError, node_context
from lan_shards import capability, submit_shard
from portable_dense import create_job
from test_depth_checkpoint import make_map


class ShardLanTests(unittest.TestCase):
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
        self.job,self.plan_dir,self.output = (self.root/n for n in ("job","plan","result"))
        manifest = create_job(ws,self.job,"fast")
        self.engines = {"engine":"test"}
        self.plan = make_plan(manifest,[1,2,3],self.engines,[1,1],2)
        self.plan_dir.mkdir()
        write_report(self.plan_dir,"plan.json",self.plan)
        self.calls = []
        self.corrupt = False
        for target,value in (("initial_depth_shards.camera_ids",{1,2,3}),
                             ("lan_shards.engine_identity",(None,None,self.engines))):
            patcher = patch(target,return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("lan_shards.run_shard",side_effect=self.fake_run)
        patcher.start()
        self.addCleanup(patcher.stop)
        tls = self.root/"tls"
        tls.mkdir()
        context,fingerprint = node_context(tls)
        self.server = NodeServer(("127.0.0.1",0),context,"a"*32,2,None,shard_engine=self.root)
        self.thread = Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.pairing = Pairing("127.0.0.1",self.server.server_port,fingerprint,"a"*32)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def fake_run(self,job,plan_dir,output,engine,index,threads,cancel):
        self.calls.append(index)
        self.assertEqual(engine,self.root)
        self.assertEqual(threads,2)
        raw = output.parent/"raw"
        raw.mkdir()
        ids = self.plan["shards"][index]["camera_ids"]
        for cid in ids:
            make_map(raw/f"depth{cid:04d}.dmap",cid,cid%3+1)
        output.mkdir()
        entries = copy_maps(raw,output/"maps",set(ids),{1,2,3},lambda:None)
        write_report(output,"shard.json",shard_record(self.plan,index,entries,1.0))
        if self.corrupt:
            path = next((output/"maps").glob("*.dmap"))
            data = path.read_bytes()
            path.write_bytes(data[:-1]+bytes([data[-1]^1]))

    def submit(self):
        return submit_shard(self.job,self.plan_dir,self.output,self.pairing,0,self.root)

    def test_roundtrip(self):
        self.assertTrue(capability(self.pairing)["enabled"])
        report = self.submit()
        self.assertEqual(report["assignment"],self.plan["shards"][0])
        self.assertEqual(self.calls,[0])
        self.assertTrue((self.output/"shard.json").is_file())
        self.assertEqual(len(list((self.output/"maps").glob("*.dmap"))),2)

    def test_disabled_and_wrong_token(self):
        self.server.shard_engine = None
        with self.assertRaises(NodeError):
            self.submit()
        self.server.shard_engine = self.root
        self.pairing = Pairing(self.pairing.host,self.pairing.port,self.pairing.fingerprint,"b"*32)
        with self.assertRaises(NodeError):
            self.submit()
        self.assertEqual(self.calls,[])
        self.assertFalse(self.output.exists())

    def test_corrupted_map_is_not_published(self):
        self.corrupt = True
        with self.assertRaises(NodeError):
            self.submit()
        self.assertEqual(self.calls,[0])
        self.assertFalse(self.output.exists())

    def test_archive_rejects_executables_and_traversal(self):
        path = self.root/"bad.zip"
        for name in ("engine.exe","maps/../depth0001.dmap","maps/depth0001.dmap/other"):
            with ZipFile(path,"w",compression=ZIP_STORED) as out:
                out.writestr("shard.json","{}")
                out.writestr(name,"x")
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                with self.assertRaises(ValueError):
                    unpack(path,Path(tmp)/"out","shard-result")


if __name__ == "__main__":
    unittest.main()
