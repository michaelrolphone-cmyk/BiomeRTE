"""Private enrolled qualification: read-only prepare, isolated run, cleanup."""
import hashlib,json,os,pathlib,re,shutil,subprocess,tempfile,urllib.request,time,sys
HERE=pathlib.Path(__file__).resolve().parents[1]
DATA=pathlib.Path.home()/".local/share/biome-room/data"
PREFIX="accepted-rollback-private-"
def require(ok,stage):
    if not ok:raise RuntimeError(stage)
def request(route,role):
    token=(DATA/(role+".token")).read_text().strip()
    req=urllib.request.Request("http://127.0.0.1:18765"+route,headers={"Authorization":"Bearer "+token})
    with urllib.request.urlopen(req,timeout=60) as stream:return json.load(stream)
def digest(path):
    with path.open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()
def portrait(state):
    # Match Service.enrolled_portrait's actual catalog selection, not
    # the obsolete default portrait.gz when a release is enrolled.
    wanted=state.get("portraitDigest");models=DATA/"models"
    require(isinstance(wanted,str) and re.fullmatch("[a-f0-9]{64}",wanted),"portrait identity")
    choice=models/"portrait-current.json"
    if choice.exists():
        require(json.loads(choice.read_text()).get("digest")==wanted,"portrait selection changed")
        catalog=json.loads((models/"portrait-versions.json").read_text())
        require(any(isinstance(x,dict) and x.get("digest")==wanted for x in catalog),"portrait not enrolled")
        release=models/"releases"/wanted
        require(release.resolve().parent==(models/"releases").resolve(),"portrait release path")
        path=release/"portrait.gz"
        require(all((release/name).read_text().strip()==wanted for name in ("portrait.sha256","silk.sha256","lips.sha256")),"portrait release marker")
    else:path=models/"portrait.gz"
    require(path.is_file() and not path.is_symlink() and digest(path)==wanted,"portrait bytes mismatch")
    return path
def write_private(path,value):
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,"w") as stream:json.dump(value,stream,separators=(",",":"))
def marker(state):
    return (state.get("roomRevision"),state.get("physicalEpoch"),state.get("actionId"),
            (state.get("_wardrobeCheckpoint") or {}).get("sha256"),
            (state.get("quiltSurface") or {}).get("seq"),(state.get("textiles") or {}).get("seq"))
def guarded_state(paused):
    state=request("/api/state","owner");android=request("/api/sensenova/android","owner")
    require(not any([state.get("actionId"),state.get("moving"),state.get("rendering"),
                    android.get("nativePending"),android.get("manualPending"),android.get("ownerInputBusy")]),"active operation")
    require(not paused or state.get("paused") is True,"maintenance pause absent")
    require(bool(marker(state)[3]),"durable wardrobe absent")
    pack=portrait(state)
    return state,pack
def prepare(prior):
    state,pack=guarded_state(True);row=request("/api/wardrobe-checkpoint","renderer")
    require(row.get("available") is True,"durable accepted wardrobe unavailable")
    cp=row["checkpoint"]
    require(cp["frameElapsed"] is None and cp["sha256"]==marker(state)[3],"not passive accepted marker")
    require(hashlib.sha256(cp["blob"].encode()).hexdigest()==cp["sha256"],"durable bytes mismatch")
    require(marker(request("/api/state","owner"))==marker(state),"owner or accepted boundary changed")
    state["paused"]=prior=="--prior-paused"
    for key in ("residentMind","brain","bpmn","phoneTask","handset","screen","conversation","messages",
                "playSetup","unread","lastRoomOutcome","lastOutcome","last","residentGoal","memory","models"):
        state.pop(key,None)
    root=pathlib.Path(tempfile.mkdtemp(prefix=PREFIX))
    try:
        sp=root/"state.json";wp=root/"wardrobe.json";write_private(sp,state);write_private(wp,row)
        write_private(root/"manifest.json",dict(stateHash=digest(sp),wardrobeHash=digest(wp),portrait=str(pack),
            portraitHash=state["portraitDigest"],checkpoint=cp["sha256"]))
        print(json.dumps({"prepared":str(root),"portraitMatched":True,"checkpoint":cp["sha256"]}),flush=True)
    except BaseException:shutil.rmtree(root);raise
    return root
