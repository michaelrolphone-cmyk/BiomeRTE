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
            "mflux.utils.exceptions":SimpleNamespace(StopTrainingException=type("StopTrainingException",(Exception,),{}))
        }
        with tempfile.TemporaryDirectory() as d,patch.dict(sys.modules,modules):
            image=Path(d)/"neutral";image.write_bytes(b"fixture")
            spec=SimpleNamespace(model="Z-Turbo",model_path=None,quantize=4,cache_limit_gb=None,seed=42,low_ram=False,data_root=d,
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
