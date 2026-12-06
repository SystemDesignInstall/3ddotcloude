"""Headless tests for snapshot aggregation and truthful presentation."""
import unittest
from unittest.mock import patch, Mock

from resource_monitor import endpoints,collect,display_values
from research_ui import ResearchMixin


def code(port,secret="b"):
    return f"127.0.0.1:{port}/"+"a"*64+"."+secret*32


class MonitorTests(unittest.TestCase):
    def test_endpoints_deduplicate_and_bound(self):
        codes = ["", "invalid", code(8000),code(8000,"c")]+[code(p) for p in range(8001,8012)]
        nodes = endpoints(codes)
        self.assertEqual(len(nodes),8)
        self.assertEqual(nodes[0].port,8000)

    def test_unknown_metrics_are_not_zero(self):
        self.assertEqual(display_values(None),("—",)*5)
        self.assertEqual(display_values({"cpu_percent":0,"memory_total_bytes":2*1024**3,
            "memory_available_bytes":1024**3,"configured_threads":4,"logical_processors":8}),
            ("8","4","0.0%","1.0 / 2.0","—"))

    def test_partial_failure_does_not_hide_other_nodes_or_leak_tokens(self):
        def probe(node):
            if node.port==8001:
                raise RuntimeError(node.token)
            return {"cpu_percent":40,"configured_threads":8}
        with patch("resource_monitor.snapshot",return_value={"cpu_percent":20}), \
             patch("resource_monitor.probe_resources",side_effect=probe):
            rows = collect([code(8001),code(8002)],4)
        self.assertEqual([x[0] for x in rows],["Основной ПК","127.0.0.1:8001","127.0.0.1:8002"])
        self.assertEqual(rows[1][1],"Нет ответа / занят")
        self.assertEqual(rows[2][4],"40.0%")
        self.assertNotIn("b"*32,str(rows))
        self.assertEqual(rows[1][-1],"—")

    def test_hardware_button_routes_current_session(self):
        ui = ResearchMixin()
        ui.root = Mock()
        ui.threads = Mock()
        ui.threads.get.return_value = "16"
        ui.node_code = code(8001)
        ui.dense_node_codes = [code(8002)]
        with patch("resource_monitor.ResourceMonitor") as dialog:
            ui.show_node_resources()
        dialog.assert_called_once_with(ui.root,[code(8001),code(8002)],16)


if __name__ == "__main__":
    unittest.main()
