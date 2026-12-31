"""Owner-only neutral CUDA qualification, not a production admission bypass.

Runs the exact fixed sanity executable under the existing shared auxiliary
lease lock, PID receipts, physical memory and primary pressure fence. Known
primary processes must retain their identity and observed allocation. No
general renderer or caller-submitted program is accepted.
"""
from pathlib import Path
import hashlib,json,math,os,resource,select,stat,subprocess,sys,time
import rental_cpu_sandbox as fence

MIB=1024**2

def need(ok,reason):
    if not ok:raise RuntimeError(reason)

def gpu(uuid):
    def read(fields):
        raw=subprocess.check_output(["/usr/bin/nvidia-smi","--id="+uuid,"--query-"+fields,
            "--format=csv,noheader,nounits"],stderr=subprocess.DEVNULL,text=True,timeout=2)
        return [x.strip() for x in raw.splitlines() if x.strip()]
    row,=read("gpu=uuid,driver_version,memory.total,memory.free,utilization.gpu")
    actual,driver,total,free,util=(x.strip() for x in row.split(","))
    need(actual==uuid,"GPU identity changed")
    apps={}
    for line in read("compute-apps=pid,used_memory"):
        pid,mem=(int(x.strip()) for x in line.split(","));need(pid not in apps and mem>=0,"Unknown GPU accounting")
        apps[pid]=mem*MIB
    return dict(uuid=actual,driver=driver,total=int(total)*MIB,free=int(free)*MIB,util=int(util),apps=apps)

def measured(pid):
    status=Path("/proc")/str(pid)/"status"
    values={}
    for line in status.read_text().splitlines():
        if line.startswith(("VmPeak:","VmHWM:","VmSize:","VmRSS:")):
            k,v=line.split(":",1);values[k]=int(v.split()[0])*1024
    return values

