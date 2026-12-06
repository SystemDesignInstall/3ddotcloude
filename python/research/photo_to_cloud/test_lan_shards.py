from pathlib import Path
from threading import Thread
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_STORED
from lan_dense import unpack
from initial_depth_shards import write_report

from lan_features import NodeServer, NodeError, Pairing, node_context
from lan_shards import submit_shard, capability
from initial_depth_shards import make_plan, shard_record, copy_maps
from portable_dense import create_job, canonical, load_manifest
from test_depth_checkpoint import make_map


class ShardTransportTests(unittest.TestCase):
    def test_pinned_tls_roundtrip_and_engine_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root/"workspace"
            (ws/"images").mkdir(parents=True)
            (ws/"sparse").mkdir()
            for name in ("a.jpg","b.jpg","c.jpg"):
                (ws/"images"/name).write_bytes(b"image")
            for name in ("images.bin","cameras.bin","points3D.bin"):
                (ws/"sparse"/name).write_bytes(b"model")
            job = root/"job"
            manifest = create_job(ws,job,"fast")
            engine = {"interface":{"size":1,"sha256":"a"*64},
                      "densifier":{"size":1,"sha256":"b"*64}}
            plan = make_plan(manifest,[1,2,3],engine,[1,1])
            folder = root/"plan"
            folder.mkdir()
            (folder/"plan.json").write_bytes(canonical(plan))
            tls = root/"tls"
            tls.mkdir()
            context,fingerprint = node_context(tls)
            token = "c"*32
            with NodeServer(("127.0.0.1",0),context,token,2,None,shard_engine=root,
                            shard_identity=engine) as server:
                thread = Thread(target=server.serve_forever,daemon=True)
                thread.start()
                pairing = Pairing("127.0.0.1",server.server_port,fingerprint,token)
                def fake(job,plan_dir,result,engine_dir,index,threads,cancel):
                    current = load_manifest(plan_dir/"plan.json")
                    assignment = current["shards"][index]
                    raw = result.parent/"raw"
                    raw.mkdir()
                    for cid in assignment["camera_ids"]:
                        make_map(raw/f"depth{cid:04d}.dmap",cid,cid%3+1)
                    result.mkdir()
                    maps = copy_maps(raw,result/"maps",set(assignment["camera_ids"]),{1,2,3},lambda:None)
                    (result/"shard.json").write_bytes(canonical(shard_record(current,index,maps,1.0)))
                try:
                    with patch("lan_shards.run_shard",side_effect=fake) as run:
                        result = submit_shard(job,folder,0,root/"result",pairing)
                        self.assertEqual(result["assignment"],plan["shards"][0])
                        self.assertEqual(len(result["maps"]),len(plan["shards"][0]["camera_ids"]))
                        self.assertEqual(run.call_count,1)
                        self.assertTrue(capability(pairing)["enabled"])
                        wrong = Pairing(pairing.host,pairing.port,fingerprint,"d"*32)
                        with self.assertRaises(NodeError):
                            capability(wrong)
                        server.shard_identity = {"other":True}
                        with self.assertRaisesRegex(NodeError,"incompatible"):
                            submit_shard(job,folder,0,root/"wrong",pairing)
                        server.shard_engine = None
                        with self.assertRaisesRegex(NodeError,"disabled"):
                            submit_shard(job,folder,0,root/"disabled",pairing)
                        self.assertEqual(run.call_count,1)
                finally:
                    server.shutdown()
                    thread.join(timeout=5)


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
        patcher = patch("lan_shards.run_shard",side_effect=self.fake_run)
        patcher.start()
        self.addCleanup(patcher.stop)
        tls = self.root/"tls"
        tls.mkdir()
        context,fingerprint = node_context(tls)
        self.server = NodeServer(("127.0.0.1",0),context,"a"*32,2,None,shard_engine=self.root,shard_identity=self.engines)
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
        return submit_shard(self.job,self.plan_dir,0,self.output,self.pairing)

    def test_session_cache_reuses_workspace_and_cleans_up(self):
        cache = tempfile.TemporaryDirectory(dir=self.root)
        self.server.shard_cache = cache
        self.addCleanup(cache.cleanup)
        self.submit()
        self.assertEqual(capability(self.pairing)["cached_job_id"],self.plan["job_id"])
        self.assertTrue((Path(cache.name)/"verified-job/workspace/images/a.jpg").is_file())
        # Observe wire contents: second request carries metadata, not images.
        import lan_shards
        original = lan_shards.archive_files
        observed = []
        def capture(path,entries,check):
            items = list(entries)
            if path.name == "request.zip":
                observed.append([name for name,_ in items])
            return original(path,items,check)
        with patch("lan_shards.archive_files",side_effect=capture):
            result = submit_shard(self.job,self.plan_dir,1,self.root/"second",self.pairing)
        self.assertEqual(result["assignment"],self.plan["shards"][1])
        self.assertEqual(observed,[["job.json","plan.json","assignment.json"]])
        self.assertEqual(self.calls,[0,1])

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
