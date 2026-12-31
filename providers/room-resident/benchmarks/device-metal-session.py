import argparse,base64, hashlib,json,os,pathlib,struct,subprocess,tempfile,time
from textile_session import Coordinator,Channel,wire
from textile_gpu_local import MetalChannel
import metal_shell_source
root=pathlib.Path(__file__).resolve().parents[1]
os.chdir(root)
args=argparse.ArgumentParser(description="Isolated real MetalChannel neutral session qualification; never installs active catalog")
args.add_argument("--warm-checkpoint",action="store_true");args=args.parse_args()
MEM=4*1024**3
raw=json.loads(subprocess.check_output(['node',str(root/'benchmarks/textile_session_fixture.mjs'),'3' if args.warm_checkpoint else '2','direct']))
asset_hash=hashlib.sha256(wire(raw["asset"])).hexdigest()
def values(row):
    b=base64.b64decode(row)
    return struct.unpack('<'+'d'*(len(b)//8),b)
def local(epoch):
    return Channel(['node',str(root/'textile_session_worker.mjs')],memory_bytes=MEM,timeout=1200)
def err(a,b):
    if isinstance(a,(int,float)) and not isinstance(a,bool):return abs(a-b)
    if isinstance(a,dict):
        assert a.keys()==b.keys(),(a.keys(),b.keys())
        return max((err(a[k],b[k]) for k in a),default=0.)
    if isinstance(a,list):
        assert len(a)==len(b)
        return max((err(x,y) for x,y in zip(a,b)),default=0.)
    assert a==b,(a,b);return 0.
with tempfile.TemporaryDirectory(prefix='room-metal-neutral-channel-') as d:
    p=pathlib.Path(d);(p/'gpu').mkdir();binary=p/'solver'
    (p/'metal_shell_source_blob.hpp').write_text('static constexpr const char* biomeMetalSource=R"METAL('+metal_shell_source.source()+')METAL";\n')
    subprocess.run(['c++','-O2','-std=c++17','-ffp-contract=off','-fobjc-arc','-framework','Foundation','-framework','Metal','-I',str(p),'native/textile_gpu/solver_metal.mm','-o',str(binary)],check=True)
    sha=hashlib.sha256(binary.read_bytes()).hexdigest();binary.rename(p/'gpu'/sha)
    # This is an isolated neutral entry-point fixture, NOT an installed
    # production qualification or catalog. Only actual bytes are admitted.
    spec=dict(sha256=sha,protocol='variational-v2',buffer_bytes=512<<20,host_reserve_bytes=1<<30,qualification={'asset_sha256':asset_hash})
    idle=True
    def metal(epoch):
        return MetalChannel(root,p,spec,lambda:idle,memory_bytes=MEM,timeout=1200)
    c=Coordinator(raw['asset'],'neutral-metal-channel',local,None if args.warm_checkpoint else metal,body_frame='fold-body-0',checkpoint_frames=2)
    try:
        inputs=raw['inputs']
        if args.warm_checkpoint:
            first=c.advance(inputs[0],geometry=True);prior=c.state_hash;assert first['seq']==1
            c.remote=metal;assert c.try_remote() and c.state_hash==prior
            inputs=inputs[1:]
        assert c.mode=='remote',c.mode
        result=c.advance_batch(inputs,geometry=True)
        assert len(result['frames'])==2 and result['rejected'] is None
        metrics=result['metrics'];stats=metrics['accelerator']
        print(json.dumps({'stage':'actualbatch','metrics':metrics}),flush=True)
        assert stats['device']=='metal' and stats['deviceIntervals']>0 and stats['metalFullIntervals']>0 and not stats['faults'],stats
        if args.warm_checkpoint:assert stats['fallbacks']==0 and stats['metalFullIntervals']==2,stats
        geometry=result['frames'][-1]['receipt']['geometry'][0]['xyzF64LE'];ref=raw['baseline'][-1]['geometry']
        max_geometry=max(abs(a-b) for a,b in zip(values(geometry),values(ref)))
        max_sensory=err(result['frames'][-1]['receipt']['sensory'][0]['reading'],raw['baseline'][-1]['reading'])
        assert max_geometry<=1e-12,(max_geometry,max_sensory)
        assert max_sensory<=1e-8,max_sensory
        accepted=c.state_hash;idle=False;c.channel.device.wait(timeout=5)
        recovered=c.view();assert c.mode=='local' and c.state_hash==accepted and recovered['geometry'][0]['xyzF64LE']==geometry
        print(json.dumps({'scope':'Actual existing MetalChannel neutral folded session and exact demand eviction','warmCheckpoint':args.warm_checkpoint,'accepted':len(result['frames']),'assetSha256':asset_hash,'binarySha256':sha,'maxGeometryM':max_geometry,'maxSensoryError':max_sensory,'fallbackCheckpointExact':True,'metrics':metrics}),flush=True)
    finally:c.close()
