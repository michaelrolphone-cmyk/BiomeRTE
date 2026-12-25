import json
import pathlib
import struct
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
import remote_cycles
from photo_transform import PhotoJobs
from mflux_jobs import atomic_json

class RentedResume(unittest.TestCase):
    def test_exact_existing_job_and_frames_survive_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs=PhotoJobs(pathlib.Path(tmp));key="a"*32;source="b"*32
            folder=jobs.jobs/key;folder.mkdir()
            original=dict(id=key,kind="transform",status="failed",transformKind="video",
                          sourceCaptureId=source,videoBackend="rented-cuda",executionBackend="local",
                          actualVideoBackend="local",remoteFramesCompleted=1,frames=3,
                          error="old failure",stopRequested=True,checkpointTarget=42,created=1)
            atomic_json(folder/"manifest.json",original)
            atomic_json(folder/"vast-lease.json",dict(state="released",id=17))
            (folder/"ray-partial").mkdir();(folder/"ray-partial/000000.png").write_bytes(b"preserved")
            (folder/"generated").mkdir()
            for i in range(3):(folder/"generated"/f"{i:06d}.png").write_bytes(bytes([i]))
            with patch.object(jobs,"ensure_worker"):
                result=jobs.resume_rented_video(key,source)
                self.assertEqual(result["status"],"queued")
                self.assertEqual(result["executionBackend"],"rented")
                self.assertEqual(result["checkpointTarget"],42)
                self.assertEqual(len(result["remoteAttempts"]),1)
                self.assertEqual(jobs.resume_rented_video(key,source),result)
            self.assertTrue((folder/"generated/000000.png").is_file())
            self.assertFalse((folder/"generated/000001.png").exists())
            self.assertTrue((folder/"remote-attempts/1/generated/000001.png").is_file())
            self.assertEqual((folder/"ray-partial/000000.png").read_bytes(),b"preserved")

    def test_rgb_partial_receipt_replays_exact_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);folder=root/"ray-packets";folder.mkdir()
            plan=dict(frames=3,selectStart=0,selectFrames=3,controlData=None,width=8,height=8)
            remote_cycles.save_json(folder/"plan.json",plan)
            for i in range(3):
                body=json.dumps({"index":i}).encode()
                (folder/f"{i}.bin").write_bytes(struct.pack("<I",len(body))+body)
            remote_cycles.save_json(folder/"frozen.json",dict(planDigest=remote_cycles.object_digest(plan),
                recordingDigest="frozen fixture",packets=[remote_cycles.packet_record(folder/f"{i}.bin",i) for i in range(3)]))
            partial=root/"ray-partial";partial.mkdir()
            for i in range(2):Image.new("RGB",(8,8),(i,20,30)).save(partial/f"{i:06d}.png")
            entries=remote_cycles.partial_bundle_entries(root,dict(rayWidth=8,rayHeight=8))
            self.assertEqual(len(entries),3)
            import shutil
            for src,name in entries:shutil.copyfile(src,root/name)
            self.assertEqual(remote_cycles.verify_ray_resume(folder,plan),2)
            (folder/"000001.png").write_bytes(b"bad")
            with self.assertRaises(ValueError):remote_cycles.verify_ray_resume(folder,plan)

if __name__=="__main__":unittest.main()
