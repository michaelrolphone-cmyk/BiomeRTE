import pathlib
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from photo_transform import PhotoJobs
from mflux_jobs import atomic_json
import remote_video

class ComparisonCaption(unittest.TestCase):
    def test_explicit_same_recording_covered_interval_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs=PhotoJobs(pathlib.Path(tmp));src="c"*32;ref="a"*32;dst="b"*32
            for key,frames,variant in ((ref,96,"rendered"),(dst,24,"raw")):
                root=jobs.jobs/key;root.mkdir()
                (root/"recording.json").write_bytes(b"same immutable source")
                row=dict(id=key,kind="transform",status="running",sourceCaptureId=src,
                    transformKind="video",sourceVariant=variant,startFrame=0,frames=frames,fps=24,
                    promptText="base",scenePrompt="describe",rayTraceFirst=variant=="raw",trigger="test",includeTrigger=True)
                if key==ref:row["sceneDescription"]="A shared neutral scene description."
                atomic_json(root/"manifest.json",row)
            result=jobs.use_comparison_caption(dst,ref)
            self.assertEqual(result["sceneDescriptionReference"],ref)
            self.assertEqual(result["sceneDescriptionCoverage"],{"startFrame":0,"frames":96})
            self.assertIn("A shared neutral scene description.",result["prompt"])
            self.assertEqual(jobs.use_comparison_caption(dst,ref),result)
            self.assertEqual(jobs.read(ref)["sceneDescription"],"A shared neutral scene description.")
            # A different recording cannot borrow the caption.
            (jobs.jobs/dst/"recording.json").write_bytes(b"other recording")
            with self.assertRaises(ValueError):jobs.use_comparison_caption(dst,ref)

    def test_resource_check_distinguishes_actual_image_admission(self):
        import sys
        fake=SimpleNamespace(ModelRuntime=lambda:SimpleNamespace(state=lambda:[{"phase":"queued","kind":"image"},{"phase":"running","kind":"llm"}]))
        with patch.dict(sys.modules,{"model_runtime":fake}):self.assertFalse(remote_video.caption_resource_busy())
        fake=SimpleNamespace(ModelRuntime=lambda:SimpleNamespace(state=lambda:[{"phase":"running","kind":"image"}]))
        with patch.dict(sys.modules,{"model_runtime":fake}):self.assertTrue(remote_video.caption_resource_busy())

if __name__=="__main__":unittest.main()
