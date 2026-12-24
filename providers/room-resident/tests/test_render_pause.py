import json,tempfile,unittest
from pathlib import Path
from mflux_jobs import Jobs,atomic_json,local_image_work_pending
from studio import owner_render_paused

class RenderPause(unittest.TestCase):
    def test_explicit_pause_releases_when_same_training_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp);gallery=data/"Gallery";gallery.mkdir()
            marker=gallery/".owner-render-pause.json"
            trainer=Jobs(data);key="a"*32;job=trainer.jobs/key;job.mkdir()
            def state(status,**extra):
                atomic_json(job/"manifest.json",dict(id=key,status=status,**extra))
            self.assertFalse(owner_render_paused(data))
            state("running")
            atomic_json(marker,{"untilTrainingJob":key})
            self.assertTrue(owner_render_paused(data))
            state("stopped",checkpointTest="b"*32)
            self.assertTrue(owner_render_paused(data))
            state("queued")
            self.assertTrue(owner_render_paused(data))
            state("complete")
            self.assertFalse(owner_render_paused(data))
            atomic_json(marker,{})
            self.assertTrue(owner_render_paused(data))
            marker.unlink()
            self.assertFalse(owner_render_paused(data))

    def test_all_current_and_future_datasets_and_test_image_jobs_yield(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp);trainer=Jobs(data)
            self.assertFalse(owner_render_paused(data))
            train=trainer.jobs/("a"*32);train.mkdir()
            atomic_json(train/"manifest.json",{"status":"queued","kind":"train"})
            self.assertTrue(local_image_work_pending(data))
            self.assertTrue(owner_render_paused(data))
            atomic_json(train/"manifest.json",{"status":"complete","kind":"train"})
            self.assertFalse(owner_render_paused(data))
            other=trainer.jobs/("b"*32);other.mkdir()
            atomic_json(other/"manifest.json",{"status":"running","kind":"train"})
            self.assertTrue(owner_render_paused(data))
            atomic_json(other/"manifest.json",{"status":"stopped","checkpointTest":"c"*32})
            self.assertTrue(owner_render_paused(data))
            atomic_json(other/"manifest.json",{"status":"complete"})
            photo=data/"Gallery"/".mflux-transforms"/"jobs"/("c"*32);photo.mkdir(parents=True)
            for status in ("queued","waiting","running"):
                atomic_json(photo/"manifest.json",{"status":status,"kind":"transform"})
                self.assertTrue(owner_render_paused(data))
            atomic_json(photo/"manifest.json",{"status":"complete","kind":"transform"})
            self.assertFalse(local_image_work_pending(data))
            self.assertFalse(owner_render_paused(data))
