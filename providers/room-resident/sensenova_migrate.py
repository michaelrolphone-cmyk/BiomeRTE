"""Durable, owner-triggered migration of public SenseNova model/build cache.

Transfers verified public artifacts only, through authenticated SSH, before a
replacement lease is admitted whenever possible. No resident data, session
state, account credentials, logs or previous qualification are transferred.
"""
import contextlib,fcntl,hashlib,json,os,re,shlex,time
from pathlib import Path
import vast_compute as vast
from mflux_jobs import atomic_json,check_id
import sensenova_cache as cache
from sensenova_gguf_pack import Q8_SHA,PROJECTOR_SHA

CHUNK=16<<20
WEIGHTS={"weights/model.gguf":Q8_SHA,"weights/projector.gguf":PROJECTOR_SHA}
def root(data):return Path(data)/"sensenova-decision"/"public-cache"
def read(path):return json.loads(Path(path).read_text())
def weight_file(data,sha):return root(data)/"weights"/(sha+".gguf")
def lock(data):
 p=root(data);p.mkdir(mode=0o700,parents=True,exist_ok=True)
 return (p/"cache.lock").open("a+")

def verified(file,sha,size=None):
 return file.is_file() and not file.is_symlink() and (size is None or file.stat().st_size==size) and cache.digest(file)==sha

def session(data,key):
 key=check_id(key);p=Path(data)/"sensenova-decision"/"runs"/key
 state=read(p/"session.json");lease=read(p/"vast-lease.json")
 if (state.get("id")!=key or state.get("instanceId")!=lease.get("id") or not lease.get("id")
      or lease.get("state")!="active" or lease.get("computeState","running")!="running"
      or state.get("runtimeRevision")!=cache.RUNTIME_REV or state.get("modelRevision")!=cache.MODEL_REV
      or (p/"stop").exists() or time.time()>=lease["deadline"]):
  raise vast.CloudUnavailable("Source SenseNova lease does not have an active compatible public environment")
 if state.get("status") not in ("ready","repair-needed","connection-delayed","unqualified"):
  raise vast.CloudUnavailable("Source SenseNova session is not in a verified transferable state")
 return p,state,lease

def metadata(ssh,remote,name,send):
 file=shlex.quote(remote+"/"+name)
 raw=send(ssh,"test ! -L "+file+" && test -f "+file+" && stat -c %s "+file+" && sha256sum "+file,timeout=180,phase="verify public migration artifact").decode().splitlines()
 if len(raw)!=2 or not raw[0].isdigit() or not re.fullmatch(r"[0-9a-f]{64}",raw[1].split()[0]):raise ValueError("Invalid public artifact metadata")
 return dict(size=int(raw[0]),sha256=raw[1].split()[0])

def downloaded(ssh,remote,name,dest,row,send,check,wait,progress):
 dest=Path(dest);dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
 if dest.exists():
  if not verified(dest,row["sha256"],row["size"]):raise ValueError("Existing public cache artifact does not verify")
  return
 part=dest.with_name(dest.name+".part")
 if part.is_symlink():raise ValueError("Invalid public cache partial")
 offset=part.stat().st_size if part.exists() else 0
 if offset>row["size"]:raise ValueError("Unexpected public cache partial size")
 with part.open("ab") as out:
  while offset<row["size"]:
   check();n=min(CHUNK,row["size"]-offset)
   command="dd if="+shlex.quote(remote+"/"+name)+" bs=1M iflag=skip_bytes,count_bytes skip="+str(offset)+" count="+str(n)+" status=none"
   try:raw=send(ssh,command,timeout=180,phase="download public SenseNova cache chunk")
   except vast.TransientCloudUnavailable:
    check();wait(2);continue
   if len(raw)!=n:raise ValueError("Source public migration chunk was incomplete")
   out.write(raw);out.flush();os.fsync(out.fileno());offset+=n
   progress(name,offset,row["size"])
 if not verified(part,row["sha256"],row["size"]):raise ValueError("Public source artifact checksum mismatch; partial retained for diagnosis")
 os.replace(part,dest)
 if name.startswith("upstream/"):dest.chmod(0o700)

