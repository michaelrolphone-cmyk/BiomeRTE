import json,tempfile,unittest
from pathlib import Path
from mflux_jobs import Jobs,atomic_json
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
