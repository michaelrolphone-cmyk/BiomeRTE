"""Owner-queued rental video comparison with verified, incremental output custody."""
import hashlib,json,os,re,shlex,subprocess,tarfile,tempfile,time
from pathlib import Path
from mflux_jobs import Stopped,Jobs,atomic_json
import vast_compute as vast
import video_transform

BACKENDS=("local","rented-cuda","rented-wan")
CUDA_MODEL="Z-Image Turbo 4-bit (CUDA)"
WAN_MODEL="Wan 2.1 1.3B native video-to-video"

def backend(value):
    if value not in BACKENDS:raise ValueError("Choose a video test backend")
    return value

def adapter_path(jobs,job):
    if job.get("checkpointTrain"):return jobs.folder(job["id"])/"checkpoint-adapter.safetensors"
    if job.get("lora"):return Jobs(jobs.data).adapter(job["lora"])
    return None

def build_bundle(path,job,adapter,archive,check):
    path=Path(path);archive=Path(archive);src=path/"source"
    # Fixed manifest projection: no private account information or training dataset.
    fields=("id","videoBackend","frames","width","height","fps","seed","steps","strength","prompt","promptText",
            "sceneDescription","useControls","depthStrength","poseStrength","temporalStrength","trainedAdapterWeight")
    manifest={k:job[k] for k in fields if k in job}
    is_cuda=job["videoBackend"]=="rented-cuda"
    manifest["importedLoras"]=[{k:v[k] for k in ("id","scale")} for v in job.get("importedLoras",[])] if is_cuda else []
    entries=[]
    for i in range(job["frames"]):
        entries.append((src/f"{i:06d}.png",f"source/{i:06d}.png"))
        if is_cuda and job.get("useControls"):
            for name in ("depth","pose"):
                entries.append((src/f"{i:06d}.{name}.png",f"source/{i:06d}.{name}.png"))
    if is_cuda:
        if adapter:entries.append((Path(adapter),"primary.safetensors"))
        for v in manifest["importedLoras"]:
            from mflux_jobs import check_id
            name=check_id(v["id"])+".safetensors";entries.append((path/"imported-loras"/name,"imported-loras/"+name))
    for name in ("mflux_video_transform.py","mflux_control_transform.py","hf_loras.py","mflux_jobs.py","native_video_test.py","vast_video_bootstrap.sh"):
        entries.append((Path(__file__).with_name(name),"bootstrap.sh" if name=="vast_video_bootstrap.sh" else name))
    with tempfile.TemporaryDirectory(dir=path) as tmp:
        meta=Path(tmp)/"manifest.json";atomic_json(meta,manifest)
        with tarfile.open(archive,"w") as tar:
            for f,name in [(meta,"manifest.json"),*entries]:
                check()
                if not f.is_file():raise ValueError("Missing exact video input: "+name)
                tar.add(f,arcname=name,recursive=False)
    with archive.open("rb") as stream:digest=hashlib.file_digest(stream,"sha256").hexdigest()
    return len(entries),archive.stat().st_size,digest

def valid_frames(path,job):
    from PIL import Image
    count=0
    for i in range(job["frames"]):
        file=Path(path)/f"{i:06d}.png"
        if not file.is_file():break
        with Image.open(file) as im:
            if im.size!=(job["width"],job["height"]):raise ValueError("Remote frame dimensions differ")
            im.verify()
        count+=1
    return count

def receive_batch(ssh,remote,folder,start,end,job,lease,check):
    from PIL import Image
    names=[f"{i:06d}.png" for i in range(start,end)]
    if not names:return
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        tmp=Path(tmp);command="cd "+shlex.quote(remote+"/generated")+" && tar -cf - "+" ".join(names)
        archive=tmp/"frames.tar"
        with archive.open("wb") as out:
            child=subprocess.Popen(ssh+[command],stdout=out,stderr=subprocess.DEVNULL)
            try:
                while child.poll() is None:
                    check()
                    if lease.stop.wait(.5):raise vast.CloudUnavailable("Rental ended during output transfer")
                if child.returncode:raise vast.CloudUnavailable("Remote frame transfer interrupted")
            finally:
                if child.poll() is None:child.terminate();child.wait()
        with tarfile.open(archive) as tar:
            members=tar.getmembers()
            if [m.name for m in members]!=names or any(not m.isfile() for m in members):
                raise ValueError("Unexpected frame archive contents")
            for m in members:
                dest=tmp/m.name;dest.write_bytes(tar.extractfile(m).read())
                with Image.open(dest) as im:
                    if im.size!=(job["width"],job["height"]):raise ValueError("Remote frame dimensions differ")
                    im.verify()
                dest.replace(folder/m.name)

def detach_native_output(path,job):
    if job.get("videoBackend")!="rented-wan":return
    path=Path(path)
    for i in range(job["frames"]):
        name=f"{i:06d}.png";original=path/"native-remote-frames"/name;linked=path/"generated"/name
        if original.is_file() and linked.is_file() and os.path.samefile(original,linked):linked.unlink()