def reserve_source(settings,lease,bytes_needed):
 # Existing guardian owns the actual floor. New egress is reserved before
 # transferring, using a fresh balance and the aggregate registered rates.
 c=vast.Client(settings);account=c.account();credit=float(account["credit"])
 if credit<=vast.FLOOR:
  vast.stop_all_rentals(settings,c,"Vast balance at or below $1; all rentals stopped",balance=credit)
  raise vast.CloudUnavailable("Shared $1 rental budget stop")
 quote=lease.get("quoteDetails") or {}
 if "inet_up_cost" not in quote:raise ValueError("Missing source egress billing quote")
 rate=sum(vast.billing_rate(read(p)) for p in vast.lease_paths(settings.data) if read(p).get("state")=="active")
 cost=bytes_needed/1e9*float(quote["inet_up_cost"])
 if credit-vast.FLOOR<=cost+rate*vast.VAST_BILLING_RESERVE_SECONDS/3600:raise vast.CloudUnavailable("Credit cannot safely cover verified public cache egress")
 return dict(credit=credit,estimatedEgress=cost,bytes=bytes_needed,checkedAt=time.time())

def collect(data,key,*,send,ssh_args,check,wait,progress,include_weights=True,reserve=True):
 """Collect only public artifact names. Cache content-addressed data before new rent."""
 p,state,row=session(data,key);settings=vast.Settings(data);instance=row["id"]
 def guard():
  check()
  if vast.shared_stop_fact(settings):raise vast.CloudUnavailable("Shared $1 rental budget stop")
  _,_,current=session(data,key)
  if current["id"]!=instance:raise vast.CloudUnavailable("Public migration source changed")
 ssh=ssh_args(state["connection"],settings);remote="/workspace/sensenova-decision/"+key
 with lock(data) as lk:
  fcntl.flock(lk,fcntl.LOCK_EX)
  guard()
  identity=json.loads(send(ssh,"python3 -c "+shlex.quote(cache.FINGERPRINT_CODE),timeout=60,phase="source native ABI identity"))
  build_key=cache.identity_key(identity);folder=root(data)/"builds"/build_key
  manifest_file=folder/"manifest.json"
  files=[]
  if include_weights:
   for name,sha in WEIGHTS.items():
    dest=weight_file(data,sha)
    if dest.exists():
     if not verified(dest,sha):raise ValueError("Public pinned cache weight checksum mismatch")
     continue
    r=metadata(ssh,remote,name,send)
    if r["sha256"]!=sha:raise ValueError("Source public weight differs from pinned official bytes")
    files.append((name,dest,r))
  if manifest_file.exists():
   cache.verify_build(folder,read(manifest_file),identity);build_manifest=read(manifest_file)
  else:
   native_rows={}
   for stage,(name,relative) in cache.BUILD_FILES.items():
    binary=metadata(ssh,remote,relative,send);marker=stage+".ok.json";receipt=metadata(ssh,remote,"stages/"+marker,send)
    native_rows[name]=binary;native_rows[marker]=receipt
    files.extend([(relative,folder/name,binary),("stages/"+marker,folder/marker,receipt)])
   build_manifest=dict(schema=1,runtimeRevision=cache.RUNTIME_REV,key=build_key,identity=identity,artifacts=native_rows,sourceSession=key,sourceInstance=instance)
  estimated=sum(max(0,x[2]["size"]-(x[1].with_name(x[1].name+".part").stat().st_size if x[1].with_name(x[1].name+".part").is_file() else 0)) for x in files)
  reserve_receipt=reserve_source(settings,row,estimated) if estimated and reserve else None
  for name,dest,meta in files:downloaded(ssh,remote,name,dest,meta,send,guard,wait,progress)
  cache.verify_build(folder,build_manifest,identity)
  if not manifest_file.exists():atomic_json(manifest_file,build_manifest)
  return dict(sourceSession=key,sourceInstance=instance,buildKey=build_key,weightsVerified=all(verified(weight_file(data,h),h) for h in WEIGHTS.values()),transferReserve=reserve_receipt,verifiedAt=time.time())

