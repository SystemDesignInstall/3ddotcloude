from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from distributed_depth import prepare_photo_job,coordinate_photos


class PhotoPreparationTests(unittest.TestCase):
    def test_prepare_without_dense_and_keep_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = root/"photos"
            images.mkdir()
            out = root/"job"
            def sparse(source,dest,mode,threads,**kwargs):
                self.assertEqual(mode,"sparse-cpu")
                self.assertTrue(kwargs["prepare_workspace"])
                dest.mkdir()
                (dest/"dense_workspace").mkdir()
                (dest/"report.json").write_text("{}")
                (dest/"camera_centers.csv").write_text("x,y,z")
                return {"status":"succeeded","prepared_dense_workspace":"dense_workspace","dense_workspace_only":True}
            def pack(workspace,stage,quality,check):
                self.assertEqual(quality,"detail")
                stage.mkdir()
                (stage/"job.json").write_text("{}")
                return {"job_id":"j"}
            with patch("distributed_depth.reconstruct",side_effect=sparse),patch("distributed_depth.create_job",side_effect=pack):
                self.assertEqual(prepare_photo_job(images,out,4,"detail")["job_id"],"j")
            self.assertTrue((out/"calibration-report.json").is_file())
            self.assertTrue((out/"camera_centers.csv").is_file())

    def test_quality_failure_does_not_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = root/"photos"
            images.mkdir()
            with patch("distributed_depth.reconstruct",return_value={"status":"failed"}),patch("distributed_depth.create_job") as pack:
                with self.assertRaises(ValueError):
                    prepare_photo_job(images,root/"job",4)
                pack.assert_not_called()
            self.assertFalse((root/"job").exists())

    def test_preflight_before_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = root/"photos"
            images.mkdir()
            with patch("distributed_depth.engine_identity",return_value=(None,None,{})), \
                 patch("distributed_depth.probe_workers",side_effect=ValueError("incompatible")), \
                 patch("distributed_depth.prepare_photo_job") as prepare:
                with self.assertRaises(ValueError):
                    coordinate_photos(images,root/"result",root,[],4)
                prepare.assert_not_called()
            self.assertFalse((root/"result").exists())
