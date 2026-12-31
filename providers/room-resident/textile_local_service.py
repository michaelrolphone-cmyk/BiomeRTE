"""Dependent physical candidates on one execution host, never WAN steps.

The trusted host chooses the qualified numerical channel. The renderer
still runs its original actual endpoint validation and owns acceptance.
No browser-supplied executable, device selector, lease or physical
callback is authorized by this service.
"""
from __future__ import annotations
import json,pathlib,re,sys,threading,uuid,time,os,math,gzip,stat,shutil
from textile_session import SessionUnavailable,NativePhysicalRejected,Channel,Coordinator,wire,digest


def physical_preference(data, update=None):
    """An explicit owner selection, independent of all media/rental targets."""
    path=pathlib.Path(data)/"textile-device-mode.json"
    if update is not None:
        if type(update) is not dict or set(update)!={"mode"} or update["mode"] not in ("automatic","qualified"):
            raise ValueError("Unknown physical device preference")
        from vast_compute import atomic_json
        atomic_json(path,dict(mode=update["mode"]))
        return update["mode"]
    try:
        mode=json.loads(path.read_text())["mode"]
        return mode if mode in ("automatic","qualified") else "automatic"
    except (OSError,ValueError,KeyError,TypeError):return "automatic"


class PhysicalOwnerSuperseded(SessionUnavailable):
    """A physical transaction no longer owns the current endpoint."""


def require_owner(q,valid,stage):
    if not valid(q):
        mismatch=q.get("_ownerMismatch") or []
        raise PhysicalOwnerSuperseded("Physical owner superseded"+stage+(" ("+",".join(mismatch)+")" if mismatch else ""))


class OneShotProposalCapture:
    """Explicit local-only, one-shot physical diagnostic; no external route."""
    def __init__(self, directory):self.directory=pathlib.Path(directory)
    def capture(self,q,session,deadline,identity):
        directory=self.directory
        try:
            info=directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:return
            arm=directory/"capture-next-wardrobe.json"
            fd=os.open(arm,os.O_RDONLY|os.O_NOFOLLOW)
            try:
                info=os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077 or info.st_size>1024:return
                request=json.loads(os.read(fd,1024))
            finally:os.close(fd)
            token=request.get("token");expires=request.get("expiresAt")
            if (set(request)!={"token","expiresAt"} or not isinstance(token,str) or not re.fullmatch(r"[a-f0-9]{32}",token)
                or type(expires) not in (int,float) or not math.isfinite(expires) or expires<time.time()):return
            if time.monotonic()>=deadline:return
            # Local wardrobe caller holds its own context lock. Claim once
            # before serialization; failed diagnostics never retry implicitly.
            claim=directory/(token+".claimed")
            if claim.exists():return
            os.rename(arm,claim)
        except (OSError,ValueError,TypeError,AttributeError):return
        tmp=directory/(token+".tmp")
        try:
            checkpoint=session.checkpoint
            if not isinstance(checkpoint,dict) or checkpoint.get("stateHash")!=session.state_hash:raise ValueError("Accepted parent identity missing")
            value=dict(q["input"],previousBodyFrame=session.body_frame,geometry=False,checkpoint=True)
            input_wire=wire(value).decode()
            asset=session.asset
            parent=checkpoint.get("stateBytes")
            if not isinstance(asset,str) or not isinstance(parent,str):raise ValueError("Accepted parent unavailable")
            # One proposal only, never exceed existing qualified local
            # allocation or available disk even before compression.
            size=len(asset.encode())+len(parent)+len(input_wire.encode())
            if size>session.channel.limit or 2*size>shutil.disk_usage(directory).free:raise ValueError("Diagnostic exceeds existing allocation")
            if digest(asset.encode())!=session.asset_hash:raise ValueError("Asset identity changed")
            record=dict(schema=1,kind="wardrobe-native-proposal",capturedAt=time.time(),fresh="asset" in q,
                kernel=session.kernel,assetHash=session.asset_hash,asset=asset,checkpoint=checkpoint,
                previousHash=session.state_hash,previousBodyFrame=session.body_frame,seq=session.seq,
                owner=q.get("owner"),input=input_wire,inputHash=digest(input_wire.encode()),
                requestIdentity=identity,remainingSeconds=max(0,deadline-time.monotonic()))
            fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            try:
                with os.fdopen(fd,"wb") as raw:
                    with gzip.GzipFile(fileobj=raw,mode="wb",compresslevel=1,mtime=0) as gz:
                        for chunk in json.JSONEncoder(separators=(",",":"),allow_nan=False).iterencode(record):gz.write(chunk.encode())
                    raw.flush();os.fsync(raw.fileno())
            except BaseException:
                # fdopen owns fd, even if compression failed.
                raise
            os.replace(tmp,directory/(token+".json.gz"))
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            try:tmp.unlink()
            except OSError:pass
            # Diagnostic failure must not alter numerical acceptance.
            return

