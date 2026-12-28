"""Frozen private scene packets for a separate rented-video experiment.

Only the selected recording's actual packets are bundled. The source gallery
record, live state and original train/transform job are never modified.
"""
import hashlib,hmac,json,os,shutil,struct,tempfile,time,uuid
from pathlib import Path

HERE=Path(__file__).resolve().parent
BLENDER_VERSION="4.5.9"
BLENDER_SHA256="dcdc3eca6c9825bb35a8033b689c053f3cb5a9b0cd2a61b2eac2a49436b4ad3d"
BLENDER_BYTES=377929956

def digest(path):
    with Path(path).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def object_digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def save_json(path,value):
    path=Path(path);tmp=path.with_name(path.name+".tmp")
    tmp.write_text(json.dumps(value,separators=(",",":"),allow_nan=False));tmp.replace(path)

def clip_plan(recording,job):
    """Replay prefix for dynamics; only requested interval is traced/output."""
    start=job.get("startFrame",0);count=job["frames"]
    if type(start)!=int or type(count)!=int or start<0 or count<1 or start+count>recording["frames"]:
        raise ValueError("Invalid recorded video interval")
    samples=recording["samples"] if job.get("raySamples") is None else job["raySamples"]
    quality="photo" if job.get("rayQuality") is None else job["rayQuality"]
    width=recording["width"] if job.get("rayWidth") is None else job["rayWidth"]
    height=recording["height"] if job.get("rayHeight") is None else job["rayHeight"]
    if type(samples)!=int or samples<1 or quality not in ("photo","video"):
        raise ValueError("Provide positive Cycles samples and video or photo quality")
    if type(width)!=int or type(height)!=int or min(width,height)<1:
        raise ValueError("Invalid ray-pass resolution")
    if width*recording["height"]!=height*recording["width"]:
        raise ValueError("Ray-pass resolution must preserve recorded aspect")
    replay=dict(recording,frames=start+count,width=width,height=height)
    if isinstance(recording.get("timeline"),list):
        if len(recording["timeline"])!=recording["frames"]:raise ValueError("Incomplete recording timeline")
        replay["timeline"]=recording["timeline"][:start+count]
    if 'capturePhysical' in recording:
        # Prefixing a short comparison clip does not renumber the original
        # exposure or authorize the browser to read the rest of the recording.
        import capture_proof
        snapshots=capture_proof.schedule(recording,all_frames=True)
        replay['capturePhysical']=dict(recording['capturePhysical'],
            frames=[snapshots[i] for i in sorted(snapshots) if i<start+count])
        if 'indices' in recording['capturePhysical']:
            replay['capturePhysical']['indices']=[i for i in recording['capturePhysical']['indices'] if i<start+count]
        if 'rayKeyframes' in recording:
            replay['rayKeyframes']=[i for i in recording['rayKeyframes'] if i<start+count]
    replay.pop("rawReplay",None);replay.pop("rawStart",None);replay.pop("rawEnd",None)
    replay["controlData"]="union-v1" if job.get("useControls",False) else None
    # Only the material settings needed by Blender travel with the geometry.
    state=recording.get("state") or {}
    plan=dict(frames=start+count,width=width,height=height,fps=recording["fps"],
              samples=samples,cyclesQuality=quality,device="CUDA",resume=0,skipFrames=start,
              selectStart=start,selectFrames=count,retainPackets=True,forcePNG=True,
              renderProfile=recording.get("renderProfile") or ("v2" if quality=="photo" else None),
              state={k:state[k] for k in ("makeup","makeupLayers") if k in state},
              controlData=replay["controlData"],sourceSamples=recording["samples"],
              sourceRenderProfile=recording.get("renderProfile"),
              originalResolution=[recording["width"],recording["height"]])
    if "subjectLightScale" in recording:plan["subjectLightScale"]=recording["subjectLightScale"]
    if "hairOpticsProfile" in recording:plan["hairOpticsProfile"]=recording["hairOpticsProfile"]
    return replay,plan

def packet_record(path,index):
    path=Path(path);size=path.stat().st_size
    with path.open("rb") as f:
        header=f.read(4)
        if len(header)!=4:raise ValueError("Incomplete scene packet")
        n,=struct.unpack("<I",header)
        if not 1<=n<=4<<20 or n+4>size:raise ValueError("Invalid scene packet header")
        doc=json.loads(f.read(n))
        if doc.get("index")!=index:raise ValueError("Scene packet sequence differs")
    return dict(index=index,bytes=size,sha256=digest(path))

