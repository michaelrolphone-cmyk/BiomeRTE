import argparse,collections,hashlib,json,os,re,shlex,subprocess,sys,tarfile,time,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parent
PROVIDER=ROOT.parents[1]
sys.path.insert(0,str(PROVIDER))
from vast_compute import Client,Lease,Settings,CloudUnavailable,run_ssh,ssh_args,upload_training_bundle,lease_paths
DATA=Path.home()/".local/share/biome-room/data"
GPU_NAMES=["RTX PRO 6000 Max-Q","RTX PRO 6000 WS","RTX PRO 6000 S","RTX PRO 6000","H200","B200","B300","NVIDIA H200","NVIDIA B200","NVIDIA B300"]
class DedicatedClient(Client):
    def profile_quotes(self,disk,policy):
        return [r for r in super().profile_quotes(disk,policy)
                if r.get("verification")=="verified" and r.get("cpu_arch") in ("amd64","x86_64")]

FILES=("mflux_checkpoint_runner.py","mflux_cuda_runtime.py","mflux_training_runtime.py","mflux_warm_start.py","mflux_jobs.py")
def atomic(p,v):
    tmp=p.with_suffix(".tmp");tmp.write_text(json.dumps(v,indent=2));tmp.replace(p)
def jpeg_dimensions(path):
    with path.open("rb") as f:
        if f.read(2)!=b"\xff\xd8":raise ValueError("not JPEG")
        while True:
            a=f.read(2)
            if not a or a[0]!=255:raise ValueError("JPEG header without dimensions")
            if a[1]==255:f.seek(-1,1);continue
            length=int.from_bytes(f.read(2),"big")
            if length<2:raise ValueError("invalid JPEG header length")
            if a[1] in (192,193,194):
                b=f.read(5);return int.from_bytes(b[3:5],"big"),int.from_bytes(b[1:3],"big")
            f.seek(length-2,1)
def setup(root,source):
    cfg=json.loads((source/"train.json").read_text())
    keep=("model","seed","steps","guidance","quantize","max_resolution","low_ram","gradient_checkpointing","cache_limit_gb","training_loop","optimizer","lora_layers")
    cfg={k:cfg[k] for k in keep}
    assert (cfg["model"],cfg["quantize"],cfg["max_resolution"])==("z-image-turbo",4,768)
    assert cfg["optimizer"]==dict(name="AdamW",learning_rate=.0001)
    assert all(x["rank"]==16 for x in cfg["lora_layers"]["targets"])
    assert cfg["training_loop"]["batch_size"]==1 and cfg["gradient_checkpointing"] is True
    atomic(root/"base.json",cfg)
    commit=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
    atomic(root/"source-version.json",dict(commit=commit))
    sizes=collections.Counter()
    for p in (source/"dataset").glob("*.jpg"):
        w,h=jpeg_dimensions(p);sizes[f"{w}x{h}"]+=1
    ln=[len(p.read_text().split()) for p in (source/"dataset").glob("*.txt")]
    assert ln and len(ln)==sum(sizes.values())
    atomic(root/"dimensions.json",dict(sizes=dict(sizes),meanWords=round(sum(ln)/len(ln)),captionWords=dict(collections.Counter(ln)),count=len(ln)))
    atomic(root/"gpu-names.json",GPU_NAMES)
    before=(PROVIDER/"vast_bootstrap.sh").read_text().split("if [ -f resume.zip ]; then")[0]
    assert "mflux==0.25.0" in before and "snapshot_download" in before
    (root/"bootstrap.sh").write_text(before+'env/bin/python -B probe.py fixture "$PWD"\nenv/bin/python -B sweep.py\n')
    with tarfile.open(root/"bundle.tar","w") as tar:
        for n in FILES:tar.add(PROVIDER/n,arcname=n,recursive=False)
        for n in ("base.json","dimensions.json","gpu-names.json","source-version.json","bootstrap.sh"):tar.add(root/n,arcname=n,recursive=False)
        for n in ("probe.py","sweep.py"):tar.add(ROOT/n,arcname=n,recursive=False)
    with (root/"bundle.tar").open("rb") as f:digest=hashlib.file_digest(f,"sha256").hexdigest()
    return digest
def runtime_qualified():
    v=(PROVIDER/"vast_compute.py").read_text();t=(PROVIDER/"mflux_training_runtime.py").read_text()
    if not all(x in v for x in ("lowest-rate","gpuNames")):raise RuntimeError("Fresh GPU-name validated admission not yet installed")
    if "release_frozen_components" not in t:raise RuntimeError("Explicit optimized runtime release switch not yet installed")
def wait_hardware(lease,root):
    prev=None;changed=time.monotonic();first=True
    lease.client.deadline=lease.read()["deadline"]
    while not lease.stop.is_set():
        if (root/"cancel").exists():raise CloudUnavailable("Benchmark cancelled")
        rows=lease.match(lease.read(),fresh=first);first=False
        if len(rows)!=1:raise CloudUnavailable("Rented instance unavailable during readiness")
        row=rows[0];status=row.get("actual_status")
        if status=="running" and row.get("ssh_host") and row.get("ssh_port"):return row
        msg=row.get("status_msg")
        key=(status,row.get("cur_state"),msg)
        if key!=prev:
            prev=key;changed=time.monotonic()
            atomic(root/"provider-readiness.json",dict(state=status,providerState=row.get("cur_state"),message=msg,changedAt=time.time()))
        if status in ("exited","unknown","offline"):raise CloudUnavailable("Vast provider reported "+str(status))
        if time.monotonic()-changed>=420:raise CloudUnavailable("Vast provider readiness showed no progress for seven minutes")
        lease.stop.wait(Client.STATUS_INTERVAL)
    raise CloudUnavailable("Rental hard-floor guard stopped readiness")
