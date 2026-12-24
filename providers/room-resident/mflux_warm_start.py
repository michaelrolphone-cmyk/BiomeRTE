"""Initialize a fresh dataset training session from an immutable LoRA version.

Do not counterfeit a resume checkpoint: the source run's optimizer, iterator and
dataset fingerprint remain intact. Use the installed MFLUX native training APIs
for a fresh optimizer and iterator with the selected parent LoRA weights.
"""
from __future__ import annotations
import argparse
import gc
from pathlib import Path

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",required=True)
    parser.add_argument("--adapter",required=True)
    parser.add_argument("--dry-run",action="store_true")
    args=parser.parse_args()
    from mflux_jobs import MODEL,validate_adapter
    from mflux.models.common.training.state.training_spec import TrainingSpec
    from mflux.models.common.resolution.prequantized_resolution import PrequantizedResolution
    with PrequantizedResolution.disabled():
        spec=TrainingSpec.resolve(config_path=args.config,resume_path=None,create_output_dir=not args.dry_run)
        if spec.model!=MODEL:raise ValueError("Parent adapter must use the matching base model")
        adapter_path=Path(args.adapter)
        if adapter_path.is_symlink():raise ValueError("Parent adapter must be a job-owned snapshot")
        header=validate_adapter(adapter_path)
        from mflux.models.common.training.lora.path_util import expand_module_paths_from_targets
        targets={f"diffusion_model.{path}.lora_{side}.weight" for path,_,_ in expand_module_paths_from_targets(spec.lora_layers.targets) for side in ("A","B")}
        if not targets.issubset(header):raise ValueError("Parent adapter is missing target tensors for this training configuration")
        if not all(x.state_path is None for x in (spec.optimizer,spec.lora_layers)):raise ValueError("A new dataset requires fresh training state")
        if args.dry_run:
            print("Warm-start configuration and parent adapter validated.",flush=True);return
        train(spec,adapter_path)

def train(spec,adapter_path):
    import mlx.core as mx
    from mflux.models.common.config.model_config import ModelConfig
    from mflux.models.common.training.runner import TrainingRunner
    from mflux.models.common.training.dataset.dataset import Dataset
    from mflux.models.common.training.dataset.data_cache import TrainingDataCache
    from mflux.models.common.training.dataset.disk_backed_data import DiskBackedData
    from mflux.models.common.training.dataset.iterator import Iterator
    from mflux.models.common.training.optimization.optimizer import Optimizer
    from mflux.models.common.training.statistics.statistics import Statistics
    from mflux.models.common.training.state.training_state import TrainingState
    from mflux.models.common.training.trainer import TrainingTrainer
    from mflux.models.z_image.training_adapter.z_image_training_adapter import ZImageTrainingAdapter
    from mflux.utils.exceptions import StopTrainingException
    if spec.cache_limit_gb:mx.set_cache_limit(int(spec.cache_limit_gb*1e9))
    mx.random.seed(spec.seed)
    TrainingRunner._check_timestep_options(ZImageTrainingAdapter,spec)
    adapter=ZImageTrainingAdapter(model_config=ModelConfig.from_name(spec.model),quantize=spec.quantize,model_path=spec.model_path)
    if spec.low_ram:TrainingRunner._apply_low_ram_tiling(adapter.model())
    adapter.load_training_adapter(path=TrainingRunner.ZIMAGE_TURBO_TRAINING_ADAPTER,scale=1.0)
    # Native loader uses role="train", not a baked or frozen assistant adapter.
    adapter.load_lora_adapter(path=adapter_path)
    print("Initialized trainable LoRA from selected parent adapter.",flush=True)
    paths=TrainingDataCache.wipe_and_init(data_root=Path(spec.data_root))
    for i,item in enumerate(spec.data):
        width,height=TrainingRunner._resolve_data_dimensions(training_spec=spec,image_path=item.image)
        latents,cond=adapter.encode_data(data_id=i,image_path=item.image,prompt=item.prompt,width=width,height=height,input_image_path=item.input_image)
        TrainingDataCache.save_item(paths=paths,data_id=i,prompt=item.prompt,image_path=item.image,width=width,height=height,clean_latents=latents,cond=cond)
        del latents,cond
        gc.collect();mx.clear_cache()
    dataset=Dataset(DiskBackedData(data_specs=spec.data,cache_paths=paths))
    if adapter.release_text_encoder(spec):gc.collect();mx.clear_cache()
    state=TrainingState(iterator=Iterator.from_spec(training_spec=spec,dataset=dataset),optimizer=Optimizer.from_spec(spec),statistics=Statistics.from_spec(spec))
    try:
        TrainingTrainer.train(adapter=adapter,training_spec=spec,training_state=state)
        TrainingRunner._disable_assistant_loras(adapter.transformer())
    except StopTrainingException:
        state.save(adapter,spec)
        raise
    finally:
        del state,dataset,adapter
        gc.collect();mx.clear_cache()

if __name__=="__main__":
    main()
