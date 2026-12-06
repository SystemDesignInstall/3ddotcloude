"""Headless tests of the new GUI's command and completion routing."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from research_ui import ResearchMixin, android_cloud, dense_job_command, research_cloud, research_command, shard_command, distributed_report


class ResearchUiTests(unittest.TestCase):
    def test_worker_command(self):
        with patch('research_ui.sys.executable', 'program.exe'), patch('research_ui.sys.frozen', True, create=True):
            self.assertEqual(research_command('clean', ['a b.ply', 'new dir']),
                             ['program.exe', '--research-worker', 'clean', 'a b.ply', 'new dir'])
        with patch('research_ui.sys.frozen', False, create=True):
            command = research_command('video', ['clip.mp4', 'result'])
            self.assertEqual(Path(command[2]).name, 'research_worker.py')
            self.assertEqual(command[3:], ['video', 'clip.mp4', 'result'])

    def test_dense_command_and_cancellation(self):
        with patch('research_ui.sys.executable', 'program.exe'), patch('research_ui.sys.frozen', True, create=True):
            self.assertEqual(dense_job_command('send', ['--job','a b','--output','out'], 'cancel'),
                             ['program.exe','--dense-job','send','--job','a b','--output','out','--cancel-file','cancel'])

    def test_dense_gui_routes_to_worker(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            job = root/'job'
            job.mkdir()
            (job/'workspace').mkdir()
            (job/'job.json').write_text(json.dumps({'schema':'spatial.photo.portable-dense.v1','job_id':'x'}))
            ui = ResearchMixin()
            ui.process = None
            ui.installing = ui.detecting_hardware = False
            ui.root = Mock()
            ui.node_code = 'private-pairing-code'
            ui.research_destination = Mock(return_value=root/'result')
            ui.start_research = Mock()
            with patch('research_ui.filedialog.askdirectory', return_value=str(job)):
                ui.send_dense_job()
            ui.start_research.assert_called_once_with('dense-send', root/'result',
                ['--job', str(job), '--output', root/'result'], dense_action='send', node_code=ui.node_code)

    def test_dense_result_completion(self):
        with tempfile.TemporaryDirectory() as d:
            ui = ResearchMixin()
            ui.result_dir = Path(d)
            ui.cancel_requested = False
            ui.status, ui.preview_button = Mock(), Mock()
            (ui.result_dir/'dense.ply').touch()
            (ui.result_dir/'result.json').write_text(json.dumps({
                'schema':'spatial.photo.portable-dense.v1.result','job_id':'x','point_count':123}))
            ui.finish_research('research-dense-send', 0)
            ui.preview_button.configure.assert_called_with(state='normal')
            self.assertIn('123', ui.status.set.call_args.args[0])
            ui.cancel_requested = True
            ui.finish_research('research-dense-send', 130)
            ui.preview_button.configure.assert_called_with(state='disabled')

    def test_partial_cloud_hidden(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/'cleaned.ply').touch()
            self.assertIsNone(research_cloud(root))
            (root/'report.json').write_text('{}')
            self.assertIsNone(research_cloud(root))
            (root/'report.json').write_text(json.dumps({'status':'processed_not_validated'}))
            self.assertEqual(research_cloud(root), root/'cleaned.ply')

    def test_video_success_and_cancel(self):
        with tempfile.TemporaryDirectory() as d:
            ui = ResearchMixin()
            ui.result_dir = Path(d)
            ui.images, ui.status, ui.preview_button = Mock(), Mock(), Mock()
            ui.destination = Mock()
            ui.destination.get.return_value = ''
            (ui.result_dir/'images').mkdir()
            (ui.result_dir/'manifest.json').write_text(json.dumps({'selected_frames':3}))
            ui.cancel_requested = True
            ui.finish_research('research-video', 0)
            ui.images.set.assert_not_called()
            ui.cancel_requested = False
            ui.finish_research('research-video', 0)
            ui.images.set.assert_called_once_with(str(ui.result_dir/'images'))

    def test_android_report_and_completion(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/'cloud.ply').touch()
            self.assertIsNone(android_cloud(root))
            (root/'images').mkdir()
            (root/'trajectory.json').write_text('{}')
            report = dict(format='spatial-capture-import-report', core_imported=False, frames=2, points=3)
            (root/'import_report.json').write_text(json.dumps(report))
            self.assertEqual(android_cloud(root), root/'cloud.ply')
            ui = ResearchMixin()
            ui.result_dir = root
            ui.images, ui.status, ui.preview_button, ui.destination = Mock(), Mock(), Mock(), Mock()
            ui.destination.get.return_value = ''
            ui.cancel_requested = True
            ui.finish_research('research-android', 0)
            ui.images.set.assert_not_called()
            ui.cancel_requested = False
            ui.finish_research('research-android', 0)
            ui.images.set.assert_called_once_with(str(root/'images'))
            ui.destination.set.assert_called_once_with(str(root.parent))
            ui.preview_button.configure.assert_called_with(state='normal')
            report['points'] = 0
            (root/'import_report.json').write_text(json.dumps(report))
            self.assertIsNone(android_cloud(root))
            ui.finish_research('research-android', 0)
            ui.preview_button.configure.assert_called_with(state='disabled')

    def test_hip_dialog_routes_to_worker(self):
        ui = ResearchMixin()
        ui.process = None
        ui.installing = ui.detecting_hardware = False
        ui.root = Mock()
        ui.threads = Mock()
        ui.threads.get.return_value = '16'
        ui.research_destination = Mock(return_value=Path('result'))
        ui.start_research = Mock()
        with patch('research_ui.messagebox.askyesno', return_value=True), \
             patch('research_ui.filedialog.askdirectory', return_value='workspace'), \
             patch.object(ui, 'select_research_engine', return_value='colmap.exe'), \
             patch('research_ui.simpledialog.askinteger', side_effect=[2, 2560]):
            ui.replay_hip_dense()
        ui.start_research.assert_called_once_with('hip-replay', Path('result'),
            ['--workspace','workspace','--output',Path('result'),'--colmap','colmap.exe',
             '--gpu-index',2,'--max-image-size',2560,'--threads',16])

    def test_hip_completion_does_not_claim_gpu_verified(self):
        with tempfile.TemporaryDirectory() as d:
            ui = ResearchMixin()
            ui.result_dir = Path(d)
            ui.cancel_requested = False
            ui.status, ui.preview_button = Mock(), Mock()
            (ui.result_dir/'dense.ply').touch()
            (ui.result_dir/'report.json').write_text(json.dumps({
                'schema':'spatial.photo.colmap-dense-replay.v1','point_count':123}))
            ui.finish_research('research-hip-replay', 0)
            ui.preview_button.configure.assert_called_with(state='normal')
            self.assertIn('123', ui.status.set.call_args.args[0])
            self.assertIn('не подтверждены', ui.status.set.call_args.args[0])
            ui.cancel_requested = True
            ui.finish_research('research-hip-replay', 130)
            ui.preview_button.configure.assert_called_with(state='disabled')

    def test_distributed_dialog_routes_and_command(self):
        with patch('research_ui.sys.executable','program.exe'), patch('research_ui.sys.frozen',True,create=True):
            self.assertEqual(shard_command(['--job','a b'],'cancel'),
                             ['program.exe','--initial-depth-shard','coordinate','--job','a b','--cancel-file','cancel'])
        ui = ResearchMixin()
        ui.process = None
        ui.installing = ui.detecting_hardware = False
        ui.root = Mock()
        ui.threads = Mock()
        ui.threads.get.return_value = '32'
        ui.node_code = 'private-code'
        ui.dense_node_codes = ['other-code']
        ui.research_destination = Mock(return_value=Path('output'))
        ui.start_research = Mock()
        with patch('research_ui.DistributedSettingsDialog') as dialog:
            dialog.return_value.result = ('job','patched',32,256,('private-code',),'job','fast')
            ui.start_distributed_depth()
            dialog.assert_called_once_with(ui.root,['private-code','other-code'],'32')
        ui.start_research.assert_called_once_with('distributed-depth',Path('output'),
            ['--job','job','--output',Path('output'),'--openmvs-dir','patched',
             '--threads',32,'--batch-size',256],shard_codes=('private-code',))

    def test_distributed_photo_source_routes_to_preparation(self):
        ui = ResearchMixin()
        ui.process = None
        ui.installing = ui.detecting_hardware = False
        ui.root,ui.threads = Mock(),Mock()
        ui.research_destination = Mock(return_value=Path('output'))
        ui.start_research = Mock()
        with patch('research_ui.DistributedSettingsDialog') as dialog:
            dialog.return_value.result = ('photos','patched',16,128,('private-code',),'photos','detail')
            ui.start_distributed_depth()
        ui.start_research.assert_called_once_with('distributed-depth',Path('output'),
            ['--images','photos','--quality','detail','--output',Path('output'),'--openmvs-dir','patched',
             '--threads',16,'--batch-size',128],shard_codes=('private-code',))

    def test_distributed_result_requires_coordinator_report(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/'dense.ply').touch()
            (root/'result.json').write_text(json.dumps({
                'schema':'spatial.photo.portable-dense.v1.result','job_id':'x',
                'point_count':123,'plan_id':'p'}))
            self.assertIsNone(distributed_report(root))
            summary = {'schema':'spatial.photo.distributed-depth-coordinator.v1',
                       'experimental':True,'job_id':'x','plan_id':'p',
                       'point_count':123,'shard_count':2}
            (root/'coordinator.json').write_text(json.dumps(summary))
            self.assertEqual(distributed_report(root),summary)
            ui = ResearchMixin()
            ui.result_dir = root
            ui.cancel_requested = False
            ui.preview_button,ui.status,ui.root = Mock(),Mock(),Mock()
            ui.finish_research('research-distributed-depth',0)
            ui.preview_button.configure.assert_called_with(state='normal')
            self.assertIn('123',ui.status.set.call_args.args[0])
            summary['job_id']='another'
            (root/'coordinator.json').write_text(json.dumps(summary))
            with patch('research_ui.messagebox.showerror'):
                ui.finish_research('research-distributed-depth',0)
            ui.preview_button.configure.assert_called_with(state='disabled')


    def test_busy_commands_do_not_open_dialogs(self):
        ui = ResearchMixin()
        ui.process = object()
        with patch('research_ui.filedialog.askopenfilename') as dialog:
            ui.import_video(); ui.import_android_scan(); ui.merge_scans(); ui.cleanup_scan()
            dialog.assert_not_called()


if __name__ == '__main__':
    unittest.main()
