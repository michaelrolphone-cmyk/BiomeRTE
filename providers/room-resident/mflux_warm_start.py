"""Owner-side orchestration of MFLUX 0.25 native Z-Image training APIs.

Native model, LoRA injection/loading, iterator, optimizer, statistics,
trainer and checkpoint serialization remain unchanged. The integration
chooses a parent adapter and optionally reuses verified frozen encodes.
"""
from __future__ import annotations
import argparse,gc
from pathlib import Path

def validate_parent(spec,adapter_path):
    from mflux_jobs import MODEL,validate_adapter
    from mflux.models.common.training.lora.path_util import expand_module_paths_from_targets
    if spec.model!=MODEL:raise ValueError("Parent adapter must use the matching base model")
    adapter_path=Path(adapter_path)
    if adapter_path.is_symlink():raise ValueError("Parent adapter must be a job-owned snapshot")
    header=validate_adapter(adapter_path)
    targets={f"diffusion_model.{path}.lora_{side}.weight" for path,_,_ in expand_module_paths_from_targets(spec.lora_layers.targets) for side in ("A","B")}
    if not targets.issubset(header):raise ValueError("Parent adapter is missing target tensors for this training configuration")
    if not all(x.state_path is None for x in (spec.optimizer,spec.lora_layers)):raise ValueError("A new dataset requires fresh training state")
    return adapter_path

def run_training(*,config=None,resume=None,parent_adapter=None,root=None,cache_root=None,policy_path=None,state_type=None,dry_run=False):
    from mflux.models.common.training.state.training_spec import TrainingSpec
    from mflux.models.common.resolution.prequantized_resolution import PrequantizedResolution
    from mflux_training_runtime import apply_runtime_policy
    with PrequantizedResolution.disabled():
        spec=TrainingSpec.resolve(config_path=config,resume_path=resume,create_output_dir=not dry_run)
        if parent_adapter and resume:raise ValueError("Native resume and new parent initialization are separate operations")
        parent=validate_parent(spec,parent_adapter) if parent_adapter else None
        if dry_run:
            print("Warm-start configuration and parent adapter validated.",flush=True);return
        root=Path(root) if root is not None else Path(config).parent
        # The original native configuration decides where dataset tensors live.
        # The runtime low_ram knob independently controls allocation-cache
        # clearing during training (and optional preview tiling).
        disk_backed=bool(spec.low_ram)
        apply_runtime_policy(spec,root,policy_path)
        train(spec,parent,root=root,cache_root=cache_root,state_type=state_type,disk_backed=disk_backed)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",required=True);parser.add_argument("--adapter",required=True);parser.add_argument("--dry-run",action="store_true")
    args=parser.parse_args()
    run_training(config=args.config,parent_adapter=args.adapter,dry_run=args.dry_run)