class LocalPhysicalSessions:
    def __init__(self, opener, *, memory_bytes=None, enabled=lambda:True, devices=lambda:("cuda","metal"),capture=None):
        self.capture=capture;self.opener=opener
        self.memory_bytes=memory_bytes
        self.enabled=enabled;self.devices=devices;self.latest=None
        self.lock=threading.RLock()
        self.session=self.key=None;self.pending_timing=None;self.render_parent=None;self.pending_render=None
        self.closed=False;self.expired_identity=None

    def payload_limit(self):
        memory=self.memory_bytes() if callable(self.memory_bytes) else self.memory_bytes
        if memory is None:memory=getattr(self.opener,'memory_bytes',None)
        if type(memory) is not int or memory<=0:raise SessionUnavailable('Exact colocated memory reservation unavailable')
        return memory//4

    def observed(self,mode,reason=None,numerical=None,**details):
        self.latest=dict(mode=mode,observedAt=time.time(),reason=reason,numerical=numerical,**details)

    def _close(self):
        if self.session:self.session.close()
        self.session=self.key=None;self.pending_timing=None;self.render_parent=None;self.pending_render=None

    def close(self):
        self.closed=True
        active=self.session
        if active and active.channel:active.channel.close()
        with self.lock:self._close()

    def _while_owned(self,q,valid,operation,deadline=None):
        # A candidate is provisional: the accepted parent is unchanged on
        # owner supersession or exhausted wall-clock convergence effort.
        require_owner(q,valid," before native operation")
        channel=self.session.channel
        done=threading.Event();guard=threading.Lock();stale=[]
        def exhausted():
            return NativePhysicalRejected("Physical convergence effort exhausted",
                {"convergenceExhausted":True,"acceptedSeconds":0,"retainedParent":True})
        def watch():
            while not done.wait(.35 if deadline is None else min(.35,max(0,deadline-time.monotonic()))):
                try:
                    require_owner(q,valid," during native operation")
                    if deadline is not None and time.monotonic()>=deadline:raise exhausted()
                except (PhysicalOwnerSuperseded,NativePhysicalRejected) as exc:
                    with guard:
                        if done.is_set():return
                        stale.append(exc)
                    try:channel.interrupt()
                    except (OSError,ValueError,SessionUnavailable):pass
                    return
        thread=threading.Thread(target=watch,daemon=True);thread.start()
        try:
            try:result=operation()
            finally:
                with guard:done.set()
                thread.join()
                if stale:raise stale[0]
                require_owner(q,valid," after native operation")
                if deadline is not None and time.monotonic()>=deadline:raise exhausted()
            return result
        finally:done.set()

    def call(self,q,valid):
        with self.lock:
            proposal_identity=None
            try:
                if self.closed:raise SessionUnavailable("Colocated physical service closed")
                key=q.get("session")
                if not isinstance(key,str) or not key or len(key)>128:raise ValueError("Invalid physical session identity")
                kind=q.get("kind")
                if kind=="local-physical-close":
                    if self.key==key:self._close()
                    return {"mode":"closed"}
                require_owner(q,valid,"")
                if kind=="local-physical-propose":
                    started=time.perf_counter();proposal_started=started;setup_ms=0;fresh="asset" in q
                    seconds=float(os.getenv("ROOM_INTERACTIVE_SOLVER_SECONDS","60"))
                    if not math.isfinite(seconds) or seconds<=0:raise ValueError("Invalid interactive convergence budget")
                    effort=q.get("effortSeconds",seconds)
                    if type(effort) not in (int,float) or not math.isfinite(effort) or effort<=0:raise NativePhysicalRejected("Physical convergence effort exhausted",{"convergenceExhausted":True,"acceptedSeconds":0,"retainedParent":True})
                    deadline=time.monotonic()+min(seconds,effort)
                    # Exclude transport-only frame IDs. Bind rejected effort to
                    # the exact accepted parent, owner revision and physical input.
                    inputs={k:v for k,v in q["input"].items() if k!="bodyFrame"}
                    parent=digest(wire(q["asset"])) if fresh else q.get("previousHash")
                    proposal_identity=(fresh,parent,digest(wire([q.get("owner"),inputs])))
                    if self.expired_identity==proposal_identity:
                        raise NativePhysicalRejected("Identical unresolved physical proposal; await changed input",{"convergenceExhausted":True,"acceptedSeconds":0,"retainedParent":True,"identicalRetry":True})
                    if not self.enabled():raise SessionUnavailable("Colocated physical mode unavailable")
                    if "asset" in q:
                        if q.get("previousHash") is not None or not isinstance(q["asset"],dict) or not q["asset"].get("localPhysical"):
                            raise ValueError("Invalid colocated physical asset")
                        self._close()
                        self.session=self.opener(q["asset"],q["previousBodyFrame"])
                        self.key=key;setup_ms=(time.perf_counter()-started)*1000
                    if not self.session or self.key!=key:raise SessionUnavailable("Colocated physical session not current")
                    if self.session.body_frame!=q.get("previousBodyFrame") or ("asset" not in q and self.session.state_hash!=q.get("previousHash")):
                        raise SessionUnavailable("Colocated accepted checkpoint differs")
                    # Owned parked domains resume only from their accepted proof.
                    if self.session.channel is None and callable(getattr(self.session,'resume_local_physical',None)):
                        self.session.resume_local_physical()
                        setup_ms=(time.perf_counter()-started)*1000
                    proposal_started=time.perf_counter()
                    if self.capture:
                        require_owner(q,valid," before diagnostic capture")
                        self.capture.capture(q,self.session,deadline,proposal_identity)
                    project=q.get("rendererCodec")=="checked-render-state-v1"
                    result=self._while_owned(q,valid,lambda:self.session.propose_local(q["input"],renderer_projection=True) if project else self.session.propose_local(q["input"]),deadline=deadline)
                    proposal_ms=(time.perf_counter()-proposal_started)*1000
                    r=result["receipt"];proof=r.get("localNumerical") or {}
                    cross=q["input"].get("localPhysical",{}).get("crossClock") is not None
                    full=proof.get("nativeCrossClockCandidates")==1 if cross else proof.get("metalFullIntervals") if proof.get("device")=="metal" else proof.get("portableIntervals") if proof.get("device")=="portable" else proof.get("deviceIntervals")
                    if cross and (r.get("acceptedSeconds")!=0 or r.get("report",{}).get("scope")!="cross-clock-contact-only"):raise SessionUnavailable("Invalid contact-only numerical receipt")
                    if (proof.get("scope")!="worker-provisional-candidate" or proof.get("device") not in self.devices()
                            or not full or proof.get("fallbacks")!=0 or proof.get("faults")!=0):
                        self._close()
                        self.observed("cpu-fallback","Complete qualified device candidate unavailable")
                        return {"mode":"local","reason":"Complete qualified device candidate unavailable; use exact local solver",
                                "numerical":{k:proof.get(k) for k in ("device","protocol","attempts","metalFullIntervals","deviceIntervals","portableIntervals","fallbacks","faults","fallbackReasons","nativeOuterRejected","nativeOuterOrderingFallbacks","metalShellIntervals","firstError","lastError","lastOuterRejection")}}
                    require_owner(q,valid," before endpoint validation")
                    channel=getattr(self.session,"channel",None)
                    self.pending_timing=dict(started=started,setupMs=setup_ms,proposalMs=proposal_ms,warm=not fresh,
                                             nativePeakRssBytes=getattr(channel,"peak_rss",None) if type(getattr(channel,"peak_rss",None)) is int else None,
                                             acceptedSeconds=r.get("acceptedSeconds"),device=proof.get("device"),
                                             diagnostic={k:v for k,v in (q.get("diagnostic") or {}).items() if k in ("initialReason","physicalFaces","fineFaces")})
                    self.observed("candidate",numerical=proof,timing={k:v for k,v in self.pending_timing.items() if k!="started"})
                    # The coordinator verified the reconstructed checkpoint.
                    # The renderer needs the checked checkpoint only once.
                    proof_receipt={k:v for k,v in r.items() if k not in ("stateDelta","checkpoint")}
                    checkpoint=result["checkpoint"]
                    reply={"mode":"local-physical-candidate","session":key,"receipt":proof_receipt,"checkpoint":checkpoint}
                    if project and "renderState" in result:
                        projected=result["renderState"];orders=[m["contactOrder"] for m in projected["meshes"]]
                        parent=self.render_parent;reuse=0
                        rows=[]
                        for i,m in enumerate(projected["meshes"]):
                            row=dict(m)
                            if parent and parent["hash"]==r["previousHash"] and len(parent["orders"])==len(orders) and orders[i]==parent["orders"][i]:
                                row.pop("contactOrder");row["orderParent"]=True;reuse+=1
                            rows.append(row)
                        reply["checkpoint"]={k:v for k,v in checkpoint.items() if k!="stateBytes"}
                        reply["renderState"]={**projected,"meshes":rows}
                        reply["rendererCodec"]="checked-render-state-v1"
                        self.pending_render=dict(hash=r["stateHash"],orders=orders)
                        if self.pending_timing:self.pending_timing["reusedOrderMeshes"]=reuse
                    else:self.pending_render=None
                    return reply
                if kind=="local-physical-finish":
                    if not self.session or self.key!=key:raise SessionUnavailable("Colocated physical session not current")
                    result=self._while_owned(q,valid,lambda:self.session.finish_local(seq=q["seq"],state_hash=q["stateHash"],input_hash=q["inputHash"],accept=q["accept"]))
                    require_owner(q,valid," during endpoint handoff")
                    timing=self.pending_timing;self.pending_timing=None
                    if result["accepted"]:self.render_parent=self.pending_render
                    self.pending_render=None
                    if timing:
                        timing=dict(timing);
                        channel=getattr(self.session,"channel",None);timing["nativePeakRssBytes"]=getattr(channel,"peak_rss",None) if type(getattr(channel,"peak_rss",None)) is int else None;timing["rendererEndpointAndCommitWallMs"]=(time.perf_counter()-timing.pop("started"))*1000
                        # Rejected candidates advance no accepted time.
                        if not result["accepted"]:
                            timing["acceptedSeconds"]=0
                            timing["endpointReason"]=str((q.get("diagnostic") or {}).get("endpointReason") or "renderer-endpoint-rejected")[:200]
                    self.observed("device-accepted" if result["accepted"] else "candidate-rejected",numerical=result.get("numerical"),timing=timing)
                    return {"mode":"local-physical-finished","session":key,**result}
                raise ValueError("Unknown colocated physical operation")
            except PhysicalOwnerSuperseded as e:
                if self.key==q.get("session"):self._close()
                self.observed("owner-superseded",str(e)[:240])
                return {"mode":"superseded","reason":str(e)[:240]}
            except NativePhysicalRejected as e:
                # The trusted native worker exhausted its physical retries
                # and restored the parent. A numerical failure is not a
                # transport failure and must not trigger browser replay.
                try:require_owner(q,valid," during numerical rejection")
                except PhysicalOwnerSuperseded as stale:
                    if self.key==q.get("session"):self._close()
                    self.observed("owner-superseded",str(stale)[:240])
                    return {"mode":"superseded","reason":str(stale)[:240]}
                if e.detail.get("convergenceExhausted") and proposal_identity is not None:self.expired_identity=proposal_identity
                self._close()
                timing=dict(acceptedSeconds=0,proposalMs=(time.perf_counter()-proposal_started)*1000) if q.get("kind")=="local-physical-propose" else dict(acceptedSeconds=0)
                self.observed("numerical-rejected",str(e)[:240],numerical=e.numerical,timing=timing,detail=e.detail)
                return {"mode":"numerical-rejected","reason":str(e)[:240],"detail":e.detail,"numerical":e.numerical}
            except (OSError,ValueError,SessionUnavailable,TypeError,KeyError) as e:
                if q.get("kind") in ("local-physical-propose","local-physical-finish"):
                    try:require_owner(q,valid," during native setup or failure")
                    except PhysicalOwnerSuperseded as stale:
                        if self.key==q.get("session"):self._close()
                        self.observed("owner-superseded",str(stale)[:240])
                        return {"mode":"superseded","reason":str(stale)[:240]}
                self._close()
                self.observed("cpu-fallback",str(e)[:240])
                return {"mode":"local","reason":str(e)[:240]}

