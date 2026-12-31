"""Owner-selected still-image rental; exact custody, independent shared budget."""
from __future__ import annotations
import hashlib,json,os,re,shlex,shutil,subprocess,tarfile,time
from pathlib import Path
from mflux_jobs import Stopped,Jobs,atomic_json
import hf_loras
import photo_capacity
import vast_compute as vast
from remote_photo_runtime import BASE_REVISION,CONTROL_REVISION,digest
from mflux_control_transform import still_grid

def adapter_path(jobs,job):
    p=jobs.folder(job["id"])
    if job.get("checkpointTrain"):return p/"checkpoint-adapter.safetensors"
    if (p/"production-primary.safetensors").is_file():return p/"production-primary.safetensors"
    if job.get("lora"):return Jobs(jobs.data).adapter(job["lora"])
    return None

def descriptor(path,name):
    return dict(file=name,bytes=path.stat().st_size,sha256=digest(path))

def make_manifest(path,job,primary):
    # Everything required by the still model; no hidden person data or live settings.
    files=[(path/"input.jpg","input.jpg")]
    manifest={k:job[k] for k in ("id","width","height","seed","steps","strength","prompt","depthStrength","poseStrength") if k in job}
    manifest["input"]=descriptor(*files[0]);manifest["controls"]={}
    if job.get("useControls"):
        for k in ("depth","pose"):
            name=k+".png";entry=(path/name,name);files.append(entry);manifest["controls"][k]=descriptor(*entry)
    manifest["layers"]=[]
    for i,(file,scale) in enumerate(hf_loras.layers(path,job,primary)):
        entry=(Path(file),f"adapter-{i:06d}.safetensors");files.append(entry)
        manifest["layers"].append(dict(descriptor(*entry),scale=scale))
    return manifest,files

