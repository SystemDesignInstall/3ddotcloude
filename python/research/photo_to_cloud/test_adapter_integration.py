"""UI/worker contract for optional adapters; native binaries tested separately."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from research_ui import ResearchMixin
from research_worker import main, run_visual_export


class ExportIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root/'input.glb'
        self.source.write_bytes(b'original')
        self.engine = self.root/'gltfpack.exe'
        self.output = self.root/'result'

    def fake_export(self, source, output, engine, **kwargs):
        self.assertEqual(source, self.source.resolve())
        output.write_bytes(b'derivative')
        return {'backend':'meshoptimizer/gltfpack'}

    def test_artifact_and_report_published(self):
        with patch('gltfpack_export.optimize', side_effect=self.fake_export):
            report = run_visual_export('optimize-glb', self.source, self.output, self.engine)
        self.assertEqual(report['backend'], 'meshoptimizer/gltfpack')
        self.assertEqual((self.output/'visual.glb').read_bytes(), b'derivative')
        self.assertTrue((self.output/'report.json').is_file())
        self.assertEqual(self.source.read_bytes(), b'original')

    def test_cancel_after_engine_no_partial_publication(self):
        marker = self.root/'cancel'
        def cancel(*args, **kwargs):
            result = self.fake_export(*args, **kwargs)
            marker.touch()
            return result
        with patch('gltfpack_export.optimize', side_effect=cancel):
            code = main(['optimize-glb', str(self.source), str(self.output), str(self.engine),
                         '--cancel-file', str(marker)])
        self.assertEqual(code, 130)
        self.assertFalse(self.output.exists())

    def test_pdal_dispatch(self):
        source = self.root/'input.las'
        source.touch()
        def fake(source, output, engine, **kwargs):
            self.assertEqual(kwargs['threads'], 16)
            output.write_bytes(b'copc test double')
            return {'backend':'PDAL writers.copc'}
        with patch('pdal_copc_export.export_copc', side_effect=fake):
            self.assertEqual(main(['export-copc', str(source), str(self.output), str(self.engine),
                                   '--threads','16']), 0)
        self.assertTrue((self.output/'cloud.copc.laz').is_file())

    def test_glb_dialog(self):
        ui = ResearchMixin()
        ui.process = None
        ui.installing = ui.detecting_hardware = False
        ui.root = Mock()
        ui.research_destination = Mock(return_value=self.output)
        ui.start_research = Mock()
        with patch('research_ui.filedialog.askopenfilename', return_value=str(self.source)), patch.object(ui, 'select_research_engine', return_value=str(self.engine)), patch('research_ui.simpledialog.askinteger', return_value=50):
            ui.optimize_glb()
        ui.start_research.assert_called_once_with('optimize-glb', self.output,
            [str(self.source),self.output,str(self.engine),'--ratio',.5])

    def test_frozen_open3d_explains_optional_dependency(self):
        ui = ResearchMixin()
        ui.process = None
        ui.installing = ui.detecting_hardware = False
        ui.root = Mock()
        with patch('research_ui.sys.frozen', True, create=True), patch('research_ui.messagebox.showinfo') as info, patch.object(ui, 'select_research_engine', return_value=None) as dialog:
            ui.statistical_cleanup_scan()
        info.assert_called_once()
        dialog.assert_called_once()


if __name__ == '__main__':
    unittest.main()
