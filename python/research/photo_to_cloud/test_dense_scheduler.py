from unittest import TestCase
from unittest.mock import patch
from dense_scheduler import next_queued, eligible_after_probe, probe_node


class DenseSchedulerTests(TestCase):
    def setUp(self):
        self.rows = [{"id":"old","status":"failed"}, {"id":"a","status":"queued"},
                     {"id":"b","status":"queued"}, {"id":"done","status":"succeeded"}]

    def test_fifo_skips_terminal_and_blocks_active(self):
        self.assertEqual(next_queued(self.rows)["id"], "a")
        self.assertIsNone(next_queued(self.rows + [{"id":"r","status":"running"}]))
        self.assertIsNone(next_queued([{"id":"x","status":"interrupted"}]))

    def test_stale_probe_cannot_dispatch(self):
        args = dict(enabled=True,busy=False,current_code="c",probed_code="c")
        self.assertEqual(eligible_after_probe(self.rows,"a",**args)["id"],"a")
        self.assertIsNone(eligible_after_probe(self.rows,"b",**args))
        self.assertIsNone(eligible_after_probe(self.rows,"a",**{**args,"busy":True}))
        self.assertIsNone(eligible_after_probe(self.rows,"a",**{**args,"enabled":False}))
        self.assertIsNone(eligible_after_probe(self.rows,"a",**{**args,"current_code":"other"}))

    def test_capability_gate(self):
        with patch("dense_scheduler.Pairing.parse"), patch("dense_scheduler.capability") as cap:
            cap.return_value = {"enabled":True,"threads":16}
            self.assertEqual(probe_node("c"),16)
            for report in ({"enabled":False,"threads":16},{"enabled":True,"threads":0},
                           {"enabled":True,"threads":True}):
                cap.return_value = report
                with self.assertRaises(ValueError):
                    probe_node("c")



class DensePoolTests(TestCase):
    def code(self, host, token="a"):
        return f"{host}:8462/" + "b"*64 + "." + token*32

    def test_pool_dedup_and_limit(self):
        from dense_scheduler import node_codes
        a, b = self.code("127.0.0.1"), self.code("127.0.0.2")
        changed = self.code("127.0.0.1", "c")
        self.assertEqual(node_codes(a,[b,changed]), (changed,b))
        self.assertEqual(len(node_codes(a,[self.code(f"127.0.0.{i}") for i in range(2,12)])),8)

    def test_pool_prefers_available_and_current(self):
        from dense_scheduler import select_node, eligible_pool_dispatch
        a,b,c = [self.code(f"127.0.0.{i}") for i in range(1,4)]
        results = ((a,None),(b,8),(c,16))
        self.assertEqual(select_node(results,(a,b,c)),(c,16))
        self.assertEqual(select_node(results,(a,b)),(b,8))
        rows = [{"id":"a","status":"queued"}]
        args = dict(enabled=True,busy=False,current_codes=(a,b,c),probed_codes=(a,b,c),results=results)
        self.assertEqual(eligible_pool_dispatch(rows,"a",**args),(rows[0],(c,16)))
        self.assertIsNone(eligible_pool_dispatch(rows,"a",**{**args,"current_codes":(a,b)}))
        self.assertIsNone(eligible_pool_dispatch(rows,"a",**{**args,"busy":True}))

    def test_probe_pool_isolates_offline_node(self):
        from dense_scheduler import probe_pool
        with patch("dense_scheduler.probe_node", side_effect=[8, ValueError("unavailable")]):
            results = probe_pool(("a","b"))
        self.assertEqual(sorted(t for _,t in results if t is not None),[8])
        self.assertEqual(sum(t is None for _,t in results),1)


class ParallelPlanTests(TestCase):
    def test_assigns_distinct_jobs_and_nodes(self):
        from dense_scheduler import parallel_plan
        codes = tuple(f"127.0.0.{i}:8462/" + "a"*64 + "." + "b"*32 for i in range(1,4))
        rows = [{"id":"a","job_id":"x","status":"queued"},
                {"id":"b","job_id":"x","status":"queued"},
                {"id":"c","job_id":"y","status":"queued"}]
        result = parallel_plan(rows, list(zip(codes,(8,16,4))), codes)
        self.assertEqual([(r["id"],c) for r,c in result],[("a",codes[1]),("c",codes[0])])
        rows[0].update(status="running",node="127.0.0.2:8462")
        self.assertEqual([(r["id"],c) for r,c in parallel_plan(rows,list(zip(codes,(8,16,4))),codes)],
                         [("c",codes[0])])
        rows[0]["node"] = None
        self.assertEqual(parallel_plan(rows,list(zip(codes,(8,16,4))),codes),[])
