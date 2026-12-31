import gzip,json,hashlib,base64,pathlib,sys,subprocess,time,os,signal,uuid
import argparse,atexit
parser=argparse.ArgumentParser(description="Replay one private captured wardrobe proposal; isolated provider only, no commit")
parser.add_argument("--provider",type=pathlib.Path,required=True)
parser.add_argument("--capture",type=pathlib.Path,required=True)
parser.add_argument("--manifest",type=pathlib.Path,required=True)
parser.add_argument("--output",type=pathlib.Path,required=True)
parser.add_argument("--binary",type=pathlib.Path,required=True)
parser.add_argument("--binary-sha256",required=True)
parser.add_argument("--mode",choices=["baseline","projected","skin-normal"],required=True)
args=parser.parse_args()
src=args.provider.resolve()
# The test modifies no tracked source. Require a disposable Git checkout.
subprocess.run(["git","-C",str(src),"rev-parse","--is-inside-work-tree"],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
sys.path.insert(0,str(src))
from textile_session import Channel,wire,digest,NativePhysicalRejected,SessionUnavailable
class LoggingChannel(Channel):
 def __init__(self,argv,*,memory_bytes,timeout,pass_fds,device_env,log):
  env={k:v for k,v in os.environ.items() if not k.startswith("TEXTILE_GPU_") and k!="TEXTILE_PHYSICAL_LOCAL"}
  env.update(device_env)
  self.proc=subprocess.Popen(argv,env=env,pass_fds=pass_fds,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,bufsize=0,cwd=src)
  os.set_blocking(self.proc.stdin.fileno(),False);os.set_blocking(self.proc.stdout.fileno(),False)
  self.limit=memory_bytes//4;self.timeout=timeout;self.buf=bytearray();self.sent=0;self.received=0
artifact=args.capture.resolve();out=args.output.resolve();binary=args.binary.resolve()
assert digest(binary.read_bytes())==args.binary_sha256
out.mkdir(mode=0o700,parents=False,exist_ok=False)
manifest=json.loads(args.manifest.read_text())
worker=src/"textile_session_worker.mjs"
assert digest(worker.read_bytes())==manifest["files"]["textile_session_worker.mjs"]
data=worker.read_text()
anchor_import="import {createHash} from 'node:crypto';"
audit_import="import {createHash} from 'node:crypto';\nimport {auditOutfit} from './web/outfit-audit.js';\nimport {surfaceTriangles} from './web/pattern-sections.js';\nimport {kinematicSurfaceContacts,softContacts,projectCapsules} from './web/textile_contact.js';"
anchor_candidate='candidate={state,bytes,seed:packed.seed,skin:input.localPhysical?.skin,receipt:{seq:q.seq,inputHash:q.inputHash,stateHash,bodyFrame:input.bodyFrame}};return receipt;'
audit_candidate="candidate={state,bytes,seed:packed.seed,skin:input.localPhysical?.skin,receipt:{seq:q.seq,inputHash:q.inputHash,stateHash,bodyFrame:input.bodyFrame}};\n // Private test only. Preserve the already-generated numerical candidate\n // and independently inspect a detached copy, without committing it.\n console.error(JSON.stringify({testNumericalCandidate:{computeMs,acceptedSeconds:receipt.acceptedSeconds,stateHash,substeps:report.substeps,unresolvedJ:report.unresolvedJ,netWorkResidualJ:report.netWorkResidualJ}}));\n if(localSkin&&localFine.every(x=>!x)){\n   const ms=meshes.map(m=>({...m,p:m.p.map(v=>v.clone()),prev:m.prev.map(v=>v.clone()),contacts:{},contactNodes:{},sweepRevision:{},relaxedStrain:[...m.relaxedStrain]}));\n   const skin={...localSkin,p:localSkin.p.map(v=>v.clone()),prev:localSkin.prev.map(v=>v.clone()),sweepRevision:{}};\n   if(skin.signed)bindOrientedClosedSkin(skin);\n   const raw=auditOutfit(ms,asset.seams,surfaceTriangles(skin));\n   const counts=rows=>rows.reduce((a,r)=>{if(r.depth>0){a.count++;a.maxDepthM=Math.max(a.maxDepthM,r.depth);}return a;},{count:0,maxDepthM:0});\n   receipt.testClearance={body:raw.body,self:raw.self,between:raw.between,degenerateSkin:raw.degenerateSkin,\n       bodyThickness:counts(kinematicSurfaceContacts(ms,constraints,skin,dt,{collectOnly:true}).witnesses),\n       clothThickness:counts(softContacts(ms,constraints,dt,null,{},null,true).witnesses),\n       capsuleThickness:counts(ms.flatMap(m=>projectCapsules(m,s,constraints(m).inv,dt,null,true,true).witnesses))};\n }else receipt.testClearance={unsupported:'fine geometry or body surface is unavailable'};\n return receipt;"
assert data.count(anchor_import)==1 and data.count(anchor_candidate)==1
test_worker=src/("private-proposal-audit-"+uuid.uuid4().hex+".mjs")
fd=os.open(test_worker,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
with os.fdopen(fd,"w") as f:f.write(data.replace(anchor_import,audit_import,1).replace(anchor_candidate,audit_candidate,1))
atexit.register(lambda:test_worker.unlink(missing_ok=True))
binaries=[binary]
with gzip.open(artifact,"rt") as f:r=json.load(f)
assert r["kernel"]==manifest["kernel"]
assert digest(r["asset"].encode())==r["assetHash"] and digest(r["input"].encode())==r["inputHash"]
assert digest(base64.b64decode(r["checkpoint"]["stateBytes"],validate=True))==r["previousHash"]
assert r["checkpoint"]["stateHash"]==r["previousHash"] and r["checkpoint"]["seq"]==r["seq"]
assert json.loads(r["input"])["previousBodyFrame"]==r["previousBodyFrame"]
def expiry(*_):raise TimeoutError("60-second complete isolated candidate ceiling")
signal.signal(signal.SIGALRM,expiry)
for label,binary in zip((args.mode,),binaries):
  native=channel=None;start=time.monotonic();timing={};receipt={}
  env={**os.environ,"TEXTILE_GPU_BUFFER_BYTES":"1073741824","TEXTILE_NATIVE_ENERGY_TRACE":"0","TEXTILE_NATIVE_RETRY_TELEMETRY":"1","TEXTILE_NATIVE_STAGNATION_PRUNE":"1","TEXTILE_NATIVE_PROJECTED_SEARCH":"1" if label=="projected" else "0","TEXTILE_NATIVE_SKIN_NORMAL_VELOCITY":"1" if label=="skin-normal" else "0","TEXTILE_NATIVE_BLOCK_RETRY":"1","TEXTILE_NATIVE_REPLAY_PREFIX":"0","ROOM_SKIN_COHERENCE":"1","ROOM_PHYSICAL_SKIN_LOD":"1"}
  try:
    signal.setitimer(signal.ITIMER_REAL,60)
    with (out/(label+".native.log")).open("wb") as log:
      native=subprocess.Popen(["/usr/bin/nice","-n","10",str(binary)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,env=env)
      fds=native.stdout.fileno(),native.stdin.fileno()
      # Keep exact recorded protocol identity for byte-identical parent restore;
      # the test labels actual binary hash and is not a production release claim.
      e=dict(TEXTILE_PHYSICAL_LOCAL="1",TEXTILE_GPU_DEVICE="portable",TEXTILE_GPU_POLICY="qualified",TEXTILE_GPU_PROTOCOL="variational-v2",TEXTILE_GPU_ASSET=r["assetHash"],TEXTILE_GPU_READ_FD=str(fds[0]),TEXTILE_GPU_WRITE_FD=str(fds[1]))
      with (out/(label+".node.log")).open("wb") as node_log:
       channel=LoggingChannel(["/opt/homebrew/bin/node",str(test_worker.resolve())],memory_bytes=4294967296,timeout=60,pass_fds=fds,device_env=e,log=node_log)
      native.stdin.close();native.stdout.close()
      ready=channel.call(dict(kind="init",protocol="textile-session/2",kernel=r["kernel"],assetHash=r["assetHash"],epoch=uuid.uuid4().hex,asset=r["asset"],bodyFrame=r["previousBodyFrame"],checkpoint=r["checkpoint"]))
      assert ready["kind"]=="ready" and ready["stateHash"]==r["previousHash"] and ready["seq"]==r["seq"] and ready["bodyFrame"]==r["previousBodyFrame"]
      timing["setupSeconds"]=time.monotonic()-start
      channel.timeout=max(0,60-timing["setupSeconds"])
      proposed=time.monotonic()
      ids={k:ready[k] for k in ("protocol","epoch","kernel","assetHash")}
      x=channel.call(dict(kind="propose",**ids,seq=r["seq"]+1,previousHash=r["previousHash"],input=r["input"],inputHash=r["inputHash"],localSplice=1))
      timing["proposalSeconds"]=time.monotonic()-proposed
      assert x["kind"]=="candidate" and x["inputHash"]==r["inputHash"] and x["previousHash"]==r["previousHash"]
      report=x["report"];receipt={k:x.get(k) for k in ("stateHash","acceptedSeconds","computeMs","localNumerical","testClearance")};receipt["report"]={k:report.get(k) for k in ("substeps","retries","iterationRetries","netWorkResidualJ","unresolvedJ","workBoundJ","workToleranceJ","checked","accepted","rejected")}
      receipt["components"]=[{k:c.get(k) for k in ("ids","substeps","retries","iterationRetries","netWorkResidualJ","unresolvedJ","workBoundJ")} for c in report.get("components",[])]
      receipt["sensory"]=[{k:y.get(k) for k in ("reading","contactCounts")} for y in x.get("sensory",[])]
      timing["totalSeconds"]=time.monotonic()-start
      signal.setitimer(signal.ITIMER_REAL,0)
      # No live publication. Reject only this isolated candidate and prove parent.
      channel.timeout=5
      rejected=channel.call(dict(kind="reject-local",**ids,seq=x["seq"],inputHash=x["inputHash"],stateHash=x["stateHash"]))
      assert rejected["kind"]=="rejected" and rejected["stateHash"]==r["previousHash"]
      status="provisional-candidate-rejected-back-to-exact-parent"
  except (TimeoutError,SessionUnavailable,NativePhysicalRejected) as exc:
      timing["totalSeconds"]=time.monotonic()-start
      status="timeout" if isinstance(exc,TimeoutError) or "deadline" in str(exc) or "TimeoutError" in str(exc) else "native-rejected" if isinstance(exc,NativePhysicalRejected) else "transport-failed"
      receipt={"reason":str(exc),"detail":getattr(exc,"detail",None),"numerical":getattr(exc,"numerical",None)}
  finally:
      signal.setitimer(signal.ITIMER_REAL,0)
      if channel:
        try:channel.interrupt();channel.close()
        except (OSError,ValueError):pass
      if native and native.poll() is None:
        native.terminate()
        try:native.wait(timeout=2)
        except subprocess.TimeoutExpired:native.kill();native.wait()
  summary=dict(label=label,binarySha256=digest(binary.read_bytes()),packetInputHash=r["inputHash"],packetParentHash=r["previousHash"],status=status,timing=timing,receipt=receipt)
  (out/(label+".report.json")).write_text(json.dumps(summary,separators=(",",":")));print(json.dumps(summary,separators=(",",":")),flush=True)