def validate_packets(folder,check=lambda:None):
    folder=Path(folder);manifest=json.loads((folder/"frozen.json").read_text())
    plan=json.loads((folder/"plan.json").read_text())
    if object_digest(plan)!=manifest["planDigest"] or len(manifest["packets"])!=plan["frames"]:
        raise ValueError("Frozen ray plan differs from manifest")
    for i,expected in enumerate(manifest["packets"]):
        check()
        if packet_record(folder/f"{i}.bin",i)!=expected:
            raise ValueError("Frozen scene packet failed verification")
    return manifest

def prepare_packets(data,recording,job,path,check,progress=None):
    """Produce complete verified geometry locally before the meter starts."""
    import studio
    base=Path(path);data=Path(data);target=base/"ray-packets"
    replay,plan=clip_plan(recording,job)
    intent=object_digest(replay);plan_id=object_digest(plan)
    if target.exists():
        receipt=validate_packets(target,check)
        if receipt["recordingDigest"]!=intent or receipt["planDigest"]!=plan_id:
            raise ValueError("Existing frozen geometry belongs to different settings")
        return receipt
    folder=base/"ray-packets.incomplete";folder.mkdir(mode=0o700,exist_ok=True)
    marker=folder/"intent.json"
    identity=dict(recordingDigest=intent,planDigest=plan_id)
    if marker.exists():
        if json.loads(marker.read_text())!=identity:raise ValueError("Frozen packet attempt has different source settings")
    else:save_json(marker,identity)
    save_json(folder/"plan.json",plan)
    class FrozenFeed(studio.FrameFeed):
        def full(self):return False
        def do_POST(self):
            # Existing valid partial packets are never silently replaced.
            s=self.server;name=s.folder/f"{s.index}.bin"
            authorized=(self.headers.get("Host")=="127.0.0.1:"+str(s.server_port)
                and hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+s.key))
            if authorized and self.path=="/frame/"+str(s.index) and s.index<s.plan["frames"]:
                try:size=int(self.headers.get("Content-Length",-1))
                except ValueError:size=-1
                if not 4<size<=studio.LIMIT:return self.reply(413)
                if name.is_file():
                    with s.lock:
                        if s.index in s.physical_frames:
                            # Timings can change across restarts. Preserve the
                            # original bytes when both headers bind the same
                            # shutter and every geometry byte still matches.
                            import capture_proof
                            with tempfile.NamedTemporaryFile(dir=s.folder) as tmp:
                                left=size
                                while left:
                                    block=self.rfile.read(min(left,512*1024))
                                    if not block:s.failed.set();return self.reply(400)
                                    tmp.write(block);left-=len(block)
                                tmp.flush()
                                try:
                                    for source in (name,Path(tmp.name)):
                                        capture_proof.admit(s.plan,s.physical_frames,source,s.index,s.index)
                                except ValueError:
                                    s.failed.set();return self.reply(409)
                        else:
                            if name.stat().st_size!=size:
                                s.failed.set();return self.reply(409)
                            source=hashlib.sha256();remaining=size
                            while remaining:
                                block=self.rfile.read(min(remaining,512*1024))
                                if not block:s.failed.set();return self.reply(400)
                                source.update(block);remaining-=len(block)
                            if source.hexdigest()!=digest(name):
                                s.failed.set();return self.reply(409)
                        s.index+=1
                        if s.index==1:s.ready.set()
                        return self.reply(204)
                if shutil.disk_usage(s.folder).free<size:
                    s.failed.set();s.failure_reason="Insufficient Mac space for frozen scene packet"
                    return self.reply(507)
            return super().do_POST()
    models=studio.capture_models(data/"models",recording.get("portraitDigest"))
    chrome=studio.command("chromium",[os.getenv("CHROME"),studio.CHROME,shutil.which("google-chrome")])
    # Geometry-only replay retains the existing Chromium reconstruction code.
    with studio.feed(folder,replay,models,handler=FrozenFeed,data=data) as channel, tempfile.TemporaryDirectory(dir=base,ignore_cleanup_errors=True) as profile, (base/"ray-replay.log").open("ab") as log:
        cmd=[chrome,"--headless=new","--no-first-run","--disable-extensions","--disable-gpu","--disable-accelerated-2d-canvas","--disable-software-rasterizer",
            "--no-default-browser-check","--disable-sync","--disable-background-networking",
            "--disable-background-timer-throttling","--disable-renderer-backgrounding","--user-data-dir="+profile,
            f"http://127.0.0.1:{channel.server_port}/#"+channel.key]
        with studio.child(cmd,log) as browser:
            previous=-1
            while channel.index<replay["frames"]:
                check()
                if channel.failed.is_set() or browser.poll() is not None:
                    raise studio.CameraError(getattr(channel,"failure_reason","Could not reconstruct frozen scene packets."))
                if channel.index!=previous:
                    previous=channel.index
                    if progress:progress(previous)
                time.sleep(.2)
    if progress:progress(replay["frames"])
    packets=[]
    for i in range(plan["frames"]):
        check();packets.append(packet_record(folder/f"{i}.bin",i))
    receipt=dict(**identity,packets=packets)
    save_json(folder/"frozen.json",receipt)
    folder.rename(target)
    return receipt