def run(root,id,digest,max_rate,allow_concurrent):
    runtime_qualified()
    s=Settings(DATA);client=DedicatedClient(s);lease=Lease(s,root,client)
    if root/"vast-lease.json" not in set(lease_paths(DATA)) and root.parent != DATA/"mflux-jobs/jobs":
        raise RuntimeError("Benchmark receipts not covered by shared budget guard")
    policy=dict(selection="lowest-rate",minGpuRam=95000,minCuda=13.0,minCpuRam=32000,minComputeCap=800,gpuNames=GPU_NAMES,maxRate=max_rate)
    profile=dict(networkGB=9,diskGB=45,purpose="lora-benchmark",independentTarget=True,allowConcurrent=allow_concurrent,quotePolicy=policy)
    def check():
        if lease.stop.is_set() or (root/"cancel").exists():raise CloudUnavailable("Benchmark stopped")
    try:
        row=lease.create(dict(id=id),profile)
        inst=wait_hardware(lease,root)
        ssh=ssh_args(inst,s)
        remote="/workspace/room-lora-benchmark-"+id
        for i in range(8):
            check()
            try:run_ssh(ssh,"mkdir -p "+shlex.quote(remote),timeout=15);break
            except (CloudUnavailable,subprocess.TimeoutExpired):
                if i==7:raise
                lease.stop.wait(3)
        upload_training_bundle(ssh,root/"bundle.tar",remote,lease,check,lambda *a:None,digest)
        prefix="cd "+shlex.quote(remote)+" && "
        try:
            run_ssh(ssh,prefix+"(set -C; : > launch.lock) && { nohup bash bootstrap.sh > boot.log 2>&1 </dev/null & printf '%s\\n' \"$!\" > launch.pid; }")
        except (CloudUnavailable,subprocess.TimeoutExpired):
            # SSH may lose the reply after starting the only launch; reconcile
            # read-only and never start another worker or rent another instance.
            pass
        def read_remote(command,wait_limit=65):
            end=time.monotonic()+wait_limit
            while True:
                check()
                try:return run_ssh(ssh,command,timeout=20)
                except (CloudUnavailable,subprocess.TimeoutExpired):
                    if time.monotonic()>=end:raise
                    if lease.stop.wait(4):check()
        launch=read_remote(prefix+"{ if test -s launch.pid; then cat launch.pid; elif test -s boot.log || test -f done; then echo bootstrap-observed; else exit 1; fi; }")
        if not re.fullmatch(rb"(?:[0-9]+|bootstrap-observed)\s*",launch):raise CloudUnavailable("No durable bootstrap launch receipt")
        while True:
            check()
            raw=read_remote("cd "+shlex.quote(remote)+" && (cat summary.jsonl 2>/dev/null || true); printf '\\nROOM_EXIT\\n'; (cat done 2>/dev/null || true); printf '\\nROOM_BOOT\\n'; tail -c 4096 boot.log 2>/dev/null || true")
            summary, rest=raw.split(b"\nROOM_EXIT\n",1); rc,boot=rest.split(b"\nROOM_BOOT\n",1)
            (root/"summary.jsonl").write_bytes(summary);(root/"remote-boot.log").write_bytes(boot)
            if summary:
                valid=[]
                for line in summary.splitlines():
                    try:valid.append(json.loads(line))
                    except ValueError:continue
                atomic(root/"metrics-cost.json",[{**v,"steadyComputeUsdPer1000Images":v["secPerImage"]*row["rate"]/3.6} for v in valid if v.get("status")=="passed"])
            if rc.strip():
                atomic(root/"remote-exit.json",dict(code=int(rc),ending=time.time()))
                for p in ("updates.jsonl","gpu.csv","training-telemetry.json","metrics.json","started.json"):
                    raw=read_remote("cd "+shlex.quote(remote)+" && for f in */"+p+"; do [ ! -f \"$f\" ] || { printf 'ROOM_FILE %s\\n' \"$f\"; cat \"$f\"; printf '\\n'; }; done")
                    (root/f"evidence-{p}").write_bytes(raw)
                break
            lease.stop.wait(4)
    finally:
        released=lease.finish()
        atomic(root/"release.json",dict(released=released,releasedAt=time.time()))
def main():
    p=argparse.ArgumentParser()
    p.add_argument("operation",choices=("prepare","run"))
    p.add_argument("id",type=str);p.add_argument("--max-rate",type=float)
    p.add_argument("--allow-concurrent",action="store_true");p.add_argument("--source-job",required=True);p.add_argument("--prepare-dir",type=Path)
    o=p.parse_args()
    if any(not re.fullmatch("[a-f0-9]{32}",i) for i in (o.id,o.source_job)):p.error("Expected 32-hex job and benchmark IDs")
    if o.source_job==o.id:p.error("Benchmark cannot use the production job path")
    if o.operation=="prepare" and o.prepare_dir is None:p.error("--prepare-dir is required for read-only rental preflight")
    source=DATA/"mflux-jobs/jobs"/o.source_job
    root=(o.prepare_dir/o.id if o.operation=="prepare" else DATA/"mflux-jobs/jobs"/o.id)
    if root.resolve()==source.resolve():p.error("Benchmark path must be distinct")
    if o.operation=="run":runtime_qualified()
    root.mkdir(mode=0o700)
    digest=setup(root,source);print(json.dumps(dict(digest=digest,root=str(root))),flush=True)
    if o.operation=="run":
        if o.max_rate is None or not 0<o.max_rate<float("inf"):p.error("Explicit bounded max rate required")
        run(root,o.id,digest,o.max_rate,o.allow_concurrent)
if __name__=="__main__":main()
