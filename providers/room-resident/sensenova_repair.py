"""Durable owner-authorized repair requests for an existing SenseNova lease.

No rental creation, vendor source edits, model/dataset transfers, or execution
of commands supplied by a remote receipt. All repairs are committed public
owned files, authorized explicitly via the local owner maintenance CLI.
"""
import argparse,fcntl,hashlib,io,json,os,re,subprocess,tarfile,time,uuid
from pathlib import Path
from mflux_jobs import atomic_json,check_id

GOLD_REF="refs/heads/feature/room-resident-v2"
PREFIX="providers/room-resident/"
RELEASE_RECEIPT="sensenova-source-release.json"
CONTROLLER_FILES=("remote_sensenova.py","sensenova_repair.py","vast_compute.py","vast_watchdog.py","sensenova_migrate.py")
ATTEMPT=re.compile(r"[a-f0-9]{32}\Z")
STAGE=re.compile(r"[a-z][a-z0-9-]*\Z")

class RepairRejected(ValueError):pass

def sha(data):return hashlib.sha256(data).hexdigest()
def canon(value):return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()

def git(repo,*args,binary=False):
    r=subprocess.run(["git","-C",str(repo),*args],capture_output=True)
    if r.returncode:raise RepairRejected("Could not verify committed SenseNova source: "+args[0])
    return r.stdout if binary else r.stdout.decode().strip()

def verified_source(repo,commit,files,*,remote_tip=None,verify_worktree=False):
    """Verify exact bytes from a pushed commit, never trust working-tree changes."""
    repo=Path(git(repo,"rev-parse","--show-toplevel")).resolve()
    if not isinstance(commit,str) or not re.fullmatch(r"[a-f0-9]{40}",commit):raise RepairRejected("Supply the exact committed source SHA")
    if git(repo,"rev-parse","--verify",commit+"^{commit}")!=commit:raise RepairRejected("Source commit identity mismatch")
    origin=git(repo,"remote","get-url","origin")
    # Identity is the repository, not an expiring embedded credential.
    from urllib.parse import urlsplit
    if "://" in origin:
        u=urlsplit(origin)
        identity=(u.hostname or "").casefold()+(":"+str(u.port) if u.port else "")+u.path.rstrip("/")
    elif re.fullmatch(r"(?:[^@/]+@)?[^:/]+:.+",origin):
        host,path=origin.split(":",1);identity=host.rsplit("@",1)[-1].casefold()+"/"+path.lstrip("/").rstrip("/")
    else:identity=str((repo/origin).resolve())
    origin_hash=sha(identity.removesuffix(".git").encode())
    if remote_tip is None:
        rows=git(repo,"ls-remote","origin",GOLD_REF).splitlines()
        if len(rows)!=1 or rows[0].split()[1]!=GOLD_REF:raise RepairRejected("Could not verify pushed gold source")
        remote_tip=rows[0].split()[0]
    if not re.fullmatch(r"[a-f0-9]{40}",remote_tip):raise RepairRejected("Invalid verified remote source identity")
    git(repo,"merge-base","--is-ancestor",commit,remote_tip)
    data={}
    for name in files:
        if not isinstance(name,str) or Path(name).is_absolute() or ".." in Path(name).parts:raise RepairRejected("Invalid owned source path")
        content=git(repo,"show",commit+":"+PREFIX+name,binary=True)
        if verify_worktree and (repo/PREFIX/name).read_bytes()!=content:raise RepairRejected("Uncommitted owned source bytes: "+name)
        data[name]=content
    manifest={"repo":str(repo),"commit":commit,"remoteTip":remote_tip,"originSha256":origin_hash,
              "files":{name:sha(content) for name,content in data.items()}}
    return manifest,data

