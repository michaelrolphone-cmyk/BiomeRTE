import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from mflux_training_runtime import EncodedCache,item_identity,policy_from,validate_policy
import vast_compute

class NativeFixture:
    @staticmethod
    def save_item(paths,data_id,prompt,image_path,width,height,clean_latents,cond):
        (paths.data/"0000000.safetensors").write_text(json.dumps([clean_latents,cond,width,height]))
        (paths.data/"0000000.json").write_text(json.dumps([prompt,str(image_path)]))
    @staticmethod
    def load_tensors(paths,data_id):
        return tuple(json.loads((paths.data/"0000000.safetensors").read_text()))

class RuntimeTests(unittest.TestCase):
    def test_cache_cross_path_and_integrity(self):
        with tempfile.TemporaryDirectory() as folder:
            d=Path(folder);a=d/"a.png";b=d/"b.png";a.write_bytes(b"neutral-frame");b.write_bytes(a.read_bytes())
            ident=item_identity(a,"sample caption",16,32)
            self.assertEqual(ident,item_identity(b,"sample caption",16,32))
            self.assertNotEqual(ident,item_identity(a,"other caption",16,32))
            self.assertNotEqual(ident,item_identity(a,"sample caption",32,16))
            cache=EncodedCache(d/"cache",{"backend":"cpu"},native=(SimpleNamespace,NativeFixture))
            self.assertIsNone(cache.load(ident))
            cache.publish(ident,[1,2],[3,4],prompt="sample caption",image_path=a)
            self.assertEqual(cache.load(item_identity(b,"sample caption",16,32)),([1,2],[3,4]))
            obj=cache.root/cache.key(ident)
            self.assertNotIn("sample caption",(obj/"receipt.json").read_text())
            self.assertFalse((obj/"0000000.json").exists())
            self.assertIsNone(EncodedCache(d/"cache",{"backend":"other"},native=(SimpleNamespace,NativeFixture)).load(ident))
            (obj/"0000000.safetensors").write_bytes(b"truncated")
            self.assertIsNone(cache.load(ident))
            cache.publish(ident,[1,2],[3,4],prompt="sample caption",image_path=a)
            self.assertEqual(cache.load(ident),([1,2],[3,4]))
    def test_policy_only_native_runtime_values(self):
        self.assertEqual(policy_from({"batch_size":1,"low_ram":True}),{"low_ram":True})
        self.assertEqual(validate_policy({"low_ram":False,"cache_limit_gb":None,"gradient_checkpointing":True}),{"low_ram":False,"cache_limit_gb":None,"gradient_checkpointing":True})
        self.assertEqual(validate_policy({"cache_limit_gb":64.5}),{"cache_limit_gb":64.5})
        self.assertEqual(validate_policy({"release_frozen_components":False}),{"release_frozen_components":False})
        with self.assertRaises(ValueError):validate_policy({"release_frozen_components":"yes"})
        for bad in ({"cache_limit_gb":0},{"low_ram":"false"},{"batch_size":2},{"max_resolution":512}):
            with self.assertRaises(ValueError):validate_policy(bad)
    def test_restart_uses_existing_lease_and_checkpoint(self):
        path="/tmp/room/job";checkpoint=path+"/output/checkpoints/0000001_checkpoint.zip"
        with patch.object(vast_compute,"run_ssh",return_value=b"restarted") as ssh:
            vast_compute.restart_training_runtime([],path,checkpoint,{"low_ram":False})
            cmd=ssh.call_args.args[1]
            self.assertIn(checkpoint,cmd);self.assertIn("--resume",cmd);self.assertIn("--cache-root",cmd)
            self.assertNotIn("bootstrap",cmd);self.assertNotIn("uv pip",cmd)
            self.assertEqual(json.loads(ssh.call_args.kwargs["data"]),{"low_ram":False})
            with self.assertRaises(ValueError):vast_compute.restart_training_runtime([],path,"/elsewhere/secret",{})
            self.assertEqual(ssh.call_count,1)


