"""Repeat the verified neutral lease comparison on the owner Mac.

Use only an approved, already-active rental and its current owner catalog.
The live endpoint must already contain the pinned baseline Node runtime and
the 20-file closure. No rentals or live releases are created by this file.

Run from a fresh temporary directory with two provider roots x and y.
Archive x from eff8448953094e17cfc939e1eb1194807bf2d5d2. For y, apply only
the web/textile_contact.js and web/textile_physics.js patches between
cf0918a28073194963129661afb629d7e2b993fb and cb767bcefa5447e13d50f425d54249f6b1d9c46f
to that same archive. Copy benchmarks/textile_session_fixture.mjs from cf0918a2
to each root if absent. Set up matching Node dependencies (three 0.180.0).
Export DATA pointing to the owner's Room data directory and CATALOG pointing
to its vast-compute/textile-session-runtime. Run with python3.11 -B.

Only the neutral fixture and the content-addressed executable dependencies of
the trusted data-plane worker cross the network. The temporary overlay is
removed after the comparison. A missing cleanup receipt requires inspection
of the recorded digest before another run. Remove only your own local temporary
directory after retaining remote.jsonl.
"""
if not __debug__:
    raise RuntimeError("Qualification checks require assertions")
# Run inside a fresh isolated Mac directory with x (installed source archive), y (same with verified overlay), both with Node dependencies
import os,sys,pathlib,json,hashlib,subprocess,tarfile,time,shlex
P=pathlib.Path
sys.path.insert(0,str(P("x").resolve()))
import rental_cpu as cpu, vast_compute as vast
from textile_session_placement import Placement
from textile_session import Coordinator
def sha(b):return hashlib.sha256(b).hexdigest()
def dump(o):return json.dumps(o,separators=(',',':'),sort_keys=True).encode()
catalog=P(os.environ["CATALOG"]);data=P(os.environ['DATA']);r=json.loads((catalog/'release.json').read_bytes());m=json.loads((catalog/'manifest.json').read_bytes())
assert r['kernel']==sha(dump(m['files'])) and sha((catalog/'manifest.json').read_bytes())==r['bundle']
for t in ('x','y'):
 f={n:sha((P(t)/n).read_bytes()) for n in m['files']}
 delta={n:h for n,h in f.items() if h!=m['files'][n]}
 print(t,delta,sha(dump(f)))
 assert delta==({} if t=='x' else {'web/textile_contact.js':'4bea2f999203bc7540ad15d0d701ac10c5dd3b65f8d28f63789fc4c702e763fd','web/textile_physics.js':'97e1757cc0afacd4f1c3b94dba74b02e6494e4288056e8860e6960ab0b443f36'})
 assert sha((P(t)/'textile_session_install.py').read_bytes())==r['installer_sha256']

assert m["kernel"]=="22a55a71c6671b9b3a5cd7130ddcce06cdad9d92e2b2abafdea66edb48c1cdb0"
settings=vast.Settings(data)
hosts=cpu.inventory(settings)
assert hosts,"No available existing rental"
host=hosts[0]
candidate=P("isolated-catalog");candidate.mkdir(mode=0o700)
overlay=dict(m,files=f,kernel=sha(dump(f)),qualification={"overlay":"cb767bcefa5447e13d50f425d54249f6b1d9c46f","base":"cf0918a28073194963129661afb629d7e2b993fb","scope":"isolated-neutral-fold-170bf990"})
manifest=dump(overlay)
(candidate/"manifest.json").write_bytes(manifest)
archive=candidate/"bundle.tar.gz"
with tarfile.open(archive,"x:gz",dereference=True) as tf:
 tf.add(candidate/"manifest.json",arcname="manifest.json")
 for name in f:tf.add(P("y")/name,arcname=name,recursive=False)
bundle=sha(manifest)
(candidate/"release.json").write_bytes(dump(dict(r,bundle=bundle,kernel=overlay["kernel"],archive_sha256=sha(archive.read_bytes()))))
assert bundle!=r["bundle"]
def check_remote(remove=False):
 assert cpu.current(settings,host)
 path="/workspace/biome-rental-cpu-runtime/textile/"+bundle
 script=f"""import pathlib,hashlib,os,shutil,json
if not __debug__:raise RuntimeError('Qualification checks require assertions')
p=pathlib.Path({path!r});os.nice(19)
if {remove!r} and p.exists():
 assert not p.is_symlink() and hashlib.sha256((p/'manifest.json').read_bytes()).hexdigest()==p.name
 assert json.loads((p/'manifest.json').read_bytes())['qualification']['scope']=='isolated-neutral-fold-170bf990'
 shutil.rmtree(p)
print(json.dumps(dict(absent=not p.exists(),node=(p.parent.parent/'node-v24.22.2-linux-x64/node').is_file())))"""
 q=json.loads(vast.run_ssh(vast.ssh_args(host.instance,settings),"python3 -B -c "+shlex.quote(script),data=b"",timeout=20))
 assert q["absent"] and q["node"]
check_remote()
def run(t):
 cat=catalog if t=="x" else candidate
 p=Placement(settings,P(t),cat,memory_bytes=r['memory_bytes'],pids=r['pids'],timeout=r['transport_timeout_s'])
 assert p.exact
 at=time.perf_counter()
 p._stage(host)
 assert host.key in p.prepared,"Spare CPU or exact staging unavailable"
 stageS=time.perf_counter()-at
 raw=json.loads(subprocess.check_output(["node","benchmarks/textile_session_fixture.mjs","6"],cwd=t))
 assert len(raw["asset"]["meshes"])==1
 rows=[]
 at=time.perf_counter()
 c=Coordinator(raw["asset"],p.kernel,p.local,p.remote,body_frame="fold-body-0",checkpoint_frames=r['checkpoint_frames'],remote_only=True)
 try:
  initS=time.perf_counter()-at
  for i,x in enumerate(raw["inputs"]):
   res=c.advance(x,geometry=False)
   assert res["seq"]==i+1 and res["stateHash"]==c.state_hash and res["acceptedSeconds"]==raw["dt"] and c.mode=="remote"
   rows.append(dict(seq=i+1,hash=c.state_hash,acceptedSeconds=res["acceptedSeconds"],reportHash=sha(dump(res["report"])),sensoryHash=sha(dump(res["sensory"])),substeps=res["report"]["substeps"],retries=res["report"]["retries"]))
  record=dict(variant=t,bundle=p.bundle,kernel=p.kernel,stageS=stageS,initializationS=initS,spare=c.channel.placement_limits,frames=rows,stats=c.stats)
  with open("remote.jsonl","a") as log:print(json.dumps(record),file=log)
  print(t,[int(s['computeMs']) for s in c.stats if s['kind']=='frame'])
 finally:c.close()
 return rows
try:
 a=run("x")
 b=run("y")
 assert a==b
finally:
 check_remote(remove=True)
 print('Ephemeral catalog removal verified')
