"""Stage verified owner code for a future native checkpoint restart.

The active Python interpreter never changes. Its next normal launcher
reads an atomic version pointer, leaving model/data/checkpoint paths intact.
"""
from __future__ import annotations
import hashlib,io,json,shlex,tarfile
from pathlib import Path

FILES=("mflux_checkpoint_runner.py","mflux_cuda_runtime.py","mflux_training_runtime.py","mflux_warm_start.py","mflux_jobs.py")
MANIFEST="release-manifest.json"

def digest(data):return hashlib.sha256(data).hexdigest()

def release_bundle(source):
    content={name:(Path(source)/name).read_bytes() for name in FILES}
    manifest={name:digest(data) for name,data in content.items()}
    identity=digest(json.dumps(manifest,sort_keys=True,separators=(',',':')).encode())
    content[MANIFEST]=json.dumps(manifest,sort_keys=True).encode()
    buffer=io.BytesIO()
    with tarfile.open(fileobj=buffer,mode='w') as tar:
        for name,data in sorted(content.items()):
            info=tarfile.TarInfo(name);info.size=len(data);info.mode=0o600
            tar.addfile(info,io.BytesIO(data))
    return identity,buffer.getvalue()

DISPATCHER = """# Owner training runtime release dispatcher, schema 1.
import hashlib,json,os,re,runpy,sys
from pathlib import Path
root=Path(__file__).resolve().parent
pointer=json.loads((root/'runtime-launcher.json').read_text())
release=pointer['release']
if release=='legacy':
    script=root/'mflux_checkpoint_runner.legacy.py'
    if hashlib.sha256(script.read_bytes()).hexdigest()!=pointer['legacySha256']:
        raise RuntimeError('Legacy training launcher integrity differs')
    sys.path.insert(0,str(root))
else:
    if not re.fullmatch(r'[a-f0-9]{64}',release):raise RuntimeError('Invalid training runtime release')
    folder=root/'runtime-releases'/release
    manifest=json.loads((folder/'release-manifest.json').read_text())
    if hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()).hexdigest()!=release:
        raise RuntimeError('Training runtime release manifest differs')
    for name,sha in manifest.items():
        if Path(name).name!=name or hashlib.sha256((folder/name).read_bytes()).hexdigest()!=sha:
            raise RuntimeError('Training runtime release file integrity differs')
    script=folder/'mflux_checkpoint_runner.py';sys.path.insert(0,str(folder))
os.environ['ROOM_TRAINING_RUNTIME_RELEASE']=release
runpy.run_path(str(script),run_name='__main__')
"""

