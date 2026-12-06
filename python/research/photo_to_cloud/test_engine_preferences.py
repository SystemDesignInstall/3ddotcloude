from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import engine_preferences as prefs
from research_ui import ResearchMixin


class EnginePreferenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.file = self.root/'settings.json'
        self.exe = self.root/'engine.exe'
        self.exe.write_bytes(b'test double')
        self.exe.chmod(0o700)

    def test_roundtrip_only_allowed_keys(self):
        prefs.save({'hip': self.exe, 'pdal': self.exe, 'secret': 'private'}, self.file)
        self.assertEqual(prefs.load(self.file), {'hip':str(self.exe),'pdal':str(self.exe)})
        status = prefs.inventory(prefs.load(self.file))
        self.assertTrue(status['hip']['available'])
        self.assertFalse(status['hip']['verified'])
        self.assertFalse(status['gltfpack']['configured'])
        self.exe.unlink()
        self.assertFalse(prefs.inventory(prefs.load(self.file))['hip']['available'])

    def test_corrupt_or_oversized_settings(self):
        for raw in (b'{', b'[]', b'{}', b'x'*(prefs.MAX_BYTES+1)):
            self.file.write_bytes(raw)
            self.assertEqual(prefs.load(self.file), {})

    def test_no_relative_or_script(self):
        self.assertIsNone(prefs.native_path('engine.exe'))
        script = self.root/'script.cmd'
        script.write_text('echo hi')
        script.chmod(0o700)
        self.assertIsNone(prefs.native_path(script))

    def test_picker_prefills_but_requires_explicit_selection(self):
        ui = ResearchMixin()
        ui.root = Mock()
        ui.engine_paths = {'hip':str(self.exe)}
        with patch('research_ui.filedialog.askopenfilename', return_value='') as dialog, patch('engine_preferences.save') as save:
            self.assertIsNone(ui.select_research_engine('hip', 'HIP'))
            self.assertEqual(dialog.call_args.kwargs['initialfile'], self.exe.name)
            save.assert_not_called()
        with patch('research_ui.filedialog.askopenfilename', return_value=str(self.exe)), patch('engine_preferences.save') as save:
            self.assertEqual(ui.select_research_engine('hip', 'HIP'), str(self.exe))
            save.assert_called_once_with(ui.engine_paths)

    def test_invalid_engine_never_saved(self):
        ui = ResearchMixin()
        ui.root = Mock()
        ui.engine_paths = {}
        with patch('research_ui.filedialog.askopenfilename', return_value=str(self.root/'missing.exe')), patch('research_ui.messagebox.showerror'), patch('engine_preferences.save') as save:
            self.assertIsNone(ui.select_research_engine('pdal', 'PDAL'))
            save.assert_not_called()

    def test_save_failure_does_not_block_selected_engine(self):
        ui = ResearchMixin()
        ui.root = Mock()
        ui.engine_paths = {}
        with patch('research_ui.filedialog.askopenfilename', return_value=str(self.exe)), patch('engine_preferences.save', side_effect=OSError('read only')), patch('research_ui.messagebox.showwarning'):
            self.assertEqual(ui.select_research_engine('gltfpack', 'GLB'), str(self.exe))


if __name__ == '__main__':
    unittest.main()
