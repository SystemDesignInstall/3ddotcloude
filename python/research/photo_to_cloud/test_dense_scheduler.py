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