def own_dir(value):
    root=pathlib.Path(value).resolve()
    require(root.parent==pathlib.Path(tempfile.gettempdir()).resolve() and root.name.startswith(PREFIX),"not a qualification directory")
    if root.exists():require(root.is_dir() and root.stat().st_uid==os.getuid() and root.stat().st_mode&0o077==0,"not private fixture")
    return root
def diagnose(stderr):
    msg=stderr.decode(errors="replace") if isinstance(stderr,bytes) else stderr or ""
    fault=re.search(r"(?m)^(\w*Error)(?: \[([^\]]+)\])?:",msg)
    location=re.search(r"(?:accepted-joint-rollback|body|ivory-cloud|host_checkpoint|textile_local_trial)\.m?js:(\d+):(\d+)",msg)
    category=next((label for label in ("qualification nonfinite scalar","qualification nonfinite typed array","qualification cyclic record","qualification unsupported type","qualification unsupported record","qualification unsupported array view","Invalid string length","Maximum call stack size exceeded","Passive retry input drift","Actual new physical input was suppressed","Exact body rollback failed","Expected actual candidate rejection") if label in msg),None)
    return dict(fault=fault.group(1) if fault else None,fixtureLine=location.group(1) if location else None,category=category)
def execute(root):
    started=time.monotonic()
    try:
        meta=json.loads((root/"manifest.json").read_text());sp=root/"state.json";wp=root/"wardrobe.json";pack=pathlib.Path(meta["portrait"])
        require(digest(sp)==meta["stateHash"] and digest(wp)==meta["wardrobeHash"] and digest(pack)==meta["portraitHash"],"private fixture changed")
        env=dict(os.environ,STATE_PATH=str(sp),WARDROBE_PATH=str(wp),PORTRAIT_PACK=str(pack))
        try:
            r=subprocess.run(["/opt/homebrew/bin/node","--expose-gc","--max-old-space-size=8192",
               "benchmarks/accepted-joint-rollback.mjs"],cwd=HERE,env=env,capture_output=True,text=True,timeout=360)
            lines=r.stdout.splitlines();code=r.returncode;fault=diagnose(r.stderr)
        except subprocess.TimeoutExpired as e:
            lines=(e.stdout.decode(errors="replace") if isinstance(e.stdout,bytes) else e.stdout or "").splitlines();code=124;fault={"fault":"TimeoutExpired"}
        for line in lines:
            try:
                event=json.loads(line)
                if isinstance(event,dict) and event.get("stage") in ("input-verified","enrolled","accepted-parent","rejected-restored","passed"):
                    print(json.dumps({k:v for k,v in event.items() if k in ("stage","rssBytes","poseHash","nativeHash","patternHash","inputHash","phase","passiveInputsIdentical","newOwnerInputChanged","bodyRollbackExact")}),flush=True)
            except (ValueError,TypeError):pass
        print(json.dumps({"exitCode":code,"elapsedSeconds":round(time.monotonic()-started,2),**fault}),flush=True)
        return code
    finally:shutil.rmtree(root)
if __name__=="__main__":
    try:
        args=sys.argv[1:]
        if args==["--preflight"]:
            state,pack=guarded_state(False);print(json.dumps({"portraitMatched":True,"portraitBytes":pack.stat().st_size,"checkpoint":marker(state)[3]}));sys.exit(0)
        if len(args)==2 and args[0]=="--cleanup":
            root=own_dir(args[1]);shutil.rmtree(root,ignore_errors=True);sys.exit(0)
        if len(args)==2 and args[0]=="--run":sys.exit(execute(own_dir(args[1])))
        if len(args)==2 and args[0]=="--prepare" and args[1] in ("--prior-unpaused","--prior-paused"):prepare(args[1]);sys.exit(0)
        if len(args)==1 and args[0] in ("--prior-unpaused","--prior-paused"):sys.exit(execute(prepare(args[0])))
        raise RuntimeError("invalid qualification invocation")
    except Exception as error:
        # Only fixed stage labels created by this wrapper, never backend
        # diagnostics, secrets or private payload values.
        print(json.dumps({"blocked":type(error).__name__,"stage":str(error) if type(error) is RuntimeError else None}),flush=True)
        sys.exit(2)
