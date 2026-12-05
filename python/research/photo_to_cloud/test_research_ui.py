"""Headless tests of the new GUI's command and completion routing."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from research_ui import ResearchMixin, android_cloud, research_cloud, research_command


class ResearchUiTests(unittest.TestCase):
    def test_worker_command(self):
        with patch('research_ui.sys.executable', 'program.exe'), patch('research_ui.sys.frozen', True, create=True):
            self.assertEqual(research_command('clean', ['a b.ply', 'new dir']),
                             ['program.exe', '--research-worker', 'clean', 'a b.ply', 'new dir'])
        with patch('research_ui.sys.frozen', False, create=True):
            command = research_command('video', ['clip.mp4', 'result'])
            self.assertEqual(Path(command[2]).name, 'research_worker.py')
            self.assertEqual(command[3:], ['video', 'clip.mp4', 'result'])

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

    def test_busy_commands_do_not_open_dialogs(self):
        ui = ResearchMixin()
        ui.process = object()
        with patch('research_ui.filedialog.askopenfilename') as dialog:
            ui.import_video(); ui.import_android_scan(); ui.merge_scans(); ui.cleanup_scan()
            dialog.assert_not_called()


if __name__ == '__main__':
    unittest.main()