def train(spec,adapter_path=None,*,root,cache_root=None,state_type=None,disk_backed=None):
    import mlx.core as mx
    from mflux.models.common.config.model_config import ModelConfig
    from mflux.models.common.training.runner import TrainingRunner
    from mflux.models.common.training.dataset.dataset import Dataset
    from mflux.models.common.training.dataset.batch import DataItem
    from mflux.models.common.training.dataset.data_cache import TrainingDataCache
    from mflux.models.common.training.dataset.disk_backed_data import DiskBackedData
    from mflux.models.common.training.dataset.iterator import Iterator
    from mflux.models.common.training.lora.target_injector import inject_lora_targets
    from mflux.models.common.training.optimization.optimizer import Optimizer
    from mflux.models.common.training.statistics.statistics import Statistics
    from mflux.models.common.training.state.training_state import TrainingState
    from mflux.models.common.training.state.zip_util import ZipUtil
    from mflux.models.common.training.trainer import TrainingTrainer
    from mflux.models.z_image.training_adapter.z_image_training_adapter import ZImageTrainingAdapter
    from mflux.utils.exceptions import StopTrainingException
    from mflux_training_runtime import CachedEncoder,TrainingTelemetry,training_adapter_class
    from mflux.models.z_image.model.z_image_transformer.attention import ZImageAttention
    model_config=ModelConfig.from_name(spec.model)
    is_turbo=model_config.model_name==ModelConfig.z_image_turbo().model_name
    # The Room currently trains Z-Image; other native model implementations
    # are not altered and are outside this model-specific orchestration.
    if model_config.model_name not in (ModelConfig.z_image().model_name,ModelConfig.z_image_turbo().model_name):
        raise ValueError("The Room Z-Image runner requires a Z-Image native model")
    if spec.cache_limit_gb:mx.set_cache_limit(int(spec.cache_limit_gb*1e9))
    mx.random.seed(spec.seed)
    TrainingRunner._check_timestep_options(ZImageTrainingAdapter,spec)
    adapter=training_adapter_class(ZImageTrainingAdapter,ZImageAttention)(model_config=model_config,quantize=spec.quantize,model_path=spec.model_path)
    if spec.low_ram:TrainingRunner._apply_low_ram_tiling(adapter.model())
    if is_turbo:adapter.load_training_adapter(path=TrainingRunner.ZIMAGE_TURBO_TRAINING_ADAPTER,scale=1.0)
    if spec.lora_layers.state_path is not None:
        ZipUtil.unzip(zip_path=spec.checkpoint_path,filename=spec.lora_layers.state_path,loader=lambda lora_file:adapter.load_lora_adapter(path=lora_file))
    elif adapter_path is not None:
        adapter.load_lora_adapter(path=adapter_path)
        print("Initialized trainable LoRA from selected parent adapter.",flush=True)
    else:inject_lora_targets(adapter.transformer(),spec.lora_layers.targets)
    dataset=state=None
    cache=CachedEncoder(spec=spec,root=root,cache_root=cache_root)
    telemetry=TrainingTelemetry(root,mx)
    disk_backed=bool(spec.low_ram) if disk_backed is None else bool(disk_backed)
    telemetry.phase("beforeEncoding",diskBackedData=disk_backed,lowRamTraining=spec.low_ram,gradientCheckpointing=spec.gradient_checkpointing,cacheLimitGB=spec.cache_limit_gb,releaseFrozenComponents=bool(getattr(spec,"release_frozen_components",False)))
    try:
        if disk_backed and spec.data_root is None:raise ValueError("Disk-backed training requires TrainingSpec.data_root")
        paths=TrainingDataCache.wipe_and_init(data_root=Path(spec.data_root)) if disk_backed else None
        encoded=[]
        for i,item in enumerate(spec.data):
            width,height=TrainingRunner._resolve_data_dimensions(training_spec=spec,image_path=item.image)
            latents,cond=cache.encode(adapter,data_id=i,image_path=item.image,prompt=item.prompt,width=width,height=height,input_image_path=item.input_image)
            if paths is not None:
                TrainingDataCache.save_item(paths=paths,data_id=i,prompt=item.prompt,image_path=item.image,width=width,height=height,clean_latents=latents,cond=cond)
                del latents,cond
                gc.collect();mx.clear_cache()
            else:encoded.append(DataItem(data_id=i,prompt=item.prompt,image_path=item.image,clean_latents=latents,cond=cond,width=width,height=height))
        dataset=Dataset(DiskBackedData(data_specs=spec.data,cache_paths=paths) if paths is not None else encoded)
        telemetry.phase("afterEncoding")
        released=adapter.release_text_encoder(spec)
        if released:gc.collect();mx.clear_cache()
        telemetry.phase("afterFrozenRelease",released=bool(released),previewComponentsRetained=spec.monitoring is not None)
        state=(state_type or TrainingState)(iterator=Iterator.from_spec(training_spec=spec,dataset=dataset),optimizer=Optimizer.from_spec(spec),statistics=Statistics.from_spec(spec))
        state.room_telemetry=telemetry
        telemetry.begin()
        try:
            TrainingTrainer.train(adapter=adapter,training_spec=spec,training_state=state)
            if is_turbo:TrainingRunner._disable_assistant_loras(adapter.transformer())
        except StopTrainingException:
            state.save(adapter,spec)
            raise
    finally:
        cache.report()
        telemetry.report()
        del state,dataset,adapter
        gc.collect();mx.clear_cache()

if __name__=="__main__":main()