class PhysicalDomains:
    """Separate accepted native custody for the rig, room, and cross-clock.

    All calls are serialized by the authoritative renderer. Distinct
    contact sets retain their own accepted hash and numerical history;
    the browser still invalidates any context whose exact geometry was
    changed by another accepted solver. No cross-domain checkpoint reuse.
    """
    DOMAINS=("wardrobe","room","cross")
    def __init__(self,opener,*,memory_bytes,enabled,devices,exclusive_device=False,diagnostic_dir=None):
        self.exclusive_device=exclusive_device
        self.lock=threading.RLock();self.latest=None;self.closed=False
        self.domains={d:LocalPhysicalSessions(opener,memory_bytes=memory_bytes,enabled=enabled,devices=devices,capture=OneShotProposalCapture(diagnostic_dir) if d=="wardrobe" and diagnostic_dir else None) for d in self.DOMAINS}
    @property
    def latest_by_domain(self):return {k:v.latest for k,v in self.domains.items() if v.latest is not None}
    def payload_limit(self):return self.domains["wardrobe"].payload_limit()
    def observed(self,mode,reason=None,numerical=None,**details):
        self.latest=dict(mode=mode,reason=reason,numerical=numerical,observedAt=time.time(),**details)
    def close(self):
        self.closed=True
        # Each context interrupts its owned worker before waiting for
        # the per-domain lock, including a concurrent pending proposal.
        for context in self.domains.values():context.close()
    def call(self,q,valid):
        domain=q.get("domain","wardrobe")
        if not isinstance(domain,str) or domain not in self.domains or self.closed:return dict(mode="local",reason="Physical domain unavailable")
        with self.lock:
            context=self.domains[domain]
            cross=q.get("input",{}).get("localPhysical",{}).get("crossClock") is not None
            if q.get("kind")=="local-physical-propose" and "domain" in q and cross!=(domain=="cross"):
                return dict(mode="local",reason="Physical contact-set clock differs")
            if self.exclusive_device and q.get("kind")=="local-physical-propose":
                # Existing CUDA guard owns one exact numerical helper PID.
                # Do not open a competing context, or interrupt another
                # provisional endpoint. Park only its fully accepted state.
                try:
                    require_owner(q,valid," before domain switch")
                    for name,other in self.domains.items():
                        if name!=domain and other.session is not None and other.session.channel is not None:
                            other.session.park_local_physical()
                except PhysicalOwnerSuperseded as exc:
                    return dict(mode="superseded",reason=str(exc)[:240])
                except (OSError,SessionUnavailable,ValueError) as exc:
                    return dict(mode="local",reason=str(exc)[:240])
            result=context.call(q,valid)
            if context.latest:self.latest=dict(context.latest,domain=domain)
            return result

