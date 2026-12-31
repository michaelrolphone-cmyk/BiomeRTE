"""Verified deterministic Z-Image training encodes and native runtime policy.

Only the frozen VAE image mean and text-encoder conditioning are cached; no
noise, timestep, trainable weights, optimizer or iterator are cached. The
native runner still owns all training/checkpoint semantics.
"""
from __future__ import annotations
import fcntl,hashlib,importlib.metadata as metadata,json,math,os,platform,shutil,subprocess,tempfile,time
from pathlib import Path

SCHEMA=1
RUNTIME_FIELDS=('low_ram','cache_limit_gb','gradient_checkpointing','release_frozen_components','cuda_graph_cache_size','cuda_graphs')
CUDA_LAUNCH_FIELDS=('cuda_graph_cache_size','cuda_graphs')

def digest_file(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def digest_json(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()

def atomic_json(path,data):
    path=Path(path);path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
        json.dump(data,f,sort_keys=True);f.flush();os.fsync(f.fileno());tmp=Path(f.name)
    try:os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)

def policy_from(value):
    if not isinstance(value,dict):raise ValueError('Runtime policy must be an object')
    result={}
    for key in RUNTIME_FIELDS:
        if key not in value:continue
        v=value[key]
        if key=='cache_limit_gb':
            if v is not None and (type(v) not in (int,float) or not math.isfinite(v) or v<=0):
                raise ValueError('cache_limit_gb must be positive or null for native default')
        elif key=='cuda_graph_cache_size':
            if type(v)!=int or v<=0:raise ValueError(key+' must be a positive integer')
        elif type(v)!=bool:raise ValueError(key+' must be boolean')
        result[key]=v
    return result

def validate_policy(value):
    if not isinstance(value,dict) or set(value)-set(RUNTIME_FIELDS):
        raise ValueError('Only supported runtime fields may change: '+', '.join(RUNTIME_FIELDS))
    return policy_from(value)

def model_digest(path):
    """Hash actual base/tokenizer artifacts, independent of snapshot path."""
    root=Path(path).resolve(strict=True)
    if not root.is_dir():raise ValueError('Model snapshot directory is unavailable')
    files=[]
    for f in sorted(root.rglob('*')):
        if f.is_file():
            files.append((f.relative_to(root).as_posix(),f.stat().st_size,digest_file(f)))
    if not files:raise ValueError('Empty model snapshot')
    return digest_json(files)

def version(name):
    try:return metadata.version(name)
    except metadata.PackageNotFoundError:return None

def native_source_digest():
    import mflux
    root=Path(mflux.__file__).parent
    return digest_json([(p.relative_to(root).as_posix(),digest_file(p)) for p in sorted(root.rglob('*.py')) if p.is_file()])

def backend_identity():
    import mlx.core as mx
    info=mx.device_info()
    stable={k:str(info[k]) for k in ('device_name','architecture','gpu_family','metal_version') if k in info}
    cuda={d.metadata['Name']:d.version for d in metadata.distributions() if (d.metadata.get('Name') or '').lower().startswith('mlx-cuda')}
    if cuda:
        # GPU architecture and driver affect numerical kernels. Do not reuse
        # across a different CUDA runtime or GPU merely because model matches.
        stable['cuda_devices']=subprocess.check_output(['nvidia-smi','--query-gpu=name,compute_cap,driver_version','--format=csv,noheader'],text=True,timeout=15).strip()
    if not stable:raise ValueError('Encoder backend identity is unavailable')
    return dict(system=platform.system(),machine=platform.machine(),mlx=version('mlx'),cuda=cuda,device=stable)

def namespace_for(spec):
    return dict(schema=SCHEMA,model=spec.model,quantize=spec.quantize,
                modelDigest=model_digest(spec.model_path),mflux=version('mflux'),sourceDigest=native_source_digest(),
                backend=backend_identity())

def item_identity(image,prompt,width,height,input_image=None):
    return dict(image=digest_file(image),inputImage=digest_file(input_image) if input_image else None,
                prompt=hashlib.sha256(prompt.encode('utf-8')).hexdigest(),width=int(width),height=int(height))

class EncodedCache:
    def __init__(self,root,namespace,native=None):
        self.root=Path(root)/digest_json(namespace);self.namespace=namespace
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if native is None:
            from mflux.models.common.training.dataset.data_cache import CachePaths,TrainingDataCache
            native=(CachePaths,TrainingDataCache)
        self.paths_type,self.native=native
        self.stats=dict(hits=0,misses=0,invalid=0,writeErrors=0,encodeSeconds=0.0,loadSeconds=0.0,writeSeconds=0.0)
    def key(self,identity):return digest_json(dict(namespace=self.namespace,item=identity))
    def _verify(self,folder,identity):
        receipt=json.loads((folder/'receipt.json').read_text())
        tensor=folder/'0000000.safetensors'
        expected=dict(schema=SCHEMA,key=self.key(identity),namespace=self.namespace,item=identity)
        if any(receipt.get(k)!=v for k,v in expected.items()):raise ValueError('Cache identity differs')
        if tensor.stat().st_size!=receipt['bytes'] or digest_file(tensor)!=receipt['sha256']:raise ValueError('Cache tensor integrity differs')
        return tensor
    def load(self,identity):
        folder=self.root/self.key(identity)
        if not folder.is_dir():return None
        started=time.monotonic()
        try:
            self._verify(folder,identity)
            latents,cond,w,h=self.native.load_tensors(paths=self.paths_type(root=folder,data=folder),data_id=0)
            if (w,h)!=(identity['width'],identity['height']):raise ValueError('Native cached dimensions differ')
        except (OSError,ValueError,KeyError,TypeError):
            self.stats['invalid']+=1;return None
        self.stats['hits']+=1;self.stats['loadSeconds']+=time.monotonic()-started
        return latents,cond
    def publish(self,identity,latents,cond,*,prompt,image_path):
        key=self.key(identity);folder=self.root/key;started=time.monotonic()
        # Serialize same-content writers. A complete verified object is immutable.
        with (self.root/(key+'.lock')).open('a') as guard:
            fcntl.flock(guard,fcntl.LOCK_EX)
            if folder.exists():
                try:self._verify(folder,identity);return
                except (OSError,ValueError,KeyError,TypeError):pass
            tmp=Path(tempfile.mkdtemp(prefix='.stage-',dir=self.root))
            try:
                # Native tensor schema and loader, not a counterfeit checkpoint.
                # Native sidecar is unused by load_tensors; no raw prompt/path
                # is retained in the shared content-addressed object.
                self.native.save_item(paths=self.paths_type(root=tmp,data=tmp),data_id=0,prompt=prompt,image_path=Path(image_path),
                    width=identity['width'],height=identity['height'],clean_latents=latents,cond=cond)
                (tmp/'0000000.json').unlink(missing_ok=True)
                tensor=tmp/'0000000.safetensors'
                atomic_json(tmp/'receipt.json',dict(schema=SCHEMA,key=key,namespace=self.namespace,item=identity,
                                                  bytes=tensor.stat().st_size,sha256=digest_file(tensor)))
                if folder.exists():shutil.rmtree(folder)
                os.replace(tmp,folder)
            finally:
                if tmp.exists():shutil.rmtree(tmp)
        self.stats['writeSeconds']+=time.monotonic()-started

class CachedEncoder:
    """An explicit owner-side adapter to native encoding, not a class patch."""
    def __init__(self,*,spec,root,cache_root):
        self.root=Path(root);self.expected=len(spec.data);self.calls=0;self.cache=None
        if cache_root is not None and spec.model_path:
            try:self.cache=EncodedCache(cache_root,namespace_for(spec))
            except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
                print('Encoded cache unavailable; native encoding continues: '+type(exc).__name__,flush=True)
    def encode(self,adapter,**kwargs):
        if self.cache is None:return adapter.encode_data(**kwargs)
        image,prompt=kwargs['image_path'],kwargs['prompt']
        identity=item_identity(image,prompt,kwargs['width'],kwargs['height'],kwargs.get('input_image_path'))
        result=self.cache.load(identity)
        if result is None:
            self.cache.stats['misses']+=1;started=time.monotonic()
            result=adapter.encode_data(**kwargs)
            self.cache.stats['encodeSeconds']+=time.monotonic()-started
            try:self.cache.publish(identity,*result,prompt=prompt,image_path=image)
            except (OSError,ValueError):self.cache.stats['writeErrors']+=1
        self.calls+=1
        if self.calls in (1,self.expected) or self.calls%32==0:self.report()
        return result
    def report(self):
        if self.cache is None:return
        stats=dict(self.cache.stats,processed=self.calls,total=self.expected,namespace=self.cache.root.name)
        try:atomic_json(self.root/'encoded-cache-progress.json',stats)
        except OSError:pass
        if self.calls==self.expected:print('Encoded cache complete: '+json.dumps(stats,sort_keys=True),flush=True)

def apply_runtime_policy(spec,root,policy_path):
    """Set only native runtime fields on this resolved specification."""
    policy=policy_from(json.loads(Path(policy_path).read_text())) if policy_path else {}
    for k,v in policy.items():
        if k not in CUDA_LAUNCH_FIELDS:setattr(spec,k,v)
    if policy:
        atomic_json(Path(root)/'effective-runtime-policy.json',policy)
        print('Native training runtime policy: '+json.dumps(policy,sort_keys=True),flush=True)
    return spec


def training_adapter_class(native_adapter,attention_class):
    """Release only frozen components not needed by this native run."""
    class RoomTrainingAdapter(native_adapter):
        def release_text_encoder(self,training_spec):
            if training_spec.monitoring is not None or not getattr(training_spec,'release_frozen_components',False):
                # Native previews need both components. Baseline policy also
                # retains them unless the owner explicitly enables release.
                return super().release_text_encoder(training_spec)
            # All latents and prompt embeddings are materialized before this
            # hook; native predict_noise, save/load LoRA use only transformer.
            self._z.prompt_cache.clear()
            self._z.text_encoder=None
            self._z.vae=None
            return True
        def freeze_base(self):
            if self._z.text_encoder is not None and self._z.vae is not None:
                return super().freeze_base()
            # Native ZImage freezes the three components and disables the
            # inference-only QK/RoPE kernel (no gradient).
            if self._z.vae is not None:self._z.vae.freeze()
            if self._z.text_encoder is not None:self._z.text_encoder.freeze()
            self._z.transformer.freeze()
            attention_class.set_fused(self._z.transformer,False)
    return RoomTrainingAdapter

class TrainingTelemetry:
    """Native memory counters and actual update timing; never alters training."""
    def __init__(self,root,mx,clock=time.monotonic):
        self.path=Path(root)/'training-telemetry.json';self.mx=mx;self.clock=clock
        self.stats={'timedUpdates':0,'updateSeconds':0.,'checkpointSeconds':0.,'runtimeRelease':os.environ.get('ROOM_TRAINING_RUNTIME_RELEASE')}
        self.previous=None;self.window_updates=0;self.window_seconds=0.
    def memory(self):
        result={}
        for name,method in (('activeBytes','get_active_memory'),('peakBytes','get_peak_memory'),('cacheBytes','get_cache_memory')):
            try:result[name]=int(getattr(self.mx,method)())
            except (AttributeError,RuntimeError,TypeError):result[name]=None
        return result
    def phase(self,name,**values):
        self.stats[name]=dict(self.memory(),**values);self.report()
    def begin(self):
        try:self.mx.reset_peak_memory()
        except (AttributeError,RuntimeError):pass
        self.previous=self.clock();self.phase('trainingStart')
    def update(self,step):
        now=self.clock()
        if self.previous is not None:
            elapsed=max(0.,now-self.previous)
            self.stats['timedUpdates']+=1;self.stats['updateSeconds']+=elapsed
            self.window_updates+=1;self.window_seconds+=elapsed
        self.previous=now;self.stats['nativeStep']=int(step)
        if self.window_updates>=25 or self.stats['timedUpdates']==1:
            self.stats['lastWindow']={'updates':self.window_updates,'meanSecondsPerUpdate':self.window_seconds/max(1,self.window_updates),**self.memory()}
            self.window_updates=0;self.window_seconds=0.;self.report()
    def checkpoint(self,seconds):
        self.stats['checkpointSeconds']+=max(0.,seconds)
        self.previous=self.clock();self.report()
    def report(self):
        if self.stats['timedUpdates']:
            self.stats['meanSecondsPerUpdate']=self.stats['updateSeconds']/self.stats['timedUpdates']
        self.stats['memory']=self.memory()
        try:atomic_json(self.path,self.stats)
        except OSError:pass
        print('ROOM_TRAINING_TELEMETRY '+json.dumps(self.stats,sort_keys=True),flush=True)