def execute(jobs,job):
    """Return only after the complete movie is encoded; caller falls back locally on failure."""
    path=jobs.folder(job["id"]);key=job["id"];settings=vast.Settings(jobs.data)
    engine=backend(job["videoBackend"]);native=engine=="rented-wan"
    output=path/("native-remote-frames" if native else "generated");output.mkdir(exist_ok=True)
    lease=vast.Lease(settings,path);remote="/workspace/room-video/"+key
    start=time.time()
    def check():
        if jobs.read(key).get("stopRequested"):raise Stopped()
        if lease.stop.is_set():raise vast.CloudUnavailable("Rental ended or budget guard stopped")
        if settings.read()["target"]!="rented":raise vast.Handoff()
    try:
        check()
        video_transform.prepare(jobs,job)
        with tempfile.TemporaryDirectory(dir=path) as tmp:
            archive=Path(tmp)/"video.tar"
            count,total,digest=build_bundle(path,job,adapter_path(jobs,job),archive,check)
            # Actual bundle size plus conservative model and returned image byte estimate.
            model_bytes=20e9 if native or job.get("useControls") else 8e9
            output_bytes=job["frames"]*job["width"]*job["height"]*3
            profile=dict(purpose="video",networkGB=(model_bytes+total+output_bytes)/1e9,
                         diskGB=int((model_bytes+total+output_bytes)/1e9+35)+1)
            row=lease.read()
            if row and row["state"]=="released":raise vast.CloudUnavailable("Previous rental already ended")
            while row is None:
                check()
                try:
                    row=lease.create(job,profile)
                except vast.RentalBusy:
                    jobs.change(key,status="waiting",stage="Waiting for active rental to release; no additional rental started")
                    lease.stop.wait(5)
            if lease.guardian is None:lease.start_guard()
            inst=lease.wait_ready();ssh=vast.ssh_args(inst,settings)
            jobs.change(key,status="running",stage="Rented "+row["gpu"]+" · preparing video test",executionBackend="rented",remoteGPU=row["gpu"],remoteRate=row["rate"])
            while True:
                check()
                try:
                    vast.run_ssh(ssh,"mkdir -p "+remote);break
                except (vast.CloudUnavailable,subprocess.TimeoutExpired):lease.stop.wait(2)
            started=vast.run_ssh(ssh,"test -f "+remote+"/launch.lock && echo yes || true").strip()==b"yes"
            if not started:
                def progress(sent,total,verified):
                    jobs.change(key,stage="Video bundle verified; installing model" if verified else "Uploading video bundle: "+str(round(sent*100/total,1))+"%",transport=dict(files=count,bytesSent=sent,bytesTotal=total,verified=verified))
                vast.upload_training_bundle(ssh,archive,remote,lease,check,progress,digest)
                check()
                vast.run_ssh(ssh,"cd "+remote+" && (set -C; : > launch.lock) && (nohup bash bootstrap.sh > run.log 2>&1 </dev/null &); echo started")
        received=valid_frames(output,job)
        while received<job["frames"]:
            check()
            try:
                raw=vast.run_ssh(ssh,"cd "+remote+"; tail -c 16000 run.log 2>/dev/null; printf '\nROOM_EXIT\n'; cat done 2>/dev/null || true")
                log,done=raw.rsplit(b"\nROOM_EXIT\n",1)
                (path/"remote-run.log").write_bytes(log)
                found=re.findall(rb"FRAME (\d+)/(\d+)",log)
                available=max([received,*[int(n) for n,t in found if int(t)==job["frames"]]])
                while received<available:
                    check();end=min(received+16,available)
                    receive_batch(ssh,remote,output,received,end,job,lease,check)
                    received=valid_frames(output,job)
                    jobs.change(key,remoteFramesCompleted=received,stage=f"Rented video: {received}/{job['frames']} frames verified on Mac")
                if done.strip() and received!=job["frames"]:
                    raise ValueError("Rented video exited with "+done.decode().strip()+"; "+str(received)+" frames retained")
            except (vast.CloudUnavailable,subprocess.TimeoutExpired):
                check();lease.stop.wait(2);continue
            lease.stop.wait(2)
        if native:
            # Do not mix a partial native clip with Z-Image fallback frames.
            generated=path/"generated";generated.mkdir(exist_ok=True)
            for i in range(job["frames"]):
                target=generated/f"{i:06d}.png";source=output/target.name
                if not target.exists():os.link(source,target)
        if valid_frames(path/"generated",job)!=job["frames"]:raise ValueError("Incomplete remote output")
        import studio
        jobs.change(key,executionBackend="rented",actualVideoBackend=engine,remoteFramesCompleted=job["frames"],
                    model=WAN_MODEL if native else CUDA_MODEL+(" + Union ControlNet 2.1" if job.get("useControls") else ""),
                    remoteDurationSeconds=round(time.time()-start,2))
        studio.encode(path/"generated",dict(frames=job["frames"],fps=job["fps"],width=job["width"],height=job["height"]))
    finally:
        # All verified local frames are retained even if lease teardown is delayed.
        if lease.read():
            released=lease.finish();row=lease.read()
            if row and row.get("rate") and row.get("created"):
                elapsed=max(0,time.time()-row["created"])
                jobs.change(key,remoteLeaseReleased=released,remoteLeaseSeconds=round(elapsed,2),
                            remoteComputeCostEstimate=round(elapsed*row["rate"]/3600,4))
            if not released:settings.update(target="local",reason="Video rental teardown pending; no new rental will start")