# A standalone standard-library operation on the assigned rental, never
# edits model/dataset/checkpoint directories. It validates the exact tar
# bytes and each member before atomically selecting a future release.
REMOTE_STAGE = r"""
import hashlib,io,json,os,re,sys,tarfile,tempfile,shutil
from pathlib import Path
root=Path(sys.argv[1]);identity=sys.argv[2];archive_sha=sys.argv[3];rollback=sys.argv[4]=='rollback'
pointer_path=root/'runtime-launcher.json';launcher=root/'mflux_checkpoint_runner.py'
legacy=root/'mflux_checkpoint_runner.legacy.py';release_root=root/'runtime-releases'
def hash_bytes(b):return hashlib.sha256(b).hexdigest()
def replace(path,content):
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.'+path.name+'-')
    try:
        with os.fdopen(fd,'wb') as f:f.write(content);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)
if not (root/'launch.lock').is_file() or not launcher.is_file():raise RuntimeError('Native training launcher has not started')
old=json.loads(pointer_path.read_text()) if pointer_path.exists() else None
dispatcher=__DISPATCHER__
if rollback:
    if not old or not old.get('previous'):raise RuntimeError('No prior runtime release')
    candidate=old['previous']
    if candidate!='legacy' and (not re.fullmatch(r'[a-f0-9]{64}',candidate) or not (release_root/candidate/'release-manifest.json').is_file()):raise RuntimeError('Prior runtime release unavailable')
    if launcher.read_bytes()!=dispatcher:raise RuntimeError('Runtime dispatcher integrity differs')
    pointer=dict(old,release=candidate,previous=old['release'])
    replace(pointer_path,json.dumps(pointer,sort_keys=True).encode())
    print(json.dumps(pointer));sys.exit()
if not re.fullmatch(r'[a-f0-9]{64}',identity):raise RuntimeError('Invalid release identity')
raw=sys.stdin.buffer.read()
if hash_bytes(raw)!=archive_sha:raise RuntimeError('Training runtime bundle integrity differs')
expected=__FILES__
with tarfile.open(fileobj=io.BytesIO(raw),mode='r') as tar:
    members=tar.getmembers()
    if len(members)!=len(expected)+1 or {m.name for m in members}!=set(expected)|{'release-manifest.json'} or not all(m.isfile() for m in members):
        raise RuntimeError('Unexpected training runtime bundle members')
    content={m.name:tar.extractfile(m).read() for m in members}
manifest=json.loads(content['release-manifest.json'])
if set(manifest)!=set(expected) or hash_bytes(json.dumps(manifest,sort_keys=True,separators=(',',':')).encode())!=identity:
    raise RuntimeError('Training runtime release identity differs')
if any(hash_bytes(content[n])!=manifest[n] for n in expected):raise RuntimeError('Training runtime source integrity differs')
release_root.mkdir(mode=0o700,exist_ok=True)
dest=release_root/identity
if not dest.exists():
    tmp=Path(tempfile.mkdtemp(prefix='.release-',dir=release_root))
    try:
        for name,value in content.items():replace(tmp/name,value)
        os.replace(tmp,dest)
    finally:
        if tmp.exists():shutil.rmtree(tmp)
elif (dest/'release-manifest.json').read_bytes()!=content['release-manifest.json'] or any(hash_bytes((dest/n).read_bytes())!=sha for n,sha in manifest.items()):
    raise RuntimeError('Existing runtime release integrity differs')
if old and old.get('release')==identity:
    if launcher.read_bytes()!=dispatcher:
        if hash_bytes(launcher.read_bytes())!=old.get('legacySha256'):raise RuntimeError('Runtime dispatcher integrity differs')
        replace(launcher,dispatcher)
    print(json.dumps(old));sys.exit()
if not old:
    # Keep original owner launcher as a code-only rollback path. Other
    # imported files in the legacy root remain untouched.
    if legacy.exists() and legacy.read_bytes()!=launcher.read_bytes():raise RuntimeError('Legacy launcher integrity differs')
    if not legacy.exists():replace(legacy,launcher.read_bytes())
    old={'release':'legacy','legacySha256':hash_bytes(legacy.read_bytes())}
elif launcher.read_bytes()!=dispatcher:
    raise RuntimeError('Runtime dispatcher integrity differs')
pointer={'release':identity,'previous':old['release'],'legacySha256':old['legacySha256']}
replace(pointer_path,json.dumps(pointer,sort_keys=True).encode())
if launcher.read_bytes()!=dispatcher:replace(launcher,dispatcher)
print(json.dumps(pointer))
""".replace('__DISPATCHER__',repr(DISPATCHER.encode())).replace('__FILES__',repr(FILES))

def stage_training_release(jobs,job,*,rollback=False,source=None):
    from vast_compute import Client,Settings,REMOTE,run_ssh,ssh_args,CloudUnavailable
    settings=Settings(jobs.data);path=jobs.folder(job['id']);receipt=path/'vast-lease.json'
    if not receipt.is_file():raise CloudUnavailable('Training rental has no release receipt')
    row=json.loads(receipt.read_text())
    if row.get('state')!='active' or not row.get('id'):raise CloudUnavailable('Training rental is not active')
    matches=[x for x in Client(settings).instances(fresh=False) if x.get('id')==row['id'] and x.get('label')==row['label']]
    if len(matches)!=1:raise CloudUnavailable('Training rental identity could not be verified')
    identity,bundle=release_bundle(source or Path(__file__).parent) if not rollback else ('','')
    remote=REMOTE+'/'+job['id']
    arguments=[remote,identity,digest(bundle) if not rollback else '', 'rollback' if rollback else 'stage']
    cmd='python3 -c '+shlex.quote(REMOTE_STAGE)+' '+' '.join(shlex.quote(v) for v in arguments)
    result=json.loads(run_ssh(ssh_args(matches[0],settings),cmd,data=bundle if not rollback else b''))
    if not rollback and result.get('release')!=identity:raise CloudUnavailable('Staged training runtime release differs')
    current=json.loads(receipt.read_text())
    if row.get('id')!=current.get('id') or current.get('state')!='active':raise CloudUnavailable('Training rental changed while staging runtime')
    return dict(result,leaseId=row['id'])
