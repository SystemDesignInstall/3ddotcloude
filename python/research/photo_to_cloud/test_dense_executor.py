from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from dense_executor import DenseExecutor
from dense_queue import DenseQueue


class DenseExecutorTests(unittest.TestCase):
    def test_two_processes_independent_cancel_and_finish(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = DenseQueue(root/"queue.sqlite")
            for name in ("a","b"):
                folder = root/name
                folder.mkdir()
                (folder/"workspace").mkdir()
                (folder/"job.json").write_text(json.dumps({
                    "schema":"spatial.photo.portable-dense.v1","job_id":name}))
                store.add(folder,root,name)
            rows = store.rows()
            executor = DenseExecutor(store)
            first, second = Mock(), Mock()
            first.poll.return_value = second.poll.return_value = None
            codes = [f"127.0.0.{i}:8462/" + "a"*64 + "." + "b"*32 for i in (1,2)]
            with patch("dense_executor.subprocess.Popen", side_effect=[first,second]) as launch:
                executor.start(rows[0],codes[0])
                executor.start(rows[1],codes[1])
                self.assertEqual(len(executor.active),2)
                for call, code in zip(launch.call_args_list,codes):
                    self.assertNotIn(code,call.args[0])
                    self.assertEqual(call.kwargs["env"]["SPATIAL_PHOTO_NODE"],code)
                executor.stop(rows[0]["id"])
                self.assertTrue(executor.active[rows[0]["id"]]["cancel"].exists())
                self.assertFalse(executor.active[rows[1]["id"]]["cancel"].exists())
                first.poll.return_value = 130
                self.assertEqual(executor.poll(),[(rows[0]["id"],"cancelled")])
                self.assertEqual(len(executor.active),1)
                result = Path(executor.active[rows[1]["id"]]["row"]["result"])
                result.mkdir()
                (result/"dense.ply").touch()
                (result/"result.json").write_text(json.dumps({
                    "schema":"spatial.photo.portable-dense.v1.result","job_id":rows[1]["job_id"],"point_count":3}))
                second.poll.return_value = 0
                self.assertEqual(executor.poll(),[(rows[1]["id"],"succeeded")])
                self.assertFalse(executor.active)
            self.assertEqual([row["status"] for row in store.rows()],["cancelled","succeeded"])


if __name__ == "__main__":
    unittest.main()
