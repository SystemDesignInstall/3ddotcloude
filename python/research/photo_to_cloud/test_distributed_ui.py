"""GUI contract tests without a live Tk display or native reconstruction."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from research_ui import ResearchMixin, shard_coordinate_command


class DistributedUiTests(unittest.TestCase):
    def make_ui(self):
        ui = ResearchMixin()
        ui.root = Mock()
        ui.process = None
        ui.installing = ui.detecting_hardware = False
        ui.threads = Mock()
        ui.threads.get.return_value = '16'
        ui.research_destination = Mock(return_value=Path('result'))
        ui.start_research = Mock()
        return ui

    def test_dialog_routes_secrets_outside_arguments(self):
        ui = self.make_ui()
        code = '127.0.0.1:8462/'+'a'*64+'.'+'b'*32
        with patch('research_ui.messagebox.askyesno',return_value=True), \
             patch('research_ui.filedialog.askdirectory',side_effect=['job','engine']), \
             patch('research_ui.dense_job_report',return_value={'job_id':'j'}), \
             patch('research_ui.simpledialog.askinteger',side_effect=[1,128]), \
             patch('research_ui.simpledialog.askstring',return_value=code) as ask:
            ui.coordinate_dense_project()
        self.assertEqual(ask.call_args.kwargs['show'],'*')
        args,kw = ui.start_research.call_args
        self.assertEqual(args[0],'distributed-depth')
        self.assertEqual(json.loads(kw['shard_pool']),[code])
        self.assertNotIn(code,str(args))
        self.assertIn(128,args[2])

    def test_frozen_command(self):
        with patch('research_ui.sys.frozen',True,create=True):
            cmd = shard_coordinate_command(['--job','job'],Path('cancel'))
        self.assertEqual(cmd[1:],['--initial-depth-shard','coordinate','--job','job','--cancel-file','cancel'])

    def test_result_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            ui = self.make_ui()
            ui.result_dir = Path(tmp)
            ui.cancel_requested = False
            ui.preview_button,ui.status = Mock(),Mock()
            (ui.result_dir/'dense.ply').touch()
            summary = {'schema':'spatial.photo.distributed-depth-coordinator.v1','job_id':'j','point_count':123}
            (ui.result_dir/'coordinator.json').write_text(json.dumps(summary))
            with patch('research_ui.dense_job_report',return_value={'job_id':'j','point_count':123}):
                ui.finish_research('research-distributed-depth',0)
            ui.preview_button.configure.assert_called_with(state='normal')
            with patch('research_ui.dense_job_report',return_value={'job_id':'other','point_count':123}):
                ui.finish_research('research-distributed-depth',0)
            ui.preview_button.configure.assert_called_with(state='disabled')


if __name__ == '__main__':
    unittest.main()
