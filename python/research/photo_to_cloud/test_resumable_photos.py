"""Exercise photo checkpoint persistence; native calibration and fusion are mocked."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from portable_dense import create_job
from resumable_photos import coordinate_resumable_photos


class ResumablePhotoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.photos = self.root/"photos"
        self.photos.mkdir()
        for name in ("a.jpg","b.jpg","c.jpg"):
            (self.photos/name).write_bytes(name.encode())
        self.checkpoint = self.root/"checkpoint"
        self.calls = 0
        self.fail = False
        for name,kwargs in [
            ("prepare_photo_job",{"side_effect":self.prepare}),
            ("coordinate_resumable",{"side_effect":self.coordinate}),
            ("verify_result",{"return_value":{}})]:
            p = patch("resumable_photos."+name,**kwargs)
            p.start()
            self.addCleanup(p.stop)

    def prepare(self,images,out,threads,quality,cancel):
        self.calls += 1
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            ws = Path(tmp)
            (ws/"images").mkdir()
            (ws/"sparse").mkdir()
            for photo in images.glob("*.jpg"):
                (ws/"images"/photo.name).write_bytes(photo.read_bytes())
            for name in ("images.bin","cameras.bin","points3D.bin"):
                (ws/"sparse"/name).write_bytes(name.encode())
            report = create_job(ws,out,quality)
        (out/"calibration-report.json").write_text("{}")
        (out/"camera_centers.csv").write_text("x,y,z")
        return report

    def coordinate(self,job,out,engine,nodes,threads,batch,checkpoint,cancel):
        self.assertEqual(job,self.checkpoint/"prepared/job")
        self.assertEqual(checkpoint,self.checkpoint/"depth")
        if self.fail:
            raise ValueError("synthetic depth failure")
        out.mkdir()
        return {"job_id":"test","point_count":20}

    def run_photo(self,name="result",quality="fast"):
        return coordinate_resumable_photos(self.photos,self.root/name,self.root,[],2,1,quality,self.checkpoint)

    def test_depth_failure_keeps_calibration(self):
        self.fail = True
        with self.assertRaisesRegex(ValueError,"depth failure"):
            self.run_photo()
        self.assertTrue((self.checkpoint/"prepared/source.json").is_file())
        self.assertFalse((self.root/"result").exists())
        self.assertFalse((self.checkpoint/".photo-coordinator-lock").exists())
        self.fail = False
        result = self.run_photo()
        self.assertTrue(result["calibration_reused"])
        self.assertEqual(self.calls,1)
        self.assertTrue((self.root/"result/calibration-report.json").is_file())
        self.assertTrue((self.root/"result/camera_centers.csv").is_file())

    def test_source_change_and_quality_change_rejected(self):
        self.run_photo()
        with self.assertRaisesRegex(ValueError,"changed"):
            self.run_photo("quality","detail")
        (self.photos/"a.jpg").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"changed"):
            self.run_photo("changed")
        self.assertEqual(self.calls,1)
        self.assertFalse((self.root/"changed").exists())

    def test_source_change_during_preparation_not_published(self):
        def changed(*args):
            result = self.prepare(*args)
            (self.photos/"a.jpg").write_bytes(b"changed")
            return result
        with patch("resumable_photos.prepare_photo_job",side_effect=changed):
            with self.assertRaisesRegex(ValueError,"changed during preparation"):
                self.run_photo()
        self.assertFalse((self.checkpoint/"prepared").exists())

    def test_diagnostics_corruption_rejected(self):
        self.run_photo()
        (self.checkpoint/"prepared/job/camera_centers.csv").write_text("damaged")
        with self.assertRaisesRegex(ValueError,"changed"):
            self.run_photo("retry")
        self.assertEqual(self.calls,1)

    def test_overlapping_checkpoint_rejected(self):
        with self.assertRaisesRegex(ValueError,"separate"):
            coordinate_resumable_photos(self.photos,self.root/"result",self.root,[],2,1,"fast",
                                        self.photos/"checkpoint")
        self.assertEqual(self.calls,0)


if __name__ == "__main__":
    unittest.main()
