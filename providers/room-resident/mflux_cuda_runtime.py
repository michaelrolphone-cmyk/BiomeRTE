"""CUDA-specific MFLUX runtime preparation without changing training data."""
from __future__ import annotations
import importlib.metadata as metadata
import argparse,hashlib,json,os,subprocess,sys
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

PREPARED_ENV='BIOME_MFLUX_CUDA_CONV_PREPARED'
GRAPH_ENV='MLX_CUDA_GRAPH_CACHE_SIZE'
GRAPH_ENABLE_ENV='MLX_USE_CUDA_GRAPHS'
MLX_DEFAULT_GRAPH_CAPACITY=400

def graph_launch(policy_path,environ):
    # CUDA CommandEncoder captures a per-stream LRU capacity at construction.
    # In pinned 0.32.2 its guard counts lifetime misses, beyond 2*capacity.
    # Cache keys include ordered node/subgraph topology and dependency edges,
    # not merely input shapes. Keep the owner-configured capacity explicit.
    from mflux_training_runtime import policy_from
    policy=policy_from(json.loads(Path(policy_path).read_text())) if policy_path else {}
    prior=environ.get(GRAPH_ENV)
    capacity=int(prior) if prior is not None else MLX_DEFAULT_GRAPH_CAPACITY
    if capacity<=0:raise ValueError(GRAPH_ENV+' must be a positive integer')
    if 'cuda_graph_cache_size' in policy:
        capacity=policy['cuda_graph_cache_size']
        environ[GRAPH_ENV]=str(capacity)
    if 'cuda_graphs' in policy:environ[GRAPH_ENABLE_ENV]='1' if policy['cuda_graphs'] else '0'
    return dict(graphCacheCapacity=capacity,graphCacheEnvironment=environ.get(GRAPH_ENV),
                graphCaptureEnvironment=environ.get(GRAPH_ENABLE_ENV))


def resolve_budget(config,resume):
    # Only the disposable resolver may initialize MLX at the default capacity.
    from mflux.models.common.training.state.training_spec import TrainingSpec
    from mflux.models.common.training.runner import TrainingRunner
    from mflux.models.common.training.trainer import TrainingTrainer
    from mflux.models.common.config.model_config import ModelConfig
    spec=TrainingSpec.resolve(config_path=config,resume_path=resume,create_output_dir=False)
    model=ModelConfig.from_name(spec.model)
    if model.model_name not in (ModelConfig.z_image_turbo().model_name,ModelConfig.z_image().model_name):
        return None
    sizes={TrainingRunner._resolve_data_dimensions(training_spec=spec,image_path=item.image) for item in spec.data}
    previews=set()
    if spec.monitoring is not None:
        for preview in spec.monitoring.preview_images or [None]:
            previews.add(TrainingTrainer._preview_dimensions(spec,preview_image=preview))
    return descriptor_budget(sizes,previews)

def invocation_key(config,resume,root,policy_path=None):
    values=[str(Path(v).resolve()) if v else None for v in (config,resume,root,policy_path)]
    if policy_path:values.append(hashlib.sha256(Path(policy_path).read_bytes()).hexdigest())
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()

def configure(config,resume,root,policy_path=None):
    """Resolve with isolated native APIs; exec a fresh trainer with env set.

    CUDA gpu::init eagerly constructs the convolution LRU at scheduler init.
    Importing the resolver in the trainer can initialize the cache at 128
    before Python sets the environment. The resolver must be a different
    process; the actual trainer is exec'd with its final inherited environment.
    """
    if not cuda_backend():return None
    root=Path(root);receipt=root/'cuda-conv-cache.json';key=invocation_key(config,resume,root,policy_path)
    if os.environ.get(PREPARED_ENV)==key:
        result=json.loads(receipt.read_text())
        for field,env_name in (('graphCacheEnvironment',GRAPH_ENV),('graphCaptureEnvironment',GRAPH_ENABLE_ENV)):
            if result.get(field)!=os.environ.get(env_name):raise RuntimeError('CUDA graph runtime differs from fresh launch receipt: '+env_name)
        print('CUDA graph cache inherited before native imports: '+str(result['graphCacheCapacity'])+'; capture environment='+str(result['graphCaptureEnvironment']),flush=True)
        if result.get('supported') is False:return None
        if int(os.environ.get(ENV_NAME,'0'))!=result['capacity']:
            raise RuntimeError('CUDA descriptor capacity differs from fresh process launch receipt')
        print('CUDA convolution descriptor cache inherited before native imports: '+str(result['capacity']),flush=True)
        return result
    # Resolver stdout may include native import messages. Its final line is
    # JSON; the parent never imports the native modules used to derive it.
    args=[sys.executable,'-B',str(Path(__file__).resolve()),'--resolve']
    args+=['--config',str(config)] if config else ['--resume',str(resume)]
    child=subprocess.run(args,check=True,stdout=subprocess.PIPE,text=True)
    report=json.loads(child.stdout.splitlines()[-1])
    env=os.environ.copy()
    result=set_capacity(report,env) if report is not None else {'supported':False}
    result.update(graph_launch(policy_path,env))
    result['launchEnvironment']='inherited before process startup'
    tmp=receipt.with_suffix('.tmp');tmp.write_text(json.dumps(result,indent=2));os.replace(tmp,receipt)
    env[PREPARED_ENV]=key
    # Not a fork of a possibly initialized library. execve replaces the
    # process and all native static/thread-local state.
    os.execve(sys.executable,[sys.executable,*sys.argv],env)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--resolve',action='store_true')
    p.add_argument('--config');p.add_argument('--resume');a=p.parse_args()
    if not a.resolve:p.error('Expected --resolve')
    print(json.dumps(resolve_budget(a.config,a.resume)))
