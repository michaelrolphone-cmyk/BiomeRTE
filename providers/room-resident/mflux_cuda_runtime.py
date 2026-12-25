"""CUDA-specific MFLUX runtime preparation without changing training data."""
from __future__ import annotations
import importlib.metadata as metadata
import json,os,sys
from pathlib import Path

# Pinned MFLUX 0.25.0 Z-Image VAE graph: encoder input(1), four
# two-resnet blocks(16), two channel shortcuts(2), downsamples(3),
# two middle resnets(4), output(1). Decoder has input(1), middle(4),
# four three-resnet blocks(24), channel shortcuts(2), upsamples(3), output(1).
ZIMAGE_ENCODER_CONVS=27
ZIMAGE_DECODER_CONVS=35
# MLX 0.32.2 mlx/backend/cuda/conv.cpp and lru_cache.h use a
# shape/dtype/stride/pad/dilation/alignment-keyed LRU, default 128, and
# reject >2*capacity lifetime misses. Occurrence count bounds distinct
# descriptor keys for one forward at each shape; rounding to the next
# power of two leaves headroom for actual tensor alignment variations.
MLX_DEFAULT_CONV_CAPACITY=128
ENV_NAME='MLX_CUDA_CONV_CACHE_SIZE'

def descriptor_budget(training_shapes,preview_shapes=()):
    train=len(set(tuple(x) for x in training_shapes))
    previews=len(set(tuple(x) for x in preview_shapes))
    estimate=train*ZIMAGE_ENCODER_CONVS+previews*ZIMAGE_DECODER_CONVS
    capacity=max(MLX_DEFAULT_CONV_CAPACITY,1<<(max(1,estimate)-1).bit_length())
    return dict(trainingShapes=train,previewShapes=previews,encoderConvolutions=ZIMAGE_ENCODER_CONVS,
                decoderConvolutions=ZIMAGE_DECODER_CONVS,descriptorOccurrenceBound=estimate,recommendedCapacity=capacity)

def cuda_backend():
    return sys.platform.startswith('linux') and any((d.metadata.get('Name') or '').lower().startswith('mlx-cuda') for d in metadata.distributions())

def set_capacity(report,environ=None):
    environ=os.environ if environ is None else environ
    prior=environ.get(ENV_NAME)
    if prior is not None:
        try:existing=int(prior)
        except ValueError:raise ValueError(ENV_NAME+' must be a positive descriptor count') from None
        if existing<=0:raise ValueError(ENV_NAME+' must be a positive descriptor count')
    else:existing=MLX_DEFAULT_CONV_CAPACITY
    capacity=max(existing,report['recommendedCapacity'])
    environ[ENV_NAME]=str(capacity)
    return dict(report,priorCapacity=existing,capacity=capacity)

def configure(config,resume,root):
    # The CUDA LRU initializes on its first convolution, not on import.
    # Native config resolution only reads paths/metadata, before any model
    # or convolution is created. Metal is intentionally unchanged.
    if not cuda_backend():return None
    from mflux.models.common.training.state.training_spec import TrainingSpec
    from mflux.models.common.training.runner import TrainingRunner
    from mflux.models.common.training.trainer import TrainingTrainer
    from mflux.models.common.config.model_config import ModelConfig
    spec=TrainingSpec.resolve(config_path=config,resume_path=resume,create_output_dir=False)
    model=ModelConfig.from_name(spec.model)
    if model.model_name not in (ModelConfig.z_image_turbo().model_name,ModelConfig.z_image().model_name):
        return None # No guessed descriptor budget for unrelated architectures.
    sizes={TrainingRunner._resolve_data_dimensions(training_spec=spec,image_path=item.image) for item in spec.data}
    previews=set()
    if spec.monitoring is not None:
        for preview in spec.monitoring.preview_images or [None]:
            previews.add(TrainingTrainer._preview_dimensions(spec,preview_image=preview))
    result=set_capacity(descriptor_budget(sizes,previews))
    root=Path(root);path=root/'cuda-conv-cache.json';tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(result,indent=2));os.replace(tmp,path)
    print('CUDA convolution descriptor cache: '+str(result['trainingShapes'])+' training shapes, '+str(result['previewShapes'])+
          ' preview shapes, estimated '+str(result['descriptorOccurrenceBound'])+' descriptors; capacity '+str(result['capacity']),flush=True)
    return result