def candidates(data,compute_cap):
 """Choose only candidate architecture. Destination ABI is checked again after apt prerequisites."""
 cap=str(compute_cap or "")
 if len(cap)>=3 and cap.endswith("0"):cap=cap[:-1]
 result=[]
 for f in (root(data)/"builds").glob("*/manifest.json"):
  m=read(f)
  if m.get("identity",{}).get("cc")!=cap:continue
  cache.verify_build(f.parent,m);result.append((f.parent,m))
 return result

def probe_remote(ssh,remote,name,send,check,wait):
 f=shlex.quote(remote+"/"+name)
 command="if test -f "+f+" && test ! -L "+f+"; then printf 'final '; stat -c %s "+f+"; sha256sum "+f+"; elif test -f "+f+".part && test ! -L "+f+".part; then printf 'partial '; stat -c %s "+f+".part; else printf 'absent 0'; fi"
 while True:
  check()
  try:return send(ssh,command,timeout=180,phase="verify target public cache offset").decode().splitlines()
  except vast.TransientCloudUnavailable:wait(2)

def upload(ssh,remote,name,file,sha,send,check,wait,progress):
 """Idempotent offset-bound writes, exact chunk SHA and complete readback."""
 file=Path(file);size=file.stat().st_size
 if not verified(file,sha,size):raise ValueError("Local public artifact cache changed")
 f=shlex.quote(remote+"/"+name);state=probe_remote(ssh,remote,name,send,check,wait)
 kind,n=state[0].split();n=int(n)
 if kind=="final":
  if n!=size or state[1].split()[0]!=sha:raise ValueError("Target public cache artifact differs")
  return
 if n>size:raise ValueError("Target public cache partial is longer than the verified artifact")
 offset=n if n==size else n//CHUNK*CHUNK
 with file.open("rb") as stream:
  stream.seek(offset)
  while offset<size:
   check();data=stream.read(min(CHUNK,size-offset));length=len(data);end=offset+length;chunksha=hashlib.sha256(data).hexdigest()
   # Each received chunk is verified before append. If SSH died after append
   # but before ACK, verify the exact already-present bytes and acknowledge.
   cmd=("set -eu; f="+f+"; mkdir -p \"$(dirname \"$f\")\"; test ! -L \"$f.part\"; test ! -L \"$f.chunk\"; "
        "cat > \"$f.chunk\"; test \"$(stat -c %s \"$f.chunk\")\" = "+str(length)+"; "
        "test \"$(sha256sum \"$f.chunk\" | cut -d' ' -f1)\" = "+chunksha+"; "
        "n=0; if test -f \"$f.part\"; then n=$(stat -c %s \"$f.part\"); fi; "
        "if test \"$n\" = "+str(end)+"; then test \"$(dd if=\"$f.part\" bs=1M iflag=skip_bytes,count_bytes skip="+str(offset)+" count="+str(length)+" status=none | sha256sum | cut -d' ' -f1)\" = "+chunksha+"; "
        "else test \"$n\" -ge "+str(offset)+"; test \"$n\" -lt "+str(end)+"; truncate -s "+str(offset)+" \"$f.part\"; cat \"$f.chunk\" >> \"$f.part\"; sync -f \"$f.part\"; fi; rm \"$f.chunk\"; printf ok")
   while True:
    check()
    try:
     if send(ssh,cmd,data,timeout=180,phase="upload public SenseNova cache chunk").strip()!=b"ok":raise ValueError("Target public chunk acknowledgement differs")
     break
    except vast.TransientCloudUnavailable:wait(2)
   offset=end;progress(name,offset,size)
 # Ambiguous final rename is safe: verify whichever exact file exists.
 cmd=("set -eu; f="+f+"; if test -f \"$f\" && test ! -L \"$f\"; then p=\"$f\"; else p=\"$f.part\"; fi; "
      "test ! -L \"$p\"; test \"$(stat -c %s \"$p\")\" = "+str(size)+"; test \"$(sha256sum \"$p\" | cut -d' ' -f1)\" = "+sha+"; "
      "if test \"$p\" != \"$f\"; then mv \"$p\" \"$f\"; fi; printf verified")
 while True:
  check()
  try:
   if send(ssh,cmd,timeout=180,phase="verify public cache destination").strip()!=b"verified":raise ValueError("Target public artifact verification missing")
   break
  except vast.TransientCloudUnavailable:wait(2)