class NativeOrchestrationTests(unittest.TestCase):
    def test_receipt_subclass_does_not_modify_native_state(self):
        from mflux_checkpoint_runner import receipt_state_class
        events=[]
        class NativeState:
            def __init__(self):self.iterator=SimpleNamespace(num_iterations=7)
            def save(self,adapter,spec):
                events.append((adapter,spec));folder=Path(spec.checkpoint.output_path)/"checkpoints";folder.mkdir(exist_ok=True)
                (folder/"0000007_checkpoint.zip").write_bytes(b"native")
        original=NativeState.save
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);spec=SimpleNamespace(checkpoint=SimpleNamespace(output_path=d))
            state=receipt_state_class(NativeState,root)()
            state.save("native-adapter",spec);state.save("native-adapter",spec)
            self.assertIs(NativeState.save,original);self.assertEqual(len(events),1)
            receipt=json.loads((root/"receipts.jsonl").read_text())
            self.assertEqual(receipt["step"],7);self.assertEqual(Path(receipt["file"]).read_bytes(),b"native")
            (root/"receipts.jsonl").unlink();(root/"yield").touch()
            state=receipt_state_class(NativeState,root)()
            with self.assertRaises(SystemExit) as exc:state.save("native-adapter",spec)
            self.assertEqual(exc.exception.code,75);self.assertIs(NativeState.save,original)

    def test_explicit_runner_preserves_native_state_ownership(self):
        import sys
        import mflux_warm_start as runner
        from unittest.mock import MagicMock
        calls=[]
        adapter=MagicMock();adapter.encode_data.return_value=("latent","conditioning")
        adapter.release_text_encoder.return_value=False
        adapter_class=MagicMock(return_value=adapter)
        model_config=SimpleNamespace(model_name="Z-Turbo")
        model_class=SimpleNamespace(from_name=lambda name:model_config,z_image_turbo=lambda:model_config,z_image=lambda:SimpleNamespace(model_name="Z"))
        loop=MagicMock();loop._resolve_data_dimensions.return_value=(16,32)
        trainer=MagicMock()
        state=MagicMock()
        state_class=MagicMock(return_value=state)
        iterator,optimizer,stats=MagicMock(),MagicMock(),MagicMock()
        zipper=MagicMock();zipper.unzip.side_effect=lambda **kw:kw["loader"]("native-checkpoint-adapter")
        inject=MagicMock()
        modules={
            "mlx.core":MagicMock(),"mlx":MagicMock(),
            "mflux.models.common.config.model_config":SimpleNamespace(ModelConfig=model_class),
            "mflux.models.common.training.runner":SimpleNamespace(TrainingRunner=loop),
            "mflux.models.common.training.dataset.dataset":SimpleNamespace(Dataset=MagicMock()),
            "mflux.models.common.training.dataset.batch":SimpleNamespace(DataItem=MagicMock()),
            "mflux.models.common.training.dataset.data_cache":SimpleNamespace(TrainingDataCache=MagicMock()),
            "mflux.models.common.training.dataset.disk_backed_data":SimpleNamespace(DiskBackedData=MagicMock()),
            "mflux.models.common.training.dataset.iterator":SimpleNamespace(Iterator=iterator),
            "mflux.models.common.training.lora.target_injector":SimpleNamespace(inject_lora_targets=inject),
            "mflux.models.common.training.optimization.optimizer":SimpleNamespace(Optimizer=optimizer),
            "mflux.models.common.training.statistics.statistics":SimpleNamespace(Statistics=stats),
            "mflux.models.common.training.state.training_state":SimpleNamespace(TrainingState=state_class),
            "mflux.models.common.training.state.zip_util":SimpleNamespace(ZipUtil=zipper),
            "mflux.models.common.training.trainer":SimpleNamespace(TrainingTrainer=trainer),
            "mflux.models.z_image.training_adapter.z_image_training_adapter":SimpleNamespace(ZImageTrainingAdapter=adapter_class),
            "mflux.models.z_image.model.z_image_transformer.attention":SimpleNamespace(ZImageAttention=MagicMock()),
            "mflux.utils.exceptions":SimpleNamespace(StopTrainingException=type("StopTrainingException",(Exception,),{}))
        }
        with tempfile.TemporaryDirectory() as d,patch.dict(sys.modules,modules),patch("mflux_training_runtime.training_adapter_class",return_value=adapter_class):
            image=Path(d)/"neutral";image.write_bytes(b"fixture")
            spec=SimpleNamespace(model="Z-Turbo",model_path=None,quantize=4,cache_limit_gb=None,seed=42,low_ram=False,data_root=d,gradient_checkpointing=True,monitoring=None,
               data=[SimpleNamespace(image=image,prompt="neutral",input_image=None)],lora_layers=SimpleNamespace(state_path="adapter.safetensors",targets=["original-targets"]),checkpoint_path="native-checkpoint.zip")
            runner.train(spec,root=d,state_type=state_class)
            zipper.unzip.assert_called_once();adapter.load_lora_adapter.assert_called_once_with(path="native-checkpoint-adapter")
            inject.assert_not_called()
            iterator.from_spec.assert_called_once();optimizer.from_spec.assert_called_once_with(spec);stats.from_spec.assert_called_once_with(spec)
            self.assertIs(state_class.call_args.kwargs["iterator"],iterator.from_spec.return_value)
            self.assertIs(state_class.call_args.kwargs["optimizer"],optimizer.from_spec.return_value)
            self.assertIs(trainer.train.call_args.kwargs["training_state"],state)
            adapter.encode_data.assert_called_once()
            adapter.reset_mock();zipper.reset_mock();inject.reset_mock();spec.lora_layers.state_path=None
            runner.train(spec,root=d,state_type=state_class)
            inject.assert_called_once_with(adapter.transformer(),spec.lora_layers.targets);zipper.unzip.assert_not_called()
            inject.reset_mock();runner.train(spec,Path(d)/"parent.safetensors",root=d,state_type=state_class)
            adapter.load_lora_adapter.assert_called_once_with(path=Path(d)/"parent.safetensors");inject.assert_not_called()


    def test_runtime_policy_does_not_change_native_storage_or_checkpoint_config(self):
        from mflux_training_runtime import apply_runtime_policy
        from mflux_warm_start import run_training
        import sys
        import contextlib
        class Spec:
            low_ram=True
            cache_limit_gb=2
            gradient_checkpointing=True
        original=Spec()
        fake=SimpleNamespace(resolve=lambda **kwargs:original)
        mods={"mflux.models.common.training.state.training_spec":SimpleNamespace(TrainingSpec=fake),
              "mflux.models.common.resolution.prequantized_resolution":SimpleNamespace(PrequantizedResolution=SimpleNamespace(disabled=contextlib.nullcontext))}
        with tempfile.TemporaryDirectory() as d,patch.dict(sys.modules,mods),patch("mflux_warm_start.train") as train:
            f=Path(d)/"policy.json";f.write_text(json.dumps({"low_ram":False,"cache_limit_gb":2,"gradient_checkpointing":True}))
            run_training(resume="native.zip",root=d,cache_root=Path(d)/"cache",policy_path=f)
            self.assertTrue(train.call_args.kwargs["disk_backed"])
            self.assertFalse(train.call_args.args[0].low_ram)
            self.assertTrue(train.call_args.args[0].gradient_checkpointing)
            self.assertEqual(train.call_args.args[0].cache_limit_gb,2)

    def test_frozen_release_only_for_no_preview_and_freeze_preserves_transformer(self):
        from mflux_training_runtime import training_adapter_class
        from unittest.mock import MagicMock
        class Native:
            def __init__(self):
                self._z=SimpleNamespace(vae=MagicMock(),text_encoder=MagicMock(),transformer=MagicMock(),prompt_cache={"old":"embedding"})
            def release_text_encoder(self,spec):return False
            def freeze_base(self):
                self._z.vae.freeze();self._z.text_encoder.freeze();self._z.transformer.freeze()
        attention=MagicMock();Adapter=training_adapter_class(Native,attention)
        preview=Adapter();vae=preview._z.vae;text=preview._z.text_encoder
        self.assertFalse(preview.release_text_encoder(SimpleNamespace(monitoring=object(),release_frozen_components=True)))
        self.assertIs(preview._z.vae,vae);self.assertIs(preview._z.text_encoder,text)
        preview.freeze_base();vae.freeze.assert_called_once();text.freeze.assert_called_once()
        baseline=Adapter();self.assertFalse(baseline.release_text_encoder(SimpleNamespace(monitoring=None)))
        self.assertIsNotNone(baseline._z.vae);self.assertIsNotNone(baseline._z.text_encoder)
        self.assertFalse(baseline.release_text_encoder(SimpleNamespace(monitoring=None,release_frozen_components=False)))
        active=Adapter();transformer=active._z.transformer
        self.assertTrue(active.release_text_encoder(SimpleNamespace(monitoring=None,release_frozen_components=True)))
        self.assertIsNone(active._z.vae);self.assertIsNone(active._z.text_encoder);self.assertEqual(active._z.prompt_cache,{})
        self.assertIs(active._z.transformer,transformer);active.freeze_base()
        transformer.freeze.assert_called_once();attention.set_fused.assert_called_once_with(transformer,False)

    def test_native_memory_and_timing_telemetry(self):
        from mflux_training_runtime import TrainingTelemetry
        from unittest.mock import MagicMock
        clock=[0.];mx=MagicMock();mx.get_active_memory.return_value=100;mx.get_peak_memory.return_value=180;mx.get_cache_memory.return_value=23
        with tempfile.TemporaryDirectory() as d:
            t=TrainingTelemetry(d,mx,clock=lambda:clock[0]);t.phase("beforeEncoding")
            mx.get_active_memory.return_value=70;t.phase("afterFrozenRelease",released=True)
            t.begin();clock[0]=1.5;t.update(848);clock[0]=6.5;t.checkpoint(5);clock[0]=8.0;t.update(849);t.report()
            r=json.loads((Path(d)/"training-telemetry.json").read_text())
            self.assertEqual(r["timedUpdates"],2);self.assertEqual(r["meanSecondsPerUpdate"],1.5)
            self.assertEqual(r["checkpointSeconds"],5);self.assertEqual(r["memory"]["activeBytes"],70)
            self.assertEqual(r["beforeEncoding"]["activeBytes"],100);mx.reset_peak_memory.assert_called_once()


