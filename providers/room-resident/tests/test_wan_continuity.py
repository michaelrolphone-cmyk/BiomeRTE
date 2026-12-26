"""Exercise the actual native call boundary and local verifier without CUDA."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
import zipfile

from PIL import Image

import native_video_test as wan
import remote_video as remote

POLICY=wan.CONTINUITY_WINDOW_POLICY


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ContinuityWindows(unittest.TestCase):
    def test_duration_and_history_indices(self):
        self.assertEqual(list(wan.clip_windows(96,POLICY)),[(0,49,0,49),(44,96,5,53)])
        self.assertEqual(wan.keyframe_indices(96,POLICY),[0,48,95])
        self.assertEqual(list(wan.clip_windows(0,POLICY)),[])
        for n in range(1,721):
            with self.subTest(n=n):
                windows=list(wan.clip_windows(n,POLICY))
                # First window can produce 81 samples and later windows 76.
                self.assertEqual(len(windows),1+max(0,(n-81+75)//76))
                selected=wan.keyframe_indices(n,POLICY)
                self.assertEqual(selected,sorted({0,*(b-1 for _,b,_,_ in windows)}))
                self.assertEqual([i for a,b,skip,_ in windows for i in range(a+skip,b)],list(range(n)))
                sizes=[p for *_,p in windows]
                self.assertLessEqual(max(sizes)-min(sizes),4)
                for i,(a,b,skip,p) in enumerate(windows):
                    self.assertLessEqual(p,81)
                    self.assertEqual(p%4,1)
                    self.assertTrue(0<=p-(b-a)<=(3 if b==n else 0))
                    self.assertEqual((a,skip),(windows[i-1][1]-5,5) if i else (0,0))
                    offsets=wan.keyframe_window_offsets(a,b,p,skip=skip,indices=selected)
                    self.assertEqual(offsets[4 if i else 0],windows[i-1][1]-1 if i else 0)
                    self.assertEqual(offsets[p-1],b-1)
                    if i:self.assertTrue(set(range(4)).isdisjoint(offsets))

    def test_adaptive_indices_preserve_every_boundary(self):
        indices=[0,12,47,48,59,95]
        self.assertEqual(wan.validate_ray_keyframes(96,POLICY,indices),indices)
        for invalid in (None,[],[0,12,95],[0,48,48,95],[0,48,96],[0,48,95,70],[False,48,95],[0,48.,95]):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                wan.validate_ray_keyframes(96,POLICY,invalid)
        with self.assertRaises(ValueError):
            wan.validate_ray_keyframes(96,wan.BALANCED_WINDOW_POLICY,indices)


class WindowHistory(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=root=Path(tmp.name)
        source=root/"motion-source";source.mkdir()
        keys=root/"keyframes";keys.mkdir()
        shared=dict(sourceCaptureId="synthetic",startFrame=0,fps=24)
        motion=dict(shared,kind="depth",resolution=[16,24],frames=[])
        config=dict(resolution=[16,24],seed=42)
        kf=dict(shared,frameCount=96,configuration=config,keyframes=[],wanWindowPolicy=POLICY,identityIndex=21)
        selection=[0,21,46,48,69,95]
        motion.update(wanWindowPolicy=POLICY,rayKeyframes=selection)
        self.job=job=dict(shared,id="test",frames=96,width=16,height=24,seed=42,promptText="fixture",
                          videoBackend="rented-wan",productionVideo=True,appearanceKeyframes=True,
                          referenceMotion="depth",motionReceipt=motion,keyframeReceipt=kf,
                          wanWindowPolicy=POLICY,rayKeyframes=selection)
        for i in range(96):
            f=source/f"{i:06d}.png"
            Image.new("L",(16,24),i).save(f)
            motion["frames"].append(dict(index=i,sourceFrame=i,sha256=sha(f)))
            if i in selection:
                dest=root/"reference.png" if i==21 else keys/f.name
                Image.new("RGB",(16,24),(100,i,0)).save(dest)
                row=dict(index=i,sourceFrame=i,sourceImageSha256=sha(f),sha256=sha(dest))
                kf["keyframes"].append(row)
                if i==21:job["referenceReceipt"]=dict(config,**row)
        for receipt in (motion,kf):receipt["digest"]=wan.motion_digest(receipt)
        self.worker=root/"worker"
        self.calls=[]

    def run_inference(self):
        archive=self.root/"upload.tar"
        remote.build_bundle(self.root,self.job,None,archive,lambda:None)
        with tarfile.open(archive) as bundle:
            self.assertIn("keyframes/000000.png",bundle.getnames())
            self.assertNotIn("keyframes/000021.png",bundle.getnames())
            bundle.extractall(self.worker,filter="data")
        def generate(**kwargs):
            self.calls.append(kwargs)
            # Outputs deliberately differ from inputs, including the second
            # call's version of the shared boundary. Only one may be published.
            frames=[Image.new("RGB",(12,16),(200,len(self.calls),i)) for i in range(kwargs["num_frames"])]
            return SimpleNamespace(frames=[frames])
        diffusers=Mock()
        diffusers.WanVACEPipeline.from_pretrained.return_value.side_effect=generate
        torch=Mock()
        torch.cuda.mem_get_info.return_value=(0,0)
        modules={"torch":torch,"diffusers":diffusers,"diffusers.schedulers.scheduling_unipc_multistep":Mock()}
        stack=patch.object(wan,"native_shape",return_value=(12,16));stack.start()
        self.addCleanup(stack.stop)
        with patch.dict(sys.modules,modules),patch("builtins.print"):
            wan.main(self.worker)
        (self.worker/"generated").rename(self.root/"native-remote-frames")
        return json.loads((self.worker/"reference-inference-receipt.json").read_text())

    def test_history_identity_motion_and_published_pixels(self):
        proof=self.run_inference()
        self.assertTrue(remote.verify_reference_proof(self.root,self.job,proof))
        self.assertEqual(proof["identityIndex"],21)
        self.assertEqual(len(self.calls),2)
        for k,call in enumerate(self.calls):
            self.assertEqual(call["reference_images"][0].getpixel((0,0)),(100,21,0))
            self.assertEqual(call["num_frames"],[49,53][k])
            self.assertEqual(call["num_inference_steps"],30)
            for j,(image,mask) in enumerate(zip(call["video"],call["mask"])):
                i=min((44 if k else 0)+j,95)
                if k and j<4:
                    expected=(200,1,i) # includes adaptive index 46, already generated
                elif i in self.job["rayKeyframes"]:
                    expected=(100,i,0)
                else:expected=(i,i,i)
                self.assertEqual(image.getpixel((0,0)),expected)
                self.assertEqual(mask.getextrema(),(255,255) if expected==(i,i,i) else (0,0))
        published=self.root/"native-remote-frames"
        self.assertEqual(len(list(published.glob("*.png"))),96)
        for i in range(96):
            with Image.open(published/f"{i:06d}.png") as im:
                self.assertEqual(im.getpixel((0,0)),(200,1,i) if i<=48 else (200,2,i-44))

    def test_proof_rejects_wrong_context_and_adaptive_anchor(self):
        proof=self.run_inference()
        for field,value in (("pixelsSha256","0"*64),("offset",1),("mask",[255,255]),("sourceIndex",47)):
            wrong=copy.deepcopy(proof)
            wrong["windows"][1]["historyAnchors"][0][field]=value
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"history"):
                remote.verify_reference_proof(self.root,self.job,wrong)
        for path in ("skip","keyframeAnchors","referencePixelsSha256","otherMasksWhite"):
            wrong=copy.deepcopy(proof)
            del wrong["windows"][1][path]
            with self.subTest(path=path),self.assertRaises(ValueError):
                remote.verify_reference_proof(self.root,self.job,wrong)
        wrong=copy.deepcopy(proof)
        wrong["windows"][0]["generatedHistory"][0]["pixelsSha256"]="7"*64
        with self.assertRaisesRegex(ValueError,"history"):
            remote.verify_reference_proof(self.root,self.job,wrong)
        with self.assertRaisesRegex(ValueError,"identity"):
            remote.verify_reference_proof(self.root,self.job,dict(proof,identityIndex=0))
        (self.root/"native-remote-frames"/"000044.png").write_bytes(b"stale frame")
        with self.assertRaisesRegex(ValueError,"history"):
            remote.verify_reference_proof(self.root,self.job,proof)

    def test_input_receipt_tampering_fails_before_inference(self):
        for idx in (0,20,95):
            wrong=copy.deepcopy(self.job)
            keys=wrong["keyframeReceipt"]
            keys["identityIndex"]=idx;keys["digest"]=wan.motion_digest(keys)
            with self.assertRaisesRegex(ValueError,"Identity"):
                wan.verified_keyframes(self.root,wrong)
        wrong=dict(self.job,rayKeyframes=[0,21,48,95])
        with self.assertRaisesRegex(ValueError,"keyframe receipt"):wan.verified_keyframes(self.root,wrong)
        (self.root/"keyframes"/"000000.png").unlink()
        with self.assertRaisesRegex(ValueError,"missing"):wan.verified_keyframes(self.root,self.job)

    def test_archived_depth_binds_scheduler_and_adaptive_indices(self):
        job=dict(self.job,sourceWidth=16,sourceHeight=24)
        del job["motionReceipt"]
        source=self.root/"motion-source"
        meta=dict(width=16,height=24,frames=96,fps=24,sourceCaptureId="synthetic",
                  wanWindowPolicy=POLICY,rayKeyframes=[dict(index=i) for i in job["rayKeyframes"]])
        with zipfile.ZipFile(self.root/"original.controls.zip","w") as z:
            z.writestr("manifest.json",json.dumps(meta))
            for i in range(96):
                z.writestr(f"pose/{i:06d}.json",json.dumps(dict(frame=i,width=16,height=24)))
                z.write(source/f"{i:06d}.png",f"depth/{i:06d}.png")
        jobs=SimpleNamespace(folder=lambda key:self.root,change=lambda key,**fields:dict(job,**fields))
        altered=[0,21,48,69,95]
        with self.assertRaisesRegex(ValueError,"timeline"):
            remote.prepare_reference_motion(jobs,dict(job,rayKeyframes=altered),lambda:None)
        ready=remote.prepare_reference_motion(jobs,job,lambda:None)
        self.assertEqual(ready["motionReceipt"],self.job["motionReceipt"])
        with self.assertRaisesRegex(ValueError,"schedule"):
            remote.prepare_reference_motion(jobs,dict(ready,rayKeyframes=altered),lambda:None)


if __name__=="__main__":unittest.main()
