from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from lan_features import NodeServer, Pairing, NodeError, node_context
from node_resources import utilization, snapshot, probe_resources


class ResourceTests(unittest.TestCase):
    def test_utilization_counter_math(self):
        self.assertEqual(utilization((100,50),(200,75)),75)
        self.assertIsNone(utilization((100,50),(100,50)))
        self.assertIsNone(utilization((100,50),(200,160)))
        self.assertIsNone(utilization(None,(200,75)))

    def test_snapshot_bounds_and_unavailable(self):
        with patch("node_resources.cpu_ticks",side_effect=[(100,50),(200,75)]), \
             patch("node_resources.memory_bytes",return_value=(1000,600)), \
             patch("node_resources.time.sleep"):
            result = snapshot(8)
        self.assertEqual(result["cpu_percent"],75)
        self.assertEqual(result["memory_available_bytes"],600)
        self.assertIsNone(result["gpu_percent"])
        with patch("node_resources.cpu_ticks",return_value=None), \
             patch("node_resources.memory_bytes",return_value=(100,200)), \
             patch("node_resources.time.sleep"):
            result = snapshot(4)
        self.assertIsNone(result["cpu_percent"])
        self.assertIsNone(result["memory_total_bytes"])

    def test_authenticated_loopback_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            context,fingerprint = node_context(Path(tmp))
            with NodeServer(("127.0.0.1",0),context,"a"*32,4,None) as server:
                thread = Thread(target=server.serve_forever,daemon=True)
                thread.start()
                try:
                    node = Pairing("127.0.0.1",server.server_port,fingerprint,"a"*32)
                    report = probe_resources(node)
                    self.assertEqual(report["configured_threads"],4)
                    wrong = Pairing(node.host,node.port,node.fingerprint,"b"*32)
                    with self.assertRaises(NodeError):
                        probe_resources(wrong)
                finally:
                    server.shutdown()
                    thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