class ActualNativeRuntimeParity(unittest.TestCase):
    def test_real_native_zip_and_frozen_release(self):
        import subprocess
        from mflux_jobs import executable
        try:python=Path(executable("mflux-train")).resolve().parent/"python"
        except ValueError:self.skipTest("MFLUX not installed")
        code=r"""
import json,tempfile,zipfile
from pathlib import Path
from PIL import Image
import mlx.core as mx,mlx.nn as nn
from mlx.utils import tree_flatten
from mflux_jobs import config_for
from mflux_training_runtime import training_adapter_class,apply_runtime_policy
from mflux.models.z_image.training_adapter.z_image_training_adapter import ZImageTrainingAdapter
from mflux.models.z_image.model.z_image_transformer.attention import ZImageAttention
from mflux.models.common.training.state.training_spec import TrainingSpec
from mflux.models.common.training.state.training_state import TrainingState
from mflux.models.common.training.dataset.batch import DataItem
from mflux.models.common.training.dataset.dataset import Dataset
from mflux.models.common.training.dataset.iterator import Iterator
from mflux.models.common.training.optimization.optimizer import Optimizer
from mflux.models.common.training.statistics.statistics import Statistics
mx.set_default_device(mx.cpu)
class Model(nn.Module):
 def __init__(self):
  super().__init__();self.transformer=nn.Linear(4,4);self.vae=nn.Linear(4,4);self.text_encoder=nn.Linear(4,4);self.prompt_cache={}
class NeutralAdapter(ZImageTrainingAdapter):
 def __init__(self):self._z=Model()
 def save_lora_adapter(self,*,path,training_spec):
  mx.save_safetensors(str(path),{'diffusion_model.fixture.lora_A.weight':mx.ones((1,4)),'diffusion_model.fixture.lora_B.weight':mx.ones((4,1))})
A=training_adapter_class(NeutralAdapter,ZImageAttention)
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);dataset=root/'dataset';dataset.mkdir()
 for i in range(3):
  Image.new('RGB',(32,32),(i*20,100,130)).save(dataset/f'fixture{i}.jpg')
  (dataset/f'fixture{i}.txt').write_text('neutral fixture')
 model=root/'model';model.mkdir()
 config=root/'train.json';config.write_text(json.dumps(config_for(dataset,root/'output',{'rank':1,'checkpointEvery':1,'epochs':2,'resolution':32,'learningRate':.0001},model)))
 spec=TrainingSpec.resolve(str(config),None)
 original_disk=spec.low_ram
 policy=root/'runtime-policy.json';policy.write_text(json.dumps({'low_ram':False,'cache_limit_gb':2,'gradient_checkpointing':True,'release_frozen_components':True}))
 apply_runtime_policy(spec,root,policy);assert original_disk and not spec.low_ram
 adapter=A();adapter.freeze_base();adapter.transformer().unfreeze()
 x=mx.ones((1,4));before=adapter.transformer()(x);names=[k for k,v in tree_flatten(adapter.model().trainable_parameters())]
 assert adapter.release_text_encoder(spec);adapter.freeze_base();adapter.transformer().unfreeze()
 after=adapter.transformer()(x);assert bool(mx.array_equal(before,after))
 assert names==[k for k,v in tree_flatten(adapter.model().trainable_parameters())]
 data=Dataset([DataItem(data_id=i,prompt=s.prompt,image_path=s.image,clean_latents=mx.ones((1,1)),cond=mx.ones((1,1)),width=32,height=32) for i,s in enumerate(spec.data)])
 iterator=Iterator.from_spec(spec,data);next(iterator)
 opt=Optimizer.from_spec(spec)
 grads={'transformer':{'weight':mx.ones_like(adapter.transformer().weight),'bias':mx.ones_like(adapter.transformer().bias)}}
 opt.optimizer.update(adapter.model(),grads);mx.eval(adapter.model().parameters(),opt.optimizer.state)
 state=TrainingState(iterator,opt,Statistics.from_spec(spec));state.save(adapter,spec)
 checkpoint=Path(spec.checkpoint.output_path)/'checkpoints/0000001_checkpoint.zip'
 with zipfile.ZipFile(checkpoint) as z:
  files=json.loads(z.read('checkpoint.json'))['files'];saved=json.loads(z.read(files['config']))
  assert saved['low_ram'] is True and saved['gradient_checkpointing'] is True and saved['cache_limit_gb']==2
  assert 'release_frozen_components' not in saved
 resumed=TrainingSpec.resolve(None,str(checkpoint),create_output_dir=False);assert resumed.low_ram
 original=resumed.low_ram;apply_runtime_policy(resumed,root,policy);assert original and not resumed.low_ram
 it2=Iterator.from_spec(resumed,data);assert iterator.to_dict()==it2.to_dict()
 assert next(iterator).data[0].data_id==next(it2).data[0].data_id
 a=dict(tree_flatten(opt.optimizer.state));b=dict(tree_flatten(Optimizer.from_spec(resumed).optimizer.state))
 assert set(a)==set(b) and all(bool(mx.array_equal(a[k],b[k])) for k in a)
 print('Native ZIP runtime parity passed.')
"""
        r=subprocess.run([str(python),"-B","-c",code],capture_output=True,text=True,timeout=120)
        self.assertEqual(r.returncode,0,r.stderr+r.stdout)
        self.assertIn("Native ZIP runtime parity passed",r.stdout)