def cuda_opener(config):
    """Only trusted execution-host configuration can create this local
    factory. The exact existing auxiliary GPU guard and lease epoch still
    control real compute, even though the renderer is now on that host."""
    if sys.platform!="linux":raise SessionUnavailable("Colocated CUDA requires the measured Linux host")
    c=dict(config);bundle=c.get("bundle")
    if not isinstance(bundle,str) or not re.fullmatch("[0-9a-f]{64}",bundle):
        raise ValueError("Unverified colocated physical catalog")
    root=pathlib.Path("/workspace/biome-rental-cpu-runtime/textile")/bundle
    guard=root/"textile_session_guard.py"
    raw=(root/"manifest.json").read_bytes()
    if guard.is_symlink() or not guard.is_file() or digest(raw)!=bundle:
        raise SessionUnavailable("Exact colocated physical catalog missing")
    manifest=json.loads(raw)
    if digest(guard.read_bytes())!=manifest["files"]["textile_session_guard.py"] or manifest["kernel"]!=c["kernel"]:
        raise SessionUnavailable("Colocated guard source differs")
    def open_asset(asset,frame):
        cfg=dict(c,operation=str(c["operation"])+"/"+uuid.uuid4().hex,local_physical=True,
                 asset_sha256=digest(wire(asset)))
        def local(epoch):
            return Channel([sys.executable,"-B",str(guard),wire(cfg).decode()],
                memory_bytes=c["memory_bytes"],timeout=c.get("timeout"))
        return Coordinator(asset,c["kernel"],local,body_frame=frame,checkpoint_frames=c["checkpoint_frames"])
    open_asset.memory_bytes=c['memory_bytes']
    return open_asset

def metal_opener(source,catalog,idle):
    # Explicit host setup, never renderer policy. Existing exact catalog
    # admission and primary local-work check still apply even when slower.
    from textile_session_placement import Placement
    catalog=pathlib.Path(catalog)
    release=json.loads((catalog/"release.json").read_text())
    p=Placement(None,source,catalog,memory_bytes=release["memory_bytes"],
                pids=release["pids"],timeout=release.get("transport_timeout_s"))
    p.gpu_idle=idle
    def open_asset(asset,frame):return p.open_local_physical(asset,frame)
    open_asset.memory_bytes=p.local_physical_memory()
    return open_asset