def source_bundle(module_path,files):
    # Live Room can deploy committed file overlays without checking out the
    # entire repository. An explicit owner deployment receipt attests that
    # release; its claims are never trusted without comparing running bytes.
    directory=Path(module_path).resolve().parent
    receipt=directory/RELEASE_RECEIPT
    if receipt.exists():
        try:release=json.loads(receipt.read_text())
        except (OSError,ValueError) as error:raise RepairRejected("Invalid SenseNova source deployment receipt") from error
        if (not isinstance(release,dict) or release.get("schema")!=1 or not isinstance(release.get("repo"),str)
                or not Path(release["repo"]).is_absolute() or not isinstance(release.get("commit"),str)):
            raise RepairRejected("Invalid SenseNova source deployment receipt")
        repo=Path(release["repo"]);commit=release["commit"]
    else:
        repo=directory.parents[1];commit=git(repo,"rev-parse","HEAD")
    expected=tuple(dict.fromkeys([*files,*CONTROLLER_FILES]))
    manifest,contents=verified_source(repo,commit,expected)
    for name,content in contents.items():
        try:running=(directory/name).read_bytes()
        except OSError as error:raise RepairRejected("Missing deployed owned source: "+name) from error
        if running!=content:raise RepairRejected("Running SenseNova source differs from verified pushed release: "+name)
    manifest["controllerFiles"]={name:manifest["files"][name] for name in CONTROLLER_FILES}
    manifest["files"]={name:manifest["files"][name] for name in files}
    return manifest,archive({name:contents[name] for name in files})

def archive(contents):
    stream=io.BytesIO()
    with tarfile.open(fileobj=stream,mode="w") as tar:
        for name,content in sorted(contents.items()):
            member=tarfile.TarInfo(name);member.size=len(content);member.mode=0o644
            tar.addfile(member,io.BytesIO(content))
    return stream.getvalue()

def inspect_failure(receipt,attempt,allowed_stages,transfer_stages=()):
    if not isinstance(receipt,dict) or receipt.get("schema")!=1 or receipt.get("attempt")!=attempt:
        raise RepairRejected("Repairable receipt does not match the current bootstrap attempt")
    kind=receipt.get("kind","owned-stage")
    stages=transfer_stages if kind=="transfer-interruption" else allowed_stages if kind=="owned-stage" else ()
    if receipt.get("stage") not in stages or not STAGE.fullmatch(str(receipt.get("stage",""))):
        raise RepairRejected("No recognized owned-stage or public transfer repairable receipt")
    if type(receipt.get("exitCode")) is not int or receipt["exitCode"]==0:
        raise RepairRejected("Repairable stage did not report a failure")
    if type(receipt.get("failedAt")) not in (int,float):raise RepairRejected("Missing stage failure timestamp")
    return {k:receipt[k] for k in ("schema","attempt","stage","exitCode","failedAt")} | {"kind":kind}

def _load(path):return json.loads(Path(path).read_text())