def build_bundle(path,job,primary,archive,check):
    manifest,files=make_manifest(path,job,primary)
    local=path/"photo-manifest.json"
    encoded=json.dumps(manifest,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    if local.exists() and local.read_bytes()!=encoded:raise ValueError("Frozen still manifest differs from previous rental")
    if not local.exists():
        tmp=local.with_suffix(".tmp");tmp.write_bytes(encoded);tmp.replace(local)
    capacity_path=path/"photo-capacity.json"
    request_id=job.get("photoRentalRequestId")
    # Preserve the admission receipt for reconnect/restart of this exact
    # request. Only a new explicit owner rental request may recalculate.
    previous=json.loads(capacity_path.read_text()) if capacity_path.exists() else {}
    if previous.get("requestId")!=request_id or not previous:
        capacity=photo_capacity.profile(manifest,path.parent)
        capacity["requestId"]=request_id
        atomic_json(capacity_path,capacity)
    files=[(local,local.name),(capacity_path,capacity_path.name),*files]
    for name in ("remote_photo_runtime.py","mflux_control_transform.py","photo_capacity.py","vast_photo_bootstrap.sh"):
        files.append((Path(__file__).with_name(name),"bootstrap.sh" if name=="vast_photo_bootstrap.sh" else name))
    temp=archive.with_suffix(".part")
    with tarfile.open(temp,"w") as tar:
        for file,name in files:
            check()
            # Deterministic package identity across reconnect/restart.
            info=tar.gettarinfo(str(file),arcname=name);info.uid=info.gid=info.mtime=0;info.uname=info.gname=""
            with file.open("rb") as stream:tar.addfile(info,stream)
    temp.replace(archive)
    return manifest,len(files),archive.stat().st_size,digest(archive)

def verify_receipt(path,manifest,receipt,result):
    from PIL import Image
    requested=[manifest["width"],manifest["height"]]
    # Older bundles only carry one resolution. They are exact-size only.
    expected=list(still_grid(*requested)) if "requestedResolution" in receipt else requested
    if (receipt.get("manifestSHA256")!=digest(path/"photo-manifest.json")
            or receipt.get("baseRevision")!=BASE_REVISION
            or receipt.get("controlRevision")!=(CONTROL_REVISION if manifest["controls"] else None)
            or receipt.get("layers")!=manifest["layers"] or receipt.get("backend")!="rented-cuda"
            or receipt.get("requestedResolution",requested)!=requested
            or receipt.get("resolution")!=expected
            or receipt.get("bytes")!=result.stat().st_size or receipt.get("resultSHA256")!=digest(result)):
        raise ValueError("Rented still output receipt differs from frozen inputs")
    with Image.open(result) as im:
        if im.format!="PNG" or im.size!=tuple(expected):raise ValueError("Rented still output dimensions differ")
        im.verify()
    return dict(inferenceWidth=expected[0],inferenceHeight=expected[1],inferenceGrid=16) if expected!=requested else {}

def ssh_request(ssh,cmd,check,lease):
    """Only SSH transport/timeout is retried; real script failures are not."""
    while True:
        check()
        try:result=subprocess.run(ssh+[cmd],capture_output=True,timeout=30)
        except (OSError,subprocess.TimeoutExpired):
            lease.stop.wait(2);continue
        if result.returncode==255:
            lease.stop.wait(2);continue
        if result.returncode:
            raise ValueError("Rented still command exited "+str(result.returncode)+": "+result.stderr.decode(errors="replace")[-300:])
        return result.stdout

def remote_partial_bytes(ssh,remote,size):
    """Actual bytes written on the rented host; a failed sample is not a transfer failure."""
    try:
        r=subprocess.run(ssh+["cd "+shlex.quote(remote)+" && wc -c < bundle.tar.part"],capture_output=True,timeout=3)
        n=int(r.stdout.strip())
        if r.returncode==0 and 0<=n<=size:return n
    except (OSError,ValueError,subprocess.TimeoutExpired):pass
    return None

def upload_bundle(ssh,remote,archive,sha,lease,check,progress):
    size=archive.stat().st_size
    q=shlex.quote(remote)
    def call(cmd):return ssh_request(ssh,"cd "+q+" && "+cmd,check,lease)
    if call("cat bundle.sha256 2>/dev/null || true").decode().strip()==sha:
        progress(size,size,True);return
    while True:
        check()
        offset=int(call("if test -f bundle.tar.part; then wc -c < bundle.tar.part; else echo 0; fi").strip())
        if offset<0 or offset>size:raise ValueError("Rented still partial bundle size differs")
        if offset==size:break
        progress(offset,size,False)
        with archive.open("rb") as stream:
            stream.seek(offset)
            child=subprocess.Popen(ssh+["cd "+q+" && cat >> bundle.tar.part"],stdin=stream,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                last=offset;next_sample=time.monotonic()
                while child.poll() is None:
                    check()
                    if time.monotonic()>=next_sample:
                        n=remote_partial_bytes(ssh,remote,size)
                        if n is not None and n>last:progress(n,size,False);last=n
                        next_sample=time.monotonic()+2
                    lease.stop.wait(.5)
            finally:
                if child.poll() is None:child.terminate();child.wait()
        if child.returncode not in (0,255):raise ValueError("Rented still upload exited "+str(child.returncode))
        if child.returncode:lease.stop.wait(2)
    # A lost connection after extraction is retryable from the full archive.
    call("if test -f bundle.sha256 && test \"$(cat bundle.sha256)\" = "+sha+"; then exit 0; fi; echo '"+sha+"  bundle.tar.part' | sha256sum -c - && tar -xf bundle.tar.part && printf '%s\\n' "+sha+" > bundle.sha256.tmp && mv bundle.sha256.tmp bundle.sha256")
    progress(size,size,True)

def fetch_result(ssh,remote,path,receipt,lease,check,progress=None):
    dest=path/"remote-photo.partial.png";meta=path/"remote-photo.partial.json"
    expected=receipt.get("bytes");sha=receipt.get("resultSHA256")
    if type(expected)!=int or expected<=0 or not isinstance(sha,str) or not re.fullmatch(r"[a-f0-9]{64}",sha):
        raise ValueError("Invalid rented still output identity")
    if not meta.exists() or json.loads(meta.read_text())!=receipt or (dest.exists() and dest.stat().st_size>expected):
        dest.unlink(missing_ok=True);atomic_json(meta,receipt)
    while not dest.exists() or dest.stat().st_size<expected:
        check();offset=dest.stat().st_size if dest.exists() else 0
        if shutil.disk_usage(path).free<expected-offset:raise OSError("Insufficient local storage for rented still")
        with dest.open("ab") as stream:
            child=subprocess.Popen(ssh+["tail -c +"+str(offset+1)+" "+shlex.quote(remote+"/result.png")],stdout=stream,stderr=subprocess.DEVNULL)
            try:
                while child.poll() is None:
                    check()
                    if progress:progress(dest.stat().st_size,expected,False)
                    lease.stop.wait(.5)
            finally:
                if child.poll() is None:child.terminate();child.wait()
        if dest.stat().st_size>expected:raise ValueError("Rented still grew while transferring")
        if child.returncode not in (0,255):raise ValueError("Rented still download exited "+str(child.returncode))
        if child.returncode or dest.stat().st_size<expected:lease.stop.wait(2)
    if progress:progress(dest.stat().st_size,expected,False)
    return dest

PHOTO_PHASES={"checking-gpu":"Checking actual native GPU capacity","gpu-ready":"Verified native GPU capacity","installing-runtime":"Installing native CUDA runtime","fetching-model":"Downloading pinned Z-Image weights","model-ready":"Pinned model ready","loading-model":"Loading native model and ordered adapters","encoding":"Encoding image and prompt","denoise":"Rented Z-Image denoising","decode":"Decoding final latents","verifying-output":"Verifying native still output","verified-output":"Downloading verified still output"}

def native_progress(raw,log):
    try: value=json.loads(raw)
    except (ValueError,TypeError):value={}
    if not isinstance(value,dict) or value.get("phase") not in PHOTO_PHASES:return {}
    phase=value["phase"];result={"phase":phase,"stage":PHOTO_PHASES[phase]}
    n,total=value.get("stepsCompleted"),value.get("totalSteps")
    if type(n)==type(total)==int and 0<=n<=total:
        result.update(stepsCompleted=n,totalSteps=total)
    for key in ("memory","memoryBeforeEncoderRelease","memoryBeforeTransformerRelease"):
        if isinstance(value.get(key),dict):
            result[key]={k:v for k,v in value[key].items() if k in ("activeBytes","cacheBytes","peakBytes","gpuUsedMiB","gpuFreeMiB","gpuTotalMiB") and type(v)==int and v>=0}
    if isinstance(value.get("gpuCapacity"),dict):
        result["gpuCapacity"]={k:v for k,v in value["gpuCapacity"].items() if k in ("totalMiB","freeMiB","computeCapability") and type(v)==int and v>=0}
    for key in ("textEncoderReleased","transformerReleased","nativeFailed"):
        if type(value.get(key))==bool:result[key]=value[key]
    if phase=="fetching-model":
        counts=re.findall(rb"(\d+)\s*/\s*(\d+)\s*\[",log)
        if counts:
            n,total=map(int,counts[-1])
            if 0<=n<=total:result["stage"]+=f" ({n}/{total} files)"
    return result

def failure_reason(log,exit_code):
    # Preserve recognized native allocator facts without copying arbitrary
    # third-party stderr (which could contain prompts or credentials).
    if b"Reported GPU capacity is insufficient" in log:
        return f"Native rented still exited {exit_code}: actual GPU free memory below measured workload capacity; retained remote-run.log"
    if b"Native BF16 inference requires" in log:
        return f"Native rented still exited {exit_code}: GPU lacks native BF16 compute capability; retained remote-run.log"
    if b"cudaMallocAsync" in log and b"out of memory" in log.lower():
        return f"Native rented still exited {exit_code}: CUDA cudaMallocAsync out of memory; retained remote-run.log"
    if b"Cache thrashing is happening" in log:
        return f"Native rented still exited {exit_code}: native CUDA cache thrashing; retained remote-run.log"
    return f"Native rented still exited {exit_code} without a verified image; retained remote-run.log"

def recover_result(jobs,job):
    path=jobs.folder(job["id"]);receipt=json.loads((path/"remote-photo-receipt.json").read_text())
    manifest=json.loads((path/"photo-manifest.json").read_text())
    if any(manifest.get(k)!=job[k] for k in ("id","width","height")):
        raise ValueError("Saved still request differs from this job")
    grid=verify_receipt(path,manifest,receipt,path/"result.png")
    jobs.change(job["id"],executionBackend="rented",actualPhotoBackend="rented-cuda",remotePhotoVerified=True,**grid)

def execute(jobs,job):
    path=jobs.folder(job["id"]);key=job["id"];settings=vast.Settings(jobs.data)
    lease=vast.Lease(settings,path);remote="/workspace/room-photo/"+key
    archive=path/"photo-bundle.tar";started=time.time()
    def check():
        if jobs.read(key).get("stopRequested"):raise Stopped()
        if lease.stop.is_set() or vast.shared_stop_fact(settings):raise vast.CloudUnavailable("Rental ended or shared $1 stop recorded")
    def ssh_retry(ssh,cmd):return ssh_request(ssh,cmd,check,lease)

    try:
        if (path/"result.png").is_file():
            recover_result(jobs,job);return
        check()
        manifest,count,total,sha=build_bundle(path,job,adapter_path(jobs,job),archive,check)
        model_bytes=20e9 if manifest["controls"] else 8e9
        output_bytes=job["width"]*job["height"]*4
        capacity=json.loads((path/"photo-capacity.json").read_text())
        profile=dict(purpose="photo",independentTarget=True,networkGB=(model_bytes+total+output_bytes)/1e9,
                     diskGB=int((model_bytes+total+output_bytes)/1e9+35)+1,
                     quotePolicy=photo_capacity.quote_policy(capacity))
        jobs.change(key,photoCapacity=capacity,stage=f"Selecting GPU for {capacity['guideMode']} still (measured capacity {capacity['minimumGpuMiB']} MiB)")
        row=lease.read()
        request=job.get("photoRentalRequestId")
        if row and row.get("state")=="released":
            if job.get("photoRentalLeaseRequestId")==request:
                raise vast.CloudUnavailable("The authorized still rental already ended; continuing locally without another rental")
            history=path/"released-rentals";history.mkdir(exist_ok=True)
            dest=history/(str(row.get("id") or row["label"])+".json")
            if dest.exists() and json.loads(dest.read_text())!=row:raise ValueError("Prior rental receipt differs")
            # Keep diagnostics from every paid attempt before a new owner
            # request starts the same frozen photo.
            if not dest.exists():atomic_json(dest,row)
            attempt=history/dest.stem;attempt.mkdir(exist_ok=True)
            for name in ("remote-run.log","photo-progress.json"):
                old=path/name;copy=attempt/name
                if old.is_file() and not copy.exists():shutil.copy2(old,copy)
            atomic_json(attempt/"attempt.json",{k:job.get(k) for k in ("remoteFailure","photoProgress","transport","resultTransport","remoteLeaseSeconds","remoteComputeCostEstimate")})
            lease.receipt.unlink()
            jobs.change(key,remoteFailure=None,photoProgress=None,transport=None,resultTransport=None,remoteLeaseReleased=None)
            row=None
        if row and job.get("photoRentalLeaseRequestId")!=request:
            raise vast.CloudUnavailable("A different rental receipt is unresolved; preserving existing work")
        if row is None:jobs.change(key,photoRentalLeaseRequestId=request)
        while row is None:
            check()
            try:row=lease.create(job,profile)
            except vast.RentalBusy as exc:
                jobs.change(key,status="waiting",stage=str(exc)+"; no extra rental started")
                lease.stop.wait(5)
        if lease.guardian is None:lease.start_guard()
        jobs.change(key,status="waiting",stage="Provisioning rented "+str(row.get("gpu","GPU")),remoteGPU=row["gpu"],remoteRate=row["rate"])
        inst=lease.wait_ready(independent=True);ssh=vast.ssh_args(inst,settings)
        # Validate actual reported VRAM before uploading the frozen private
        # bundle or downloading a model on an incorrectly advertised device.
        device=photo_capacity.parse_device(ssh_retry(ssh,"nvidia-smi --query-gpu=memory.total,memory.free,compute_cap --format=csv,noheader,nounits").decode())
        photo_capacity.validate_device(capacity,device)
        jobs.change(key,photoDeviceCapacity=device,stage=f"GPU capacity verified: {device['freeMiB']} MiB free")
        ssh_retry(ssh,"mkdir -p "+remote)
        upload_bundle(ssh,remote,archive,sha,lease,check,
            lambda sent,size,verified:jobs.change(key,stage="Still bundle verified; preparing model" if verified else f"Uploading still bundle {round(sent*100/size,1)}%",transport=dict(files=count,bytesSent=sent,bytesTotal=size,verified=verified)))
        # flock covers launch through completion. If a prior native worker
        # died after claiming, publish an error instead of repeating denoising.
        launch='exec 9>launch.lock; flock -n 9 || exit 0; test ! -f done || exit 0; if test -f launch.started; then echo 125 > done.tmp; mv done.tmp done; exit 0; fi; touch launch.started; exec bash bootstrap.sh'
        ssh_retry(ssh,"cd "+remote+" && nohup bash -c "+shlex.quote(launch)+" >> run.log 2>&1 </dev/null &")
        jobs.change(key,status="running",stage="Rented Z-Image still inference",executionBackend="rented")
        while True:
            check()
            ssh_retry(ssh,"cd "+remote+" && nohup bash -c "+shlex.quote(launch)+" >> run.log 2>&1 </dev/null &")
            raw=ssh_retry(ssh,"cd "+remote+"; tail -c 16000 run.log 2>/dev/null; printf '\\nROOM_EXIT\\n'; cat done 2>/dev/null || true; printf '\\nROOM_PROGRESS\\n'; cat photo-progress.json 2>/dev/null || true; printf '\\nROOM_PHOTO\\n'; cat photo-result-receipt.json 2>/dev/null || true")
            log,tail=raw.rsplit(b"\nROOM_EXIT\n",1);middle,receipt_raw=tail.rsplit(b"\nROOM_PHOTO\n",1)
            done,progress_raw=middle.rsplit(b"\nROOM_PROGRESS\n",1)
            (path/"remote-run.log").write_bytes(log)
            current=native_progress(progress_raw,log)
            if current:
                previous=jobs.read(key).get("photoProgress") or {}
                # Preserve completed steps and peak readings through terminal output.
                merged={**previous,**current}
                if merged!=previous:
                    atomic_json(path/"photo-progress.json",merged)
                    jobs.change(key,photoProgress=merged,stage=merged["stage"],status="running" if merged["phase"] in ("denoise","decode","verifying-output","verified-output") else "waiting")
            if receipt_raw.strip():
                receipt=json.loads(receipt_raw)
                if done.strip() and done.strip()!=b"0":raise ValueError("Rented still failed after output")
                out=fetch_result(ssh,remote,path,receipt,lease,check,lambda received,total,verified:jobs.change(key,stage="Downloading verified still output",resultTransport=dict(bytesReceived=received,bytesTotal=total,verified=verified)))
                grid=verify_receipt(path,manifest,receipt,out)
                atomic_json(path/"remote-photo-receipt.json",receipt)
                out.replace(path/"result.png");(path/"remote-photo.partial.json").unlink(missing_ok=True)
                jobs.change(key,executionBackend="rented",actualPhotoBackend="rented-cuda",remotePhotoVerified=True,**grid,
                            remoteDurationSeconds=round(time.time()-started,2),resultTransport=dict(bytesReceived=receipt["bytes"],bytesTotal=receipt["bytes"],verified=True),stage="Rented still verified on Mac")
                return
            if done.strip():raise ValueError(failure_reason(log,done.decode().strip()))
            lease.stop.wait(2)
    finally:
        if lease.read() and lease.read().get("state")!="released":
            released=lease.finish();row=lease.read()
            if row and row.get("rate") and row.get("created"):
                seconds=max(0,time.time()-row["created"])
                jobs.change(key,remoteLeaseReleased=released,remoteLeaseSeconds=round(seconds,2),
                            remoteComputeCostEstimate=round(seconds*row["rate"]/3600,4))
            if not released:jobs.change(key,stage="Rental teardown pending; no further paid instance will start")
        archive.unlink(missing_ok=True)
