from pathlib import Path
from threading import Thread
import tempfile
import unittest
from unittest.mock import patch

from lan_features import NodeServer, NodeError, Pairing, node_context
from lan_shards import submit_shard, capability
from shard_workspace_cache import WorkspaceCache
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
            cache_dir = root/"cache"
            cache_dir.mkdir()
            cache = WorkspaceCache(cache_dir,1024**2)
            with NodeServer(("127.0.0.1",0),context,token,2,None,shard_engine=root,
                            shard_identity=engine,shard_cache=cache) as server:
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
                        self.assertEqual(capability(pairing)["cached_job_id"],manifest["job_id"])
                        with patch("lan_shards.workspace_files",side_effect=AssertionError("cache hit must not upload workspace")):
                            second = submit_shard(job,folder,1,root/"second",pairing)
                        self.assertEqual(second["assignment"],plan["shards"][1])
                        self.assertEqual(run.call_count,2)
                        wrong = Pairing(pairing.host,pairing.port,fingerprint,"d"*32)
                        with self.assertRaises(NodeError):
                            capability(wrong)
                        server.shard_identity = {"other":True}
                        with self.assertRaisesRegex(NodeError,"incompatible"):
                            submit_shard(job,folder,0,root/"wrong",pairing)
                        server.shard_engine = None
                        with self.assertRaisesRegex(NodeError,"disabled"):
                            submit_shard(job,folder,0,root/"disabled",pairing)
                        self.assertEqual(run.call_count,2)
                finally:
                    server.shutdown()
                    thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