def install(data,ssh,remote,compute_cap,*,send,check,wait,progress,include_weights=True):
 """Use verified public immutable weights on any GPU; ABI builds are optional."""
 sent=[]
 with lock(data) as lk:
  fcntl.flock(lk,fcntl.LOCK_SH)
  for name,sha in (WEIGHTS.items() if include_weights else ()):
   f=weight_file(data,sha)
   if not f.exists():continue
   upload(ssh,remote,name,f,sha,send,check,wait,progress);sent.append(name)
  for folder,manifest in candidates(data,compute_cap):
   prefix="public-cache/builds/"+manifest["key"]+"/"
   for name,r in manifest["artifacts"].items():
    upload(ssh,remote,prefix+name,folder/name,r["sha256"],send,check,wait,progress);sent.append(prefix+name)
   f=folder/"manifest.json";upload(ssh,remote,prefix+"manifest.json",f,cache.digest(f),send,check,wait,progress);sent.append(prefix+"manifest.json")
 return sent

def qualified(proof):
 capacity=proof.get("fullArticulationCapacity")
 if not (proof.get("fixturePass") is True and proof.get("gpuAttributionConfirmed") is True and proof.get("sameWorkerAllCalls") is True and isinstance(capacity,list)):
  raise ValueError("Destination did not pass actual full public CUDA qualification")
 by_kind={r.get("kind"):r for r in capacity}
 fixture=read(Path(__file__).parent/"tests/fixtures/sensenova_public_room_capacity.json")["fullArticulation"]
 for expected in [fixture,*fixture.get("additionalStages",[])]:
  r=by_kind.get(expected["kind"],{})
  fields=("objectCount","physicalActionCount","imageDimensions","jointCount","jointAxisCount","faceChannelCount","tactileProbeCount","serializedStateBytes","choiceCount")
  if any(r.get(k)!=expected[k] for k in fields if k in expected) or r.get("fixtureSha256")!=hashlib.sha256(json.dumps(expected["payload"],ensure_ascii=False).encode()).hexdigest():
   raise ValueError("Destination full public fixture identity differs")
  if not all(isinstance(r.get(k), (int,float)) and r[k]>0 for k in ("nativeInputTokens","splitInputTokens","sampledDevicePeakMiB")):
   raise ValueError("Destination lacks full-token and actual peak memory proof")
 return proof

def retire_source(data,key,instance,destination,proof):
 """Existing controller's durable stop marker; only after independently qualified destination."""
 qualified(proof)
 p=Path(data)/"sensenova-decision"/"runs"/check_id(key);row=read(p/"vast-lease.json")
 if row.get("id")!=instance or key==destination:raise ValueError("Source migration identity changed")
 if vast.shared_stop_fact(vast.Settings(data)):raise vast.CloudUnavailable("Shared $1 rental budget stop")
 if row.get("state")=="released" or (p/"stop").exists():return dict(sourceSession=key,sourceInstance=instance,destination=destination,alreadyRetiring=True)
 if row.get("state")!="active":raise ValueError("Source rental has unresolved identity")
 # The source supervisor already recognizes this marker and releases only its
 # own exact contract. Never issue an unverified provider destroy from here.
 try:
  fd=os.open(p/"stop",os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 except FileExistsError:return dict(sourceSession=key,sourceInstance=instance,destination=destination,alreadyRetiring=True)
 with os.fdopen(fd,"w") as out:
  json.dump(dict(reason="verified public migration completed",destination=destination,sourceInstance=instance,at=time.time()),out);out.flush();os.fsync(out.fileno())
 return dict(sourceSession=key,sourceInstance=instance,destination=destination,retireRequestedAt=time.time())