def run(cfg,packet=None):
    # Diagnostic budgets describe the tiny fixed probe, not production limits.
    address,host,vram=(int(cfg[k]) for k in ("address_bytes","host_bytes","vram_bytes"))
    need(0<host<=address and 0<vram and address<=2**47,"Invalid qualification budget")
    marker=fence.marker_path(cfg["lease"]);cg=fence.cgroup_root(False);generation=fence.epoch(marker)
    path=Path(cfg["binary"]);fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    if packet is not None:
        need(type(packet) is bytes and 0<len(packet)<=host//4 and hashlib.sha256(packet).hexdigest()==cfg["packet_sha256"],"Unverified neutral fixture")
        import tempfile
        input_file=tempfile.TemporaryFile();input_file.write(packet);input_file.seek(0)
        output_file=tempfile.TemporaryFile()
    else:input_file=output_file=None
    with os.fdopen(fd,"rb") as binary:
        need(stat.S_ISREG(os.fstat(fd).st_mode) and hashlib.sha256(binary.read()).hexdigest()==cfg["sha256"],"Fixed binary differs")
        baseline=gpu(cfg["uuid"]);need(baseline["driver"]==cfg["driver"] and baseline["util"]==0,"GPU busy or driver changed")
        primary={int(k):v for k,v in cfg["primary"].items()}
        need(set(primary)==set(baseline["apps"]),"Unidentified primary GPU process")
        for pid,row in primary.items():
            s=fence.proc_state(pid);need(s and s["start"]==row["start"] and baseline["apps"][pid]==row["bytes"],"Primary identity changed")
        need(baseline["free"]>=int(cfg["primary_gpu_reserve_bytes"])+vram,"Primary GPU reserve unavailable")
        op=hashlib.sha256(cfg["operation"].encode()).hexdigest();receipt=marker/("portable-"+op+".json")
        proc=None;row=None
        def enter():
            os.nice(19);fence.write("/proc/self/oom_score_adj",1000)
            resource.setrlimit(resource.RLIMIT_AS,(address,address))
            resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        def valid():
            return time.time()<cfg["deadline"] and fence.epoch(marker)==generation and not (marker/"preempt").exists()
        try:
            with fence.lock(marker/"admission.lock"):
                need(valid() and not receipt.exists(),"Primary lease fenced")
                before,_,events=fence.portable_sample(cg,marker);time.sleep(.25);after,active,latest=fence.portable_sample(cg,marker)
                limits=fence.budget(before,after,fence.cpu_capacity(cg),cfg["primary_reserve_bytes"])
                need(not limits["pressure"] and limits["cpu"]>0 and host+sum(x[1]["memory"] for x in active)<=limits["memory"],"Primary host headroom unavailable")
                need(not any(x[1].get("gpu")==cfg["uuid"] for x in active),"Other auxiliary GPU reservation")
                proc=subprocess.Popen(["/proc/self/fd/"+str(fd)],pass_fds=(fd,),stdin=input_file if packet is not None else subprocess.PIPE,stdout=output_file if packet is not None else subprocess.PIPE,stderr=subprocess.PIPE,
                    start_new_session=True,preexec_fn=enter,env={"PATH":"/usr/bin:/bin","CUDA_VISIBLE_DEVICES":cfg["uuid"],"CUDA_CACHE_DISABLE":"1"})
                own=fence.proc_state(proc.pid);need(own,"Cannot record exact process")
                row=dict(pid=proc.pid,start=own["start"],memory=host,gpu=cfg["uuid"]);tmp=receipt.with_suffix(".tmp")
                tmp.write_text(json.dumps(row));os.replace(tmp,receipt)
                if packet is None:proc.stdin.write(b"G");proc.stdin.flush()
            # The fixed probe has only three tiny kernels. Check primary,
            # lease and resource accounting throughout context initialization.
            start=time.monotonic();peak={};last_gpu=start;max_own=0;result=None
            while valid() and proc.poll() is None:
                if packet is not None:
                    time.sleep(.05)
                    if proc.poll() is not None:break
                    need(time.monotonic()-start<cfg["fixture_deadline_seconds"],"Neutral fixture deadline")
                elif time.monotonic()-start>=10:raise RuntimeError("Fixed sanity deadline")
                if packet is None and select.select([proc.stdout],[],[],.05)[0]:
                    result=json.loads(proc.stdout.readline());break
                now,active,current=fence.portable_sample(cg,marker)
                own=fence.proc_state(proc.pid)
                if own is None and proc.poll() is not None and packet is not None:break
                need(own and own["start"]==row["start"] and own["rss"]<=host,"Host RSS exceeded")
                try:
                    obs=measured(proc.pid)
                    for key,value in obs.items():peak[key]=max(value,peak.get(key,0))
                    need(peak.get("VmHWM",0)<=host and peak.get("VmPeak",0)<=address,"Physical/virtual budget exceeded")
                except FileNotFoundError:
                    if proc.poll() is None:raise
                need(not any(current.get(k,0)>events.get(k,0) for k in ("high","max","oom","oom_kill")),"Primary memory pressure")
                if time.monotonic()-last_gpu>=.25:
                    observed=gpu(cfg["uuid"]);last_gpu=time.monotonic()
                    need(set(observed["apps"])<=set(primary)|{proc.pid} and set(primary)<=set(observed["apps"]),"Unexpected GPU process")
                    for pid,old in primary.items():
                        state=fence.proc_state(pid);need(state and state["start"]==old["start"] and observed["apps"][pid]==old["bytes"],"Primary allocation changed")
                    max_own=max(max_own,observed["apps"].get(proc.pid,0))
                    need(max_own<=vram and observed["free"]>=cfg["primary_gpu_reserve_bytes"],"GPU reserve exhausted")
            if packet is not None:
                need(valid() and proc.poll()==0,"Neutral device fixture fenced or failed")
                output_file.seek(0,2);need(output_file.tell()<=host//4,"Neutral fixture output exceeds reservation")
                output_file.seek(0);raw=output_file.read()
                current=gpu(cfg["uuid"]);need(current["driver"]==cfg["driver"] and current["apps"]==baseline["apps"],"Primary GPU state changed")
                return dict(host=peak,own_vram_bytes=max_own,primary_vram_bytes=sum(x["bytes"] for x in primary.values()),free_before=baseline["free"],free_after=current["free"],elapsed_s=time.monotonic()-start),raw
            need(valid() and result and result["exact"] is True,"Probe identity or numerical result failed")
            current=gpu(cfg["uuid"]);need(current["driver"]==cfg["driver"],"Driver changed")
            need(set(current["apps"])==set(primary)|{proc.pid},"Unexpected GPU process")
            for pid,old in primary.items():
                s=fence.proc_state(pid);need(s and s["start"]==old["start"] and current["apps"][pid]==old["bytes"],"Primary allocation changed")
            own=current["apps"][proc.pid];need(0<own<=vram and current["free"]>=cfg["primary_gpu_reserve_bytes"],"GPU reserve exhausted")
            peak=measured(proc.pid);need(peak["VmHWM"]<=host and peak["VmPeak"]<=address,"Physical/virtual budget exceeded")
            result.update(host=peak,own_vram_bytes=own,primary_vram_bytes=sum(x["bytes"] for x in primary.values()),free_before=baseline["free"],free_after=current["free"])
            proc.stdin.write(b"Q");proc.stdin.flush();need(proc.wait(timeout=5)==0,"Probe failed teardown")
            return result
        finally:
            if proc is not None:
                if row:need(fence.portable_kill(row),"Unreconciled CUDA qualification")
                elif proc.poll() is None:proc.kill()
                proc.wait(timeout=5)
            receipt.unlink(missing_ok=True)
            if input_file:input_file.close()
            if output_file:output_file.close()

if __name__=="__main__":
    try:print(json.dumps(run(json.loads(sys.stdin.readline()))))
    except Exception as error:print(json.dumps({"error":str(error)}));sys.exit(1)
