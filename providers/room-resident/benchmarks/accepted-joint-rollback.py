"""Private snapshot wrapper; never starts, pauses, or changes live services."""
import hashlib,json,os,pathlib,subprocess,tempfile,urllib.request,time,sys
HERE=pathlib.Path(__file__).resolve().parents[1]
DATA=pathlib.Path.home()/".local/share/biome-room/data"
def request(route,role):
    token=(DATA/(role+".token")).read_text().strip()
    req=urllib.request.Request("http://127.0.0.1:18765"+route,headers={"Authorization":"Bearer "+token})
    with urllib.request.urlopen(req,timeout=60) as stream:
        return json.load(stream)
def write_private(path,value):
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,"w") as stream:json.dump(value,stream,separators=(",",":"))
def marker(state):
    return (state.get("roomRevision"),state.get("physicalEpoch"),state.get("actionId"),
            (state.get("_wardrobeCheckpoint") or {}).get("sha256"),
            (state.get("quiltSurface") or {}).get("seq"),(state.get("textiles") or {}).get("seq"))
def run():
    state=request("/api/state","owner")
    android=request("/api/sensenova/android","owner")
    assert not any([state.get("actionId"),state.get("moving"),state.get("rendering"),
                    android.get("nativePending"),android.get("manualPending"),android.get("ownerInputBusy")]),"Active operation"
    assert state.get("paused") is True,"Root must release cognition before test"
    row=request("/api/wardrobe-checkpoint","renderer")
    assert row.get("available") is True,"No matching durable accepted wardrobe"
    cp=row["checkpoint"]
    assert cp["frameElapsed"] is None and cp["sha256"]==marker(state)[3],"Not the passive accepted marker"
    assert hashlib.sha256(cp["blob"].encode()).hexdigest()==cp["sha256"],"Durable bytes mismatch"
    assert marker(request("/api/state","owner"))==marker(state),"Owner or accepted boundary changed"
    # The actual resident state is used except the temporary maintenance pause.
    # This fixture repeats the same unpaused passive physical inputs, not a
    # paused render, and never writes them to the live service.
    assert len(sys.argv)==2 and sys.argv[1] in ("--prior-unpaused","--prior-paused"),"Supply previously recorded state"
    state["paused"]=sys.argv[1]=="--prior-paused"
    # Drop unrelated cognitive and conversational data; preserve physical state.
    for key in ("residentMind","brain","bpmn","phoneTask","handset","screen","conversation","messages",
                "playSetup","unread","lastRoomOutcome","lastOutcome","last","residentGoal","memory","models"):
        state.pop(key,None)
    started=time.monotonic()
    with tempfile.TemporaryDirectory(prefix="accepted-rollback-private-") as tmp:
        root=pathlib.Path(tmp);sp=root/"state.json";wp=root/"wardrobe.json"
        write_private(sp,state);write_private(wp,row)
        del state,row,cp
        env=dict(os.environ,STATE_PATH=str(sp),WARDROBE_PATH=str(wp),PORTRAIT_PACK=str(DATA/"models/portrait.gz"))
        try:
            r=subprocess.run(["/opt/homebrew/bin/node","--expose-gc","--max-old-space-size=8192",
               "benchmarks/accepted-joint-rollback.mjs"],cwd=HERE,env=env,capture_output=True,text=True,timeout=360)
            lines=r.stdout.splitlines();code=r.returncode
        except subprocess.TimeoutExpired as e:
            lines=(e.stdout.decode(errors="replace") if isinstance(e.stdout,bytes) else e.stdout or "").splitlines();code=124
        for line in lines:
            try:
                event=json.loads(line)
                if isinstance(event,dict) and event.get("stage") in ("enrolled","accepted-parent","rejected-restored","passed"):
                    print(json.dumps({k:v for k,v in event.items() if k in ("stage","rssBytes","poseHash","nativeHash","patternHash","inputHash","phase","passiveInputsIdentical","newOwnerInputChanged","bodyRollbackExact")}),flush=True)
            except (ValueError,TypeError):pass
        print(json.dumps({"exitCode":code,"elapsedSeconds":round(time.monotonic()-started,2),
            "privateCopiesRemovedOnExit":True}),flush=True)
        return code
if __name__=="__main__":
    try:sys.exit(run())
    except Exception as error:
        print(json.dumps({"blocked":type(error).__name__}),flush=True)
        sys.exit(2)
