"""Run the colocated physical callback and reject/commit fixture against
the actual existing portable or Metal numerical worker; no live install."""
import argparse,base64,json,os,pathlib,struct,subprocess,tempfile
from textile_session import Coordinator,Channel,SessionUnavailable
import metal_shell_source
ROOT=pathlib.Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--device',choices=('portable','metal'),required=True);a=p.parse_args()
os.chdir(ROOT)
with tempfile.TemporaryDirectory() as td:
 d=pathlib.Path(td);binary=d/'worker'
 if a.device=='metal':
     (d/'metal_shell_source_blob.hpp').write_text('static constexpr const char* biomeMetalSource=R"METAL('+metal_shell_source.source()+')METAL";\n')
     subprocess.run(['c++','-O2','-std=c++17','-ffp-contract=off','-fobjc-arc','-framework','Foundation','-framework','Metal','-I',str(d),'native/textile_gpu/solver_metal.mm','-o',str(binary)],check=True)
 else:
     subprocess.run(['c++','-O3','-std=c++17','-ffp-contract=off','native/textile_gpu/solver.cpp','-o',str(binary)],check=True)
 rows=[]
 for signed in (False,True,None):
     packet=json.loads(subprocess.check_output(['node','benchmarks/device-local-fine.mjs' if signed is None else 'benchmarks/device-local-callback.mjs',*(['--signed'] if signed else [])]))
     with subprocess.Popen([binary],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as w:
         fds=(w.stdout.fileno(),w.stdin.fileno())
         env=dict(TEXTILE_PHYSICAL_LOCAL='1',TEXTILE_GPU_DEVICE=a.device,TEXTILE_GPU_POLICY='benchmark',TEXTILE_GPU_PROTOCOL='variational-v2',TEXTILE_GPU_READ_FD=str(fds[0]),TEXTILE_GPU_WRITE_FD=str(fds[1]))
         def local(epoch):
             return Channel(['node',str(ROOT/'textile_session_worker.mjs')],memory_bytes=512<<20,timeout=120,pass_fds=fds,device_env=env)
         c=Coordinator(packet['asset'],'exact-colocated-fixture',local,body_frame='initial',checkpoint_frames=1)
         try:
             initial=c.state_hash
             before=c.checkpoint
             first=c.propose_local(packet['input']);r=first['receipt']
             assert c.state_hash==initial and c.seq==0 and c.checkpoint==before
             d=c.finish_local(seq=r['seq'],state_hash=r['stateHash'],input_hash=r['inputHash'],accept=False)
             assert d==dict(accepted=False,seq=0,stateHash=initial,bodyFrame='initial') and c.checkpoint==before
             assert c.view()['geometry'][0]['xyzF64LE']==packet['initial']
             second=c.propose_local(packet['input']);rr=second['receipt'];assert rr['stateHash']==r['stateHash']
             try:c.finish_local(seq=999,state_hash=rr['stateHash'],input_hash=rr['inputHash'],accept=True)
             except SessionUnavailable:pass
             else:raise AssertionError('stale endpoint committed')
             ok=c.finish_local(seq=rr['seq'],state_hash=rr['stateHash'],input_hash=rr['inputHash'],accept=True)
             assert ok['accepted'] and c.seq==1 and c.state_hash==rr['stateHash']
             state=json.loads(base64.b64decode(second['checkpoint']['stateBytes']))
             def coords(s):
                 raw=base64.b64decode(s);return struct.unpack('<'+'d'*(len(raw)//8),raw)
             error=max(abs(x-y) for x,y in zip(coords(state['meshes'][0]['p']),coords(packet['reference']['p'])))
             assert error<=1e-12 and rr['report']['substeps']==packet['reference']['report']['substeps']
             fine_error=None
             if signed is None:
                 assert json.loads(base64.b64decode(before['stateBytes']))['fine'][0]==packet['reference']['fineInitial']
                 fine_error=max(abs(x-y) for x,y in zip(coords(state['fine'][0]),coords(packet['reference']['fine'])))
                 assert fine_error<=1e-12 and rr['localMaterial'][0]['fine'][0]['history']==state['fine'][0]
                 assert rr['localMaterial'][0]['rows'] and all(x['p'] is None for r in rr['localMaterial'][0]['rows'] for x in r['rows'])
             else:
                 assert abs(rr['report']['workBoundJ']-packet['reference']['workJ'])<=1e-12
                 assert rr['sensory'][0]['contacts']==packet['reference']['contacts']
                 assert rr['sensory'][0]['contactCounts']['moving-native-skin']==packet['reference']['contactNodes']
             for proof in (r['localNumerical'],rr['localNumerical']):
                 assert proof['device']==a.device and proof['fallbacks']==0 and proof['faults']==0 and proof['metalFullIntervals' if a.device=='metal' else 'portableIntervals']==1,proof
             rows.append(dict(signed=signed,accepted=1,rejectionCheckpointExact=True,replayedCandidateExact=True,staleRejected=True,maxGeometryM=error,contactNodes=packet['reference'].get('contactNodes'),forceN=packet['reference'].get('forceN'),workJ=packet['reference'].get('workJ'),fineHistoryError=fine_error,numerical=rr['localNumerical'],rejectedNumerical=r['localNumerical']))
         finally:
             c.close();w.stdin.close();status=w.wait(timeout=5)
             if status:raise RuntimeError(w.stderr.read().decode())
 print(json.dumps({'device':a.device,'results':rows},indent=2))
