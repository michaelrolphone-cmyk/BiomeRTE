import hashlib,json,sys,tarfile,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,call,patch

from PIL import Image
import native_video_test as native
import remote_video as remote

POLICY="balanced-v1"


def attention_units(windows):
    # At fixed resolution VACE has one temporal latent per four new frames,
    # plus one for the first frame and one for the independent reference.
    return sum(((padded-1)//4+2)**2 for *_,padded in windows)


class BalancedWindows(unittest.TestCase):
    def test_every_duration_through_thirty_seconds(self):
        self.assertEqual(list(native.clip_windows(0,POLICY)),[])
        with self.assertRaisesRegex(ValueError,"window policy"):
            native.keyframe_indices(96,"unknown")
        for count in range(1,721):
            with self.subTest(count=count):
                # The pre-policy worker advanced by 80 and padded its last call.
                legacy=[]
                for start in range(0,max(1,count-1),80):
                    end=min(count,start+81)
                    legacy.append((start,end,int(start>0),1+4*((end-start+2)//4)))
                self.assertEqual(list(native.clip_windows(count)),legacy)
                windows=list(native.clip_windows(count,POLICY))
                self.assertEqual(len(windows),len(legacy))
                self.assertEqual([i for s,e,skip,p in windows for i in range(s+skip,e)],list(range(count)))
                self.assertEqual(native.keyframe_indices(count,POLICY),sorted({0,*(e-1 for _,e,_,_ in windows)}))
                for i,(start,end,skip,padded) in enumerate(windows):
                    self.assertEqual((start,skip),(windows[i-1][1]-1,1) if i else (0,0))
                    self.assertTrue(min(count,2)<=end-start<=padded<=81)
                    self.assertEqual(padded%4,1)
                    self.assertLessEqual(padded-(end-start),3 if end==count else 0)
                sizes=[p for *_,p in windows]
                self.assertLessEqual(max(sizes)-min(sizes),4)
                self.assertEqual(sum(sizes),sum(p for *_,p in legacy))
                self.assertLessEqual(attention_units(windows),attention_units(legacy))

    def test_default_clip_and_legacy_boundaries(self):
        self.assertEqual(list(native.clip_windows(96,POLICY)),[(0,49,0,49),(48,96,1,49)])
        self.assertEqual(native.keyframe_indices(96,POLICY),[0,48,95])
        self.assertEqual(native.keyframe_indices(96),[0,80,95])
        self.assertEqual(attention_units(native.clip_windows(96)),520)
        self.assertEqual(attention_units(native.clip_windows(96,POLICY)),392)
        self.assertEqual(list(native.clip_windows(82,POLICY)),[(0,45,0,45),(44,82,1,41)])
        self.assertEqual(native.keyframe_window_offsets(44,82,41),{0:44,37:81,38:81,39:81,40:81})

    def fixture(self,root,policy):
        source=root/"motion-source"
        source.mkdir()
        (root/"keyframes").mkdir()
        meta=dict(sourceCaptureId="recording",startFrame=7,fps=24)
        motion=dict(meta,kind="depth",resolution=[16,16],frames=[])
        keys=dict(meta,frameCount=96,configuration={"resolution":[16,16]},keyframes=[])
        job=dict(meta,frames=96,width=16,height=16,seed=1,promptText="fixture",videoBackend="rented-wan",
                 productionVideo=True,appearanceKeyframes=True,referenceMotion="depth",
                 motionReceipt=motion,keyframeReceipt=keys)
        if policy is not None:
            job["wanWindowPolicy"]=keys["wanWindowPolicy"]=policy
        for i in range(96):
            src=source/f"{i:06d}.png"
            Image.new("L",(16,16),i).save(src)
            row=dict(index=i,sourceFrame=7+i,sha256=hashlib.sha256(src.read_bytes()).hexdigest())
            motion["frames"].append(row)
            if i in native.keyframe_indices(96,policy):
                dest=root/"reference.png" if not i else root/"keyframes"/src.name
                Image.new("RGB",(16,16),(255,i,0)).save(dest)
                key=dict(row,sourceImageSha256=row["sha256"],sha256=hashlib.sha256(dest.read_bytes()).hexdigest())
                keys["keyframes"].append(key)
                if not i:job["referenceReceipt"]=dict(key,resolution=[16,16])
        for record in (motion,keys):
            record["digest"]=native.motion_digest(record)
        return job

    def test_bundle_inference_masks_and_receipts(self):
        for policy,boundary in ((None,80),(POLICY,48)):
            with self.subTest(policy=policy),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                job=self.fixture(root,policy)
                archive=root/"input.tar"
                remote.build_bundle(root,job,None,archive,lambda:None)
                worker=root/"worker"
                with tarfile.open(archive) as bundle:
                    bundle.extractall(worker,filter="data")
                manifest=json.loads((worker/"manifest.json").read_text())
                self.assertEqual(manifest,dict(job,importedLoras=[]))
                # Exercise the real worker with a CPU-only stand-in for the model.
                diffusers=Mock()
                pipe=diffusers.WanVACEPipeline.from_pretrained.return_value
                pipe.side_effect=lambda **kw:SimpleNamespace(frames=[kw["video"]])
                torch=Mock()
                torch.cuda.mem_get_info.return_value=(32<<30,48<<30)
                torch.nn.Module=FakeModule
                pipe.components={"transformer":FakeModule()}
                modules={"torch":torch,"diffusers":diffusers,"diffusers.schedulers.scheduling_unipc_multistep":Mock()}
                with patch.dict(sys.modules,modules),patch.object(native,"native_shape",return_value=(16,16)),patch("builtins.print"):
                    native.main(worker)
                    proof=json.loads((worker/"reference-inference-receipt.json").read_text())
                    self.assertTrue(native.verified_keyframe_proof(root,job,proof))
                    self.assertEqual("wanWindowPolicy" in proof,policy is not None)
                    mode="cuda-resident" if policy else "cpu-offload"
                    self.assertEqual(proof["wanMemoryMode"],mode)
                    self.assertFalse(proof["wanOomFallback"])
                    self.assertEqual([row["wanMemoryMode"] for row in proof["windows"]],[mode,mode])
                    self.assertEqual(proof["numInferenceSteps"],30)
                    self.assertEqual(remote.verified_reference_windows(job,proof),list(native.clip_windows(96,policy)))
                    wrong_start=dict(proof["windows"][1],start=boundary+1)
                    with self.assertRaisesRegex(ValueError,"conditioning receipt"):
                        remote.verified_reference_windows(job,dict(proof,windows=[proof["windows"][0],wrong_start]))
                    if policy:
                        with self.assertRaisesRegex(ValueError,"inference settings"):
                            remote.verified_reference_windows(job,dict(proof,numInferenceSteps=20))
                        with self.assertRaisesRegex(ValueError,"conditioning receipt"):
                            remote.verified_reference_windows(job,dict(proof,wanWindowPolicy=None))
                    self.assertEqual(pipe.call_count,2)
                    for call,(s,e,_,p) in zip(pipe.call_args_list,native.clip_windows(96,policy)):
                        self.assertEqual(call.kwargs["num_frames"],p)
                        self.assertEqual(call.kwargs["num_inference_steps"],30)
                        self.assertEqual(call.kwargs["guidance_scale"],5.)
                        self.assertEqual(call.kwargs["conditioning_scale"],1.)
                        for offset,mask in enumerate(call.kwargs["mask"]):
                            anchor=offset==0 or offset>=e-s-1
                            self.assertEqual(mask.getextrema(),(0,0) if anchor else (255,255))
                            if anchor:
                                pixels=call.kwargs["video"][offset].getpixel((0,0))
                                self.assertEqual(pixels,(255,s if offset==0 else e-1,0))
                    self.assertEqual(len(list((worker/"generated").glob("*.png"))),96)
                    with Image.open(worker/"generated"/f"{boundary:06d}.png") as image:
                        self.assertEqual(image.getpixel((0,0)),(255,boundary,0))
                    with self.assertRaisesRegex(ValueError,"window policy"):
                        native.verified_keyframe_proof(root,job,dict(proof,wanWindowPolicy=None if policy else POLICY))
                    proof["windows"][-1]["keyframeAnchors"][-1]["mask"]=[255,255]
                    with self.assertRaisesRegex(ValueError,"mask"):
                        native.verified_keyframe_proof(root,job,proof)
                # Even a rehashed receipt cannot silently change the pinned policy.
                keys=job["keyframeReceipt"]
                keys["wanWindowPolicy"]=None if policy else POLICY
                keys["digest"]=native.motion_digest(keys)
                with self.assertRaisesRegex(ValueError,"keyframe receipt"):
                    native.verified_keyframes(root,job)


class FakeModule:
    # A 10 GiB parameter and 1 GiB buffer, with no actual allocations.
    def parameters(self):
        return [SimpleNamespace(numel=lambda:5<<30,element_size=lambda:2)]

    def buffers(self):
        return [SimpleNamespace(numel=lambda:1<<28,element_size=lambda:4)]


class WanResidency(unittest.TestCase):
    def setUp(self):
        self.torch=Mock()
        self.torch.cuda.mem_get_info.return_value=(32<<30,48<<30)
        self.torch.cuda.OutOfMemoryError=MemoryError
        self.torch.nn.Module=FakeModule
        self.torch.Generator.side_effect=lambda **kwargs:Mock()
        self.pipe=Mock(components={"weights":FakeModule(),"tokenizer":object()})
        self.offloaded=Mock()
        self.load=Mock(side_effect=[self.pipe,self.offloaded])

    def runner(self,allow=True):
        return native.WanRunner(self.torch,self.load,(480,848),allow)

    def test_accounts_for_buffers_and_uses_free_memory(self):
        self.torch.cuda.mem_get_info.return_value=(22<<30,48<<30)
        self.assertFalse(native.can_reside(self.torch,self.pipe,(480,848)))
        self.torch.cuda.mem_get_info.return_value=(23<<30,48<<30)
        self.assertTrue(native.can_reside(self.torch,self.pipe,(480,848)))
        self.assertFalse(native.can_reside(self.torch,self.pipe,(480,1728)))
        self.torch.cuda.mem_get_info.side_effect=RuntimeError("probe unavailable")
        self.assertEqual(self.runner().mode,"cpu-offload")
        self.pipe.to.assert_not_called()
        self.pipe.enable_model_cpu_offload.assert_called_once_with()

    def test_legacy_avoids_residency_probe(self):
        self.assertEqual(self.runner(False).mode,"cpu-offload")
        self.torch.cuda.mem_get_info.assert_not_called()
        self.pipe.enable_model_cpu_offload.assert_called_once_with()

    def test_transfer_oom_reloads_cached_weights_once(self):
        self.pipe.to.side_effect=MemoryError()
        runner=self.runner()
        self.assertTrue(runner.oom_fallback)
        self.assertEqual(runner.mode,"cpu-offload")
        self.assertEqual(self.load.call_args_list,[call(),call(local_files_only=True)])
        self.torch.cuda.empty_cache.assert_called_once_with()
        self.offloaded.enable_model_cpu_offload.assert_called_once_with()
        self.offloaded.side_effect=MemoryError()
        with self.assertRaises(MemoryError):runner(7)
        self.assertEqual(self.load.call_count,2)

    def test_mid_clip_oom_retries_only_current_window_with_fresh_seed(self):
        self.pipe.side_effect=["first",MemoryError()]
        self.offloaded.side_effect=["second","third"]
        runner=self.runner()
        self.pipe.to.assert_called_once_with("cuda")
        self.pipe.enable_model_cpu_offload.assert_not_called()
        self.assertEqual(runner(7,video="a"),"first")
        self.assertEqual(runner.mode,"cuda-resident")
        self.assertEqual(runner(7,video="b"),"second")
        self.assertEqual(runner(7,video="c"),"third")
        self.assertEqual(runner.mode,"cpu-offload")
        self.assertTrue(runner.oom_fallback)
        self.assertEqual([c.kwargs["video"] for c in self.pipe.call_args_list],["a","b"])
        self.assertEqual([c.kwargs["video"] for c in self.offloaded.call_args_list],["b","c"])
        self.assertIsNot(self.pipe.call_args.kwargs["generator"],self.offloaded.call_args_list[0].kwargs["generator"])
        self.assertEqual(self.torch.Generator.call_count,4)
        self.torch.cuda.empty_cache.assert_called_once_with()

    def test_unrelated_errors_propagate(self):
        self.pipe.side_effect=RuntimeError("invalid conditioning")
        with self.assertRaisesRegex(RuntimeError,"invalid conditioning"):
            self.runner()(7)
        self.assertEqual(self.load.call_count,1)
