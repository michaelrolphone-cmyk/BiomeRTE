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

    def test_priority_frame_yield_preserves_output(self):
        import sys
        from mflux_jobs import run_child,ModelSlotYield
        fake=SimpleNamespace(ModelRuntime=lambda:SimpleNamespace(state=lambda:[{"phase":"queued","kind":"llm","priority":1}]))
        with tempfile.TemporaryDirectory() as tmp:
            folder=pathlib.Path(tmp)
            jobs=SimpleNamespace(read=lambda _: {"stopRequested":False})
            command=[sys.executable,"-c","import pathlib,time; p=pathlib.Path('.'); (p/'frame.png').write_bytes(b'preserved');\nwhile not (p/'yield-model-slot').exists(): time.sleep(.05)\nraise SystemExit(75)"]
            with patch.dict(sys.modules,{"model_runtime":fake}):
                with self.assertRaises(ModelSlotYield):run_child(jobs,{"id":"a"*32},command,folder,yield_for_vision=True)
            self.assertEqual((folder/"frame.png").read_bytes(),b"preserved")
            self.assertFalse((folder/"yield-model-slot").exists())


if __name__=="__main__":unittest.main()