def request_repair(data,session_id,repo,commit,files):
    from vast_compute import Settings,shared_stop_fact
    session_id=check_id(session_id);path=Path(data)/"sensenova-decision"/"runs"/session_id
    if not path.is_dir():raise RepairRejected("Unknown SenseNova rental session")
    with (path/"repair-admission.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=_load(path/"session.json");lease=_load(path/"vast-lease.json")
        if state.get("status")!="repair-needed" or lease.get("state")!="active" or lease.get("id")!=state.get("instanceId"):
            raise RepairRejected("This exact rental is not currently holding an owned-stage failure")
        if (path/"stop").exists() or shared_stop_fact(Settings(data)) or time.time()>=lease["deadline"]:raise RepairRejected("Rental has a recorded stop or authorized session end")
        failure=state.get("repairableFailure",{});source=state.get("sourceManifest",{})
        if not ATTEMPT.fullmatch(str(failure.get("attempt",""))) or not STAGE.fullmatch(str(failure.get("stage",""))):
            raise RepairRejected("No valid held attempt/stage")
        # One pending explicit repair per held attempt. A rejected repair can
        # be corrected and a new request explicitly submitted.
        spool=path/"repair-requests";spool.mkdir(mode=0o700,exist_ok=True)
        for f in spool.glob("*/request.json"):
            existing=_load(f);result=f.parent/"result.json"
            if existing.get("failedAttempt")==failure["attempt"] and (not result.exists() or _load(result).get("status")=="applying"):
                raise RepairRejected("A repair for this attempt is already pending")
        manifest,contents=verified_source(repo,commit,files)
        if manifest["originSha256"]!=source.get("originSha256"):raise RepairRejected("Repair source is not the original authorized repository")
        changed={name:content for name,content in contents.items() if manifest["files"][name]!=source.get("files",{}).get(name)}
        payload=archive(changed);request_id=uuid.uuid4().hex;directory=spool/request_id;directory.mkdir(mode=0o700)
        request={"schema":1,"requestId":request_id,"sessionId":session_id,"instanceId":lease["id"],
                 "failedAttempt":failure["attempt"],"stage":failure["stage"],"kind":failure.get("kind","owned-stage"),"newAttempt":uuid.uuid4().hex,
                 "source":manifest,"changedFiles":{name:sha(content) for name,content in changed.items()},
                 "archiveSha256":sha(payload),"requestedAt":time.time()}
        (directory/"owned-repair.tar").write_bytes(payload)
        atomic_json(directory/"request.json",request)
        return request

def verify_request(directory,state,files):
    directory=Path(directory);request=_load(directory/"request.json")
    failure=state["repairableFailure"]
    if request.get("schema")!=1 or request.get("requestId")!=directory.name or not ATTEMPT.fullmatch(directory.name):
        raise RepairRejected("Invalid explicit repair request identity")
    if (request.get("sessionId")!=state["id"] or request.get("instanceId")!=state["instanceId"] or
            request.get("failedAttempt")!=failure["attempt"] or request.get("stage")!=failure["stage"] or request.get("kind","owned-stage")!=failure.get("kind","owned-stage") or
            not ATTEMPT.fullmatch(str(request.get("newAttempt",""))) or request["newAttempt"]==failure["attempt"]):
        raise RepairRejected("Repair request does not match this held rental/attempt/stage")
    source=request.get("source",{});original=state["sourceManifest"]
    if source.get("originSha256")!=original["originSha256"]:raise RepairRejected("Repair origin mismatch")
    verified,contents=verified_source(source["repo"],source["commit"],files,remote_tip=source["remoteTip"])
    if verified!=source:raise RepairRejected("Verified committed repair manifest mismatch")
    changed={name:source["files"][name] for name in files if source["files"][name]!=original["files"].get(name)}
    if request.get("changedFiles")!=changed:raise RepairRejected("Repair changed-file set does not match the owned committed source")
    payload=(directory/"owned-repair.tar").read_bytes()
    if sha(payload)!=request["archiveSha256"]:raise RepairRejected("Repair archive hash mismatch")
    with tarfile.open(fileobj=io.BytesIO(payload),mode="r:") as tar:
        members=tar.getmembers()
        if len(members)!=len(changed) or {m.name for m in members}!=set(changed) or any(not m.isfile() for m in members):
            raise RepairRejected("Unexpected repair archive member")
        for member in members:
            if tar.extractfile(member).read()!=contents[member.name]:raise RepairRejected("Repair member differs from committed bytes")
    return request,payload

# This owned transaction is deliberately independent of the bootstrap
# implementation: archive only attempt markers, never native build/weights/stages.
REMOTE_APPLY=r"""import fcntl,hashlib,io,json,os,pathlib,re,sys,tarfile
root=pathlib.Path.cwd().resolve();rid=sys.argv[1];expected=sys.argv[2]
lock=(root/".repair-apply.lock").open("a+");fcntl.flock(lock,fcntl.LOCK_EX)
def require(condition,message):
    if not condition:raise ValueError(message)
require(re.fullmatch(r"[a-f0-9]{32}",rid),"invalid repair ID")
d=root/"repairs"/rid
def sha(b):return hashlib.sha256(b).hexdigest()
def load(p):return json.loads(p.read_text())
manifest_bytes=(d/"manifest.json").read_bytes()
require(sha(manifest_bytes)==expected,"repair manifest digest mismatch")
m=json.loads(manifest_bytes)
require(m["requestId"]==rid and re.fullmatch(r"[a-f0-9]{32}",m["failedAttempt"]) and re.fullmatch(r"[a-f0-9]{32}",m["newAttempt"]),"invalid attempt identity")
require(re.fullmatch(r"[a-z][a-z0-9-]*",m["stage"]),"invalid stage")
all_files=m["files"];changed=m["changedFiles"]
require(set(changed)<=set(all_files),"unexpected changed source path")
for name in all_files:
    p=pathlib.Path(name)
    require(not p.is_absolute() and ".." not in p.parts and p.parts and (root/p).resolve().is_relative_to(root),"invalid owned source path")
    require(re.fullmatch(r"[a-f0-9]{64}",all_files[name]),"invalid source digest")
def full_verify():
    for name,digest in all_files.items():
        p=root/name
        require(p.is_file() and not p.is_symlink() and sha(p.read_bytes())==digest,"owned source mismatch: "+name)
applied=d/"applied.json"
if applied.exists():
    a=load(applied);require(a["requestId"]==rid and a["newAttempt"]==m["newAttempt"],"applied repair identity mismatch")
    full_verify();print(json.dumps(a));sys.exit(0)
payload=(d/"owned-repair.tar").read_bytes()
require(sha(payload)==m["archiveSha256"],"repair archive digest mismatch")
with tarfile.open(fileobj=io.BytesIO(payload),mode="r:") as tar:
    entries=tar.getmembers()
    require(len(entries)==len(changed) and {x.name for x in entries}==set(changed) and all(x.isfile() for x in entries),"unexpected repair archive member")
    content={x.name:tar.extractfile(x).read() for x in entries}
for name,b in content.items():require(sha(b)==changed[name]==all_files[name],"repair member mismatch")
for name,digest in all_files.items():
    if name not in changed:
        p=root/name
        require(p.is_file() and not p.is_symlink() and sha(p.read_bytes())==digest,"unchanged owned source drift: "+name)
arch=root/"attempts"/m["failedAttempt"]
failure=(root/"repairable.json") if (root/"repairable.json").exists() else arch/"repairable.json"
done=(root/"done") if (root/"done").exists() else arch/"done"
require(failure.is_file() and done.is_file(),"held stage has no terminal receipt")
f=load(failure)
require(f["schema"]==1 and f["attempt"]==m["failedAttempt"] and f["stage"]==m["stage"] and f.get("kind","owned-stage")==m.get("kind","owned-stage") and int(f["exitCode"])!=0 and int(done.read_text().strip())!=0,"held stage receipt mismatch")
arch.mkdir(parents=True,exist_ok=True)
for name in ("repairable.json","done","ready.json","bootstrap.log","bootstrap.pid","bootstrap-started"):
    current=root/name;dst=arch/name
    if current.exists():
        require(not dst.exists(),"attempt marker conflict: "+name)
        os.replace(current,dst)
for name,b in content.items():
    p=root/name;p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_name(p.name+"."+rid+".tmp")
    tmp.write_bytes(b);os.replace(tmp,p)
full_verify()
a={"requestId":rid,"newAttempt":m["newAttempt"],"sourceCommit":m["sourceCommit"],"stage":m["stage"],"sourceVerified":True}
tmp=applied.with_suffix(".tmp");tmp.write_text(json.dumps(a));os.replace(tmp,applied)
print(json.dumps(a))
"""

def remote_manifest(request):
    return {k:request[k] for k in ("requestId","failedAttempt","newAttempt","stage","kind","changedFiles","archiveSha256")} | {
        "sourceCommit":request["source"]["commit"],"files":request["source"]["files"]}

def cli():
    import remote_sensenova as remote
    p=argparse.ArgumentParser(description="Explicit owner repair of the held SenseNova rental; never creates a rental.")
    p.add_argument("data",type=Path);p.add_argument("--session",required=True);p.add_argument("--repo",type=Path,required=True);p.add_argument("--commit",required=True)
    a=p.parse_args();r=request_repair(a.data,a.session,a.repo,a.commit,remote.PUBLIC_BUNDLE)
    print(json.dumps({k:r[k] for k in ("requestId","sessionId","instanceId","failedAttempt","stage","newAttempt","changedFiles")}))
if __name__=="__main__":cli()