def bundle_entries(path):
    folder=Path(path)/"ray-packets";receipt=validate_packets(folder)
    entries=[(folder/"plan.json","ray-packets/plan.json"),(folder/"frozen.json","ray-packets/frozen.json")]
    entries.extend((folder/f"{row['index']}.bin",f"ray-packets/{row['index']}.bin") for row in receipt["packets"])
    for name in ("remote_cycles.py","remote_cycles_bootstrap.sh","cycles_scene.py","cycles_batch.py","capture_control.py"):
        entries.append((HERE/name,name))
    return entries

def partial_bundle_entries(path,job):
    """Carry previously received exact RGB ray frames into a replacement rental."""
    from PIL import Image
    base=Path(path);folder=base/"ray-packets";frozen=validate_packets(folder)
    plan=json.loads((folder/"plan.json").read_text())
    # Each selected frame with ControlNet requires its original aligned controls.
    # An RGB-only receipt cannot substitute for those datasets.
    if plan.get("controlData"):return []
    start,count=plan["selectStart"],plan["selectFrames"]
    rows=[];entries=[]
    for i in range(start,start+count):
        src=base/"ray-partial"/f"{i:06d}.png"
        if not src.is_file():break
        with Image.open(src) as im:
            if im.mode!="RGB" or im.size!=(job["rayWidth"],job["rayHeight"]):raise ValueError("Partial ray frame dimensions differ")
            im.verify()
        rows.append(dict(index=i,bytes=src.stat().st_size,sha256=digest(src)))
        entries.append((src,"ray-packets/"+src.name))
    if rows:
        meta=base/"ray-resume.json"
        save_json(meta,dict(planDigest=frozen["planDigest"],recordingDigest=frozen["recordingDigest"],frames=rows))
        entries.append((meta,"ray-packets/ray-resume.json"))
    return entries


def verify_ray_resume(folder,plan):
    """Validate the resumed frame evidence without changing the frozen plan."""
    folder=Path(folder);meta=folder/"ray-resume.json"
    if not meta.is_file():return 0
    record=json.loads(meta.read_text());frozen=validate_packets(folder)
    if plan.get("controlData") or record["planDigest"]!=frozen["planDigest"] or record["recordingDigest"]!=frozen["recordingDigest"]:
        raise ValueError("Partial ray receipt belongs to different settings")
    start,count=plan["selectStart"],plan["selectFrames"]
    frames=record["frames"]
    if len(frames)>count:raise ValueError("Partial ray receipt extends beyond requested clip")
    for index,row in enumerate(frames,start):
        f=folder/f"{index:06d}.png"
        if row["index"]!=index or not f.is_file() or f.stat().st_size!=row["bytes"] or digest(f)!=row["sha256"]:
            raise ValueError("Partial ray frame failed verification")
    return start+len(frames)


