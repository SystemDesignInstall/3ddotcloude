"""GUI contract tests without a live Tk display or native reconstruction."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from research_ui import ResearchMixin, shard_command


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
        with patch('research_ui.DistributedSettingsDialog') as dialog:
            dialog.return_value.result = ('job','engine',16,128,(code,),'job','fast')
            ui.start_distributed_depth()
        args,kw = ui.start_research.call_args
        self.assertEqual(args[0],'distributed-depth')
        self.assertEqual(kw['shard_codes'],(code,))
        self.assertNotIn(code,str(args))
        self.assertIn(128,args[2])

    def test_resume_directory_routes_to_coordinator(self):
        ui = self.make_ui()
        code = '127.0.0.1:8462/'+'a'*64+'.'+'b'*32
        with patch('research_ui.DistributedSettingsDialog') as dialog, \
             patch('research_ui.messagebox.askyesno',return_value=True), \
             patch('research_ui.filedialog.askdirectory',return_value='checkpoint'):
            dialog.return_value.result = ('job','engine',16,128,(code,),'job','fast')
            ui.start_resumable_depth()
        args,kw = ui.start_research.call_args
        self.assertEqual(args[2][-2:],['--resume-dir','checkpoint'])
        self.assertEqual(kw['shard_codes'],(code,))

    def test_resume_from_photos_routes_quality_and_checkpoint(self):
        ui = self.make_ui()
        code = '127.0.0.1:8462/'+'a'*64+'.'+'b'*32
        with patch('research_ui.DistributedSettingsDialog') as dialog, \
             patch('research_ui.messagebox.askyesno',return_value=True), \
             patch('research_ui.filedialog.askdirectory',return_value='checkpoint'):
            dialog.return_value.result = ('photos','engine',16,128,(code,),'photos','detail')
            ui.start_resumable_depth()
        args,kw = ui.start_research.call_args
        self.assertEqual(args[2][:4],['--images','photos','--quality','detail'])
        self.assertEqual(args[2][-2:],['--resume-dir','checkpoint'])
        self.assertEqual(kw['shard_codes'],(code,))

    def test_frozen_command(self):
        with patch('research_ui.sys.frozen',True,create=True):
            cmd = shard_command(['--job','job'],Path('cancel'))
        self.assertEqual(cmd[1:],['--initial-depth-shard','coordinate','--job','job','--cancel-file','cancel'])

    def test_result_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            ui = self.make_ui()
            ui.result_dir = Path(tmp)
            ui.cancel_requested = False
            ui.preview_button,ui.status = Mock(),Mock()
            (ui.result_dir/'dense.ply').touch()
            summary = {'schema':'spatial.photo.distributed-depth-coordinator.v1','job_id':'j','point_count':123,'plan_id':'p','experimental':True,'shard_count':1}
            (ui.result_dir/'coordinator.json').write_text(json.dumps(summary))
            with patch('research_ui.dense_job_report',return_value={'job_id':'j','point_count':123,'plan_id':'p'}):
                ui.finish_research('research-distributed-depth',0)
            ui.preview_button.configure.assert_called_with(state='normal')
            with patch('research_ui.dense_job_report',return_value={'job_id':'other','point_count':123,'plan_id':'p'}), patch('research_ui.messagebox.showerror'):
                ui.finish_research('research-distributed-depth',0)
            ui.preview_button.configure.assert_called_with(state='disabled')


if __name__ == '__main__':
    unittest.main()