def materialize_sources(path,render_dir,*,expected_device=None):
    """Verify all ray-pass outputs, then expose a complete ordered ML source."""
    from PIL import Image
    import capture_control as controls
    base=Path(path);render_dir=Path(render_dir)
    frozen=validate_packets(base/"ray-packets")
    plan=json.loads((render_dir/"plan.json").read_text())
    profile=json.loads((render_dir/"cycles-receipt.json").read_text())
    if expected_device and profile["device"]!=expected_device:raise ValueError("Ray pass did not acquire requested CUDA GPU")
    if profile["samples"]!=plan["samples"] or profile["resolution"]!=[plan["width"],plan["height"]] or profile.get("subjectLightScale",1.)!=plan.get("subjectLightScale",1.) or profile.get("hairOpticsProfile")!=plan.get("hairOpticsProfile"):
        raise ValueError("Ray pass receipt differs from approved render settings")
    start,count=plan["selectStart"],plan["selectFrames"];width,height=plan["width"],plan["height"]
    output=base/"source";output.mkdir(exist_ok=True)
    root=render_dir/"controls";near,far=65535,0
    if plan.get("controlData"):
        for i in range(start,start+count):
            d,p,j=controls.frame_files(root,i)
            depth=controls._read_depth(d,width,height)
            near=min(near,int(depth[depth>0].min()));far=max(far,int(depth.max()))
            meta=json.loads(j.read_text())
            if (meta["frame"],meta["width"],meta["height"])!=(i,width,height):raise ValueError("Unaligned frozen controls")
            with Image.open(p) as pose_image:
                if pose_image.size!=(width,height) or pose_image.mode!="RGB":raise ValueError("Unaligned frozen pose")
                pose_image.verify()
    frames=[]
    for offset,i in enumerate(range(start,start+count)):
        source=render_dir/f"{i:06d}.png";dest=output/f"{offset:06d}.png"
        with Image.open(source) as im:
            if im.size!=(width,height) or im.mode!="RGB":raise ValueError("Ray pass image dimensions differ")
            im.verify()
        temp=dest.with_suffix(".tmp")
        shutil.copyfile(source,temp);temp.replace(dest)
        frames.append(dict(index=offset,bytes=dest.stat().st_size,sha256=digest(dest)))
        if plan.get("controlData"):
            d,p,j=controls.frame_files(root,i);depth=controls._read_depth(d,width,height)
            pose=output/f"{offset:06d}.pose.png";tmp=pose.with_suffix(".tmp")
            shutil.copyfile(p,tmp);tmp.replace(pose)
            target=output/f"{offset:06d}.depth.png";tmp=target.with_suffix(".tmp")
            tmp.write_bytes(controls.png_bytes(controls.normalized_depth(depth,near,far)));tmp.replace(target)
            frames[-1]["depthSha256"]=digest(target);frames[-1]["poseSha256"]=digest(pose)
    receipt=dict(recordingDigest=frozen["recordingDigest"],planDigest=frozen["planDigest"],
                 render=profile,frames=frames)
    save_json(output/"prepared.json",dict(frames=count,startFrame=start,rayTraceFirst=True))
    save_json(base/"ray-receipt.json",receipt)
    return receipt

def render_local(data,path,check,progress=None,*,quality="video",samples=None):
    """Mac fallback: reuse exact frozen packets and normal Mac quality by default."""
    import studio
    base=Path(path);data=Path(data);folder=base/"ray-packets"
    validate_packets(folder,check)
    work=base/"ray-local";work.mkdir(mode=0o700,exist_ok=True)
    plan=json.loads((folder/"plan.json").read_text())
    plan.update(device=os.environ.get("ROOM_STUDIO_DEVICE","AUTO"),cyclesQuality=quality,
                samples=plan["sourceSamples"] if samples is None else samples,
                renderProfile=(plan["sourceRenderProfile"] if quality=="video" else plan["renderProfile"]))
    if quality=="video":
        plan["controlProjectionSize"]=[plan["width"],plan["height"]]
        plan["width"],plan["height"]=plan["originalResolution"]
    for i in range(plan["frames"]):
        src=folder/f"{i}.bin";dest=work/src.name
        if not dest.exists():os.link(src,dest)
    # Never relabel previously rendered frames as a different quality.
    saved_plan=work/"plan.json"
    if saved_plan.is_file():
        previous=json.loads(saved_plan.read_text())
        if {k:v for k,v in previous.items() if k!="resume"}!={k:v for k,v in plan.items() if k!="resume"}:
            raise ValueError("Mac fallback already has a different frozen ray profile")
    # Replay every prior packet to restore persistent scene geometry on resumption.
    done=plan["selectStart"]
    while (work/f"{done:06d}.png").exists() and done<plan["frames"]:done+=1
    plan["resume"]=done if done>plan["selectStart"] else 0
    save_json(work/"plan.json",plan)
    blender=studio.command("blender",[os.getenv("ROOM_BLENDER"),data.parent/"studio"/studio.BLENDER,Path("/Applications")/studio.BLENDER])
    args=[blender,"--background","--factory-startup","--disable-autoexec","-t","3","--python-exit-code","9","--python",str(HERE/"cycles_batch.py"),"--",str(work)]
    with (base/"ray-local.log").open("ab") as log,studio.child(args,log) as process:
        while process.poll() is None:
            check()
            if progress:progress(sum((work/f"{i:06d}.png").is_file() for i in range(plan["selectStart"],plan["frames"])))
            time.sleep(.5)
        if process.returncode:raise studio.CameraError("Mac ray-pass fallback did not complete")
    return materialize_sources(base,work)

if __name__=="__main__":
    import sys
    root=Path(sys.argv[1])
    result=materialize_sources(root,root/"ray-packets",expected_device="CUDA")
    print("RAY_READY",len(result["frames"]),result["render"]["device"],flush=True)
