"""Renderer-owned complete-contact-set transport, no world authority.

The existing renderer grant, room revision and physical action identity are
checked before and after a remote numerical frame. A returned frame is only
a candidate for the renderer's ordinary local acceptance/writeback.
"""
import json,os,pathlib,threading,time,zlib
import vast_compute as vast
from textile_session_placement import Placement
from textile_session import SessionUnavailable
from textile_local_service import PhysicalDomains,physical_preference
import textile_cpu_local as cpu_local
class TextileSessions:
    def __init__(self,data,source,*,gpu_idle=lambda:False):
        self.gpu_idle=gpu_idle
        self.data=pathlib.Path(data);self.source=pathlib.Path(source);self.lock=threading.Lock()
        self.session=None;self.key=None;self.placement=None;self.local_placement=None;self.closed=False;self.batch_receipt=None
        self.cpu_catalog=None;self.cpu_release_stamp=None
        self.physical=PhysicalDomains(self._physical_open,memory_bytes=self._physical_memory,
                                            enabled=lambda:self._cpu_enabled() or physical_preference(self.data)=="qualified",
                                            devices=lambda:("portable",) if self._cpu_enabled() else ("cuda","metal"),
                                            diagnostic_dir=self.data/"physical-diagnostics")
    def _close(self):
        if self.session:self.session.close()
        self.session=None;self.key=None
    def close(self):
        self.closed=True
        self.physical.close()
        # Interrupt only the owned numerical channel if a resident shutdown
        # arrives during compute; never wait behind its request lock.
        active=self.session
        if active and active.channel:active.channel.close()
        with self.lock:
            self._close()
            if self.placement:self.placement.cancel_warm()
    def _placement(self):
        catalog=self.data/"vast-compute"/"textile-session-runtime"
        if self.placement is None or getattr(self,"release_mtime",None)!=(catalog/"release.json").stat().st_mtime:
            if not (catalog/"release.json").is_file():raise SessionUnavailable("Verified remote textile bundle unavailable")
            release=json.loads((catalog/"release.json").read_text())
            if self.placement:self.placement.cancel_warm()
            self.placement=Placement(vast.Settings(self.data),self.source,catalog,memory_bytes=release["memory_bytes"],
              pids=release["pids"],timeout=release.get("transport_timeout_s"))
            self.placement.gpu_idle=self.gpu_idle
            self.release_mtime=(catalog/"release.json").stat().st_mtime
        return self.placement
    def _cpu_enabled(self):
        return physical_preference(self.data)=="automatic" and cpu_local.configured(self.data)
    def _cpu_catalog(self):
        catalog=self.data/cpu_local.CATALOG
        stamp=(catalog/"release.json").stat().st_mtime_ns
        if self.cpu_catalog is None or self.cpu_release_stamp!=stamp:
            self.cpu_catalog=cpu_local.PortableCatalog(self.source,catalog);self.cpu_release_stamp=stamp
        return self.cpu_catalog
    def _physical_memory(self):
        if self._cpu_enabled():return self._cpu_catalog().memory
        return self._local_placement().local_physical_memory()
    def _physical_open(self,asset,frame):
        if self._cpu_enabled():return self._cpu_catalog().open_asset(asset,frame)
        return self._local_placement().open_local_physical(asset,frame)
    def _local_placement(self):
        # A separately qualified local GPU bundle must not replace the
        # currently selected WAN catalog or trigger a rental.
        catalog=self.data/"vast-compute"/"textile-local-device-runtime"
        path=catalog/"release.json"
        stamp=path.stat().st_mtime_ns
        if self.local_placement is None or getattr(self,"local_release_stamp",None)!=stamp:
            release=json.loads(path.read_text())
            self.local_placement=Placement(None,self.source,catalog,memory_bytes=release["memory_bytes"],pids=release["pids"],timeout=None)
            self.local_placement.gpu_idle=self.gpu_idle
            self.local_release_stamp=stamp
        return self.local_placement
    def call(self,q,valid):
        if isinstance(q.get("kind"),str) and q["kind"].startswith("local-physical-"):
            return {"mode":"local","reason":"Colocated physical input requires the local-only route"}
        begin=time.perf_counter();cpu=time.thread_time()
        result=self._call(q,valid)
        if q.get("kind") in ("prepare","cancel-prepare","batch-accepted"):return result
        if result.get("metrics"):
            result["metrics"].update(ownerCpuMs=(time.thread_time()-cpu)*1000,ownerWallMs=(time.perf_counter()-begin)*1000,
                ownerLoad=os.getloadavg()[0]/max(1,os.cpu_count() or 1))
        status={k:result[k] for k in ("mode","reason","category","session","seq","stateHash","bodyFrame","acceptedSeconds","metrics") if k in result}
        status["observedAt"]=time.time()
        try:vast.atomic_json(self.data/"vast-compute"/"textile-session-status.json",status)
        except OSError:pass
        return result
    def _call(self,q,valid):
        # Serialize a single authoritative renderer's complete contact set;
        # concurrently superseded requests cannot publish mixed state.
        with self.lock:
            try:
                if self.closed:return {"mode":"local","reason":"Numerical service closed"}
                key=q.get("session")
                if not isinstance(key,str) or not key or len(key)>128:return {"mode":"local","reason":"Invalid session identity"}
                if q.get("kind")=="batch-accepted":
                    if not valid(q):return {"mode":"local","reason":"Superseded batch acceptance owner"}
                    r=self.batch_receipt
                    if not r or r["session"]!=key:return {"mode":"local","reason":"Batch candidate receipt unavailable"}
                    n=q.get("acceptedIntervals");rejected=q.get("rejectedApplied") is True;clock=q.get("materialClock");base=r["baseClock"]
                    if type(n) is not int or n<0 or n>len(r["frames"]) or rejected and (n!=len(r["frames"]) or not r["rejected"]) or not isinstance(clock,dict) or not isinstance(base,dict):raise SessionUnavailable("Invalid accepted batch prefix")
                    last=r["frames"][n-1] if n else r["initial"]
                    if q.get("seq")!=last["seq"] or q.get("stateHash")!=last["stateHash"] or clock.get("acceptedSteps")!=base.get("acceptedSteps",-1)+n or clock.get("attemptedSteps")!=base.get("attemptedSteps",-1)+n+int(rejected):raise SessionUnavailable("Accepted batch material clock differs")
                    accepted=dict(r,frames=r["frames"][:n],rejected=r["rejected"] if rejected else None,materialClock=clock,acceptedIntervals=n,acceptedAt=time.time(),kind="renderer-accepted")
                    vast.atomic_json(self.data/"vast-compute"/"textile-session-batch-accepted.json",accepted)
                    return {"mode":"accepted","seq":last["seq"],"stateHash":last["stateHash"]}
                if q.get("kind") in ("prepare","cancel-prepare"):
                    if not valid(q):return {"mode":"local","reason":"Superseded physical owner"}
                    if q["kind"]=="cancel-prepare":
                        if self.placement:self.placement.cancel_warm()
                        return {"mode":"local","ready":False}
                    p=self._placement()
                    return dict(p.prepare(q.get("asset")),mode="preparing",ownerLoad=os.getloadavg()[0]/max(1,os.cpu_count() or 1))
                if q.get("kind")=="close":
                    if key==self.key:self._close()
                    return {"mode":"closed"}
                # A stale renderer must not silently restore the WAN-per-tick path.
                if q.get("kind")!="batch" or not isinstance(q.get("inputs"),list) or len(q["inputs"])<2:
                    return {"mode":"local","reason":"Single or dependent physical step stays local"}
                if not valid(q):return {"mode":"local","reason":"Superseded physical owner"}
                initial="asset" in q
                if initial and q.get("previousHash") is not None:
                    return {"mode":"local","reason":"Initial plan cannot claim a previous checkpoint"}
                if "asset" in q:
                    self._close()
                    p=self._placement()
                    # A new contact set begins only with the exact renderer
                    # state, never an old remote session checkpoint.
                    self.session=p.open(q["asset"],body_frame=q["previousBodyFrame"],checkpoint_frames=p.release["checkpoint_frames"],adaptive=bool(q.get("adaptive")))
                    self.key=key
                    if self.session.mode!="remote":
                        self._close()
                        return {"mode":"local","reason":"No eligible prepared rental CPU","retryAfter":vast.VAST_STATUS_INTERVAL}
                if not self.session or self.key!=key:return {"mode":"local","reason":"Session not current"}
                if (not initial and q.get("previousHash")!=self.session.state_hash
                        or q.get("previousBodyFrame")!=self.session.body_frame):
                    self._close();return {"mode":"local","reason":"Renderer checkpoint differs"}
                start_checkpoint={"seq":self.session.seq,"stateHash":self.session.state_hash}
                b=self.session.advance_batch(q["inputs"],geometry=False)
                if not valid(q):self._close();return {"mode":"local","reason":"Physical owner superseded during remote batch"}
                metrics=b["metrics"]
                device=metrics.get("accelerator",{}).get("device")
                metrics["backend"]=device or "cpu"
                init=next((x for x in reversed(self.session.stats[:-1]) if x.get("kind")=="initialization"),None)
                if self.session.seq==len(b["frames"]) and init:metrics.update(handoffMs=init["wallMs"],handoffBytesOut=init["bytesOut"],handoffBytesIn=init["bytesIn"],assetBytes=init["assetBytes"],assetDeltaBytes=init["assetDeltaBytes"])
                frames=[dict(checkpoint=x["checkpoint"],seq=x["receipt"]["seq"],stateHash=x["receipt"]["stateHash"],bodyFrame=x["receipt"]["bodyFrame"],
                    report=x["receipt"]["report"],handles=x["receipt"]["handles"],seams=x["receipt"].get("seams",[]),acceptedSeconds=x["receipt"]["acceptedSeconds"],
                    computeMs=x["receipt"]["computeMs"],sensory=x["receipt"]["sensory"]) for x in b["frames"]]
                self.batch_receipt=dict(kind="worker-verified-candidate",session=key,owner=q.get("owner"),initial=start_checkpoint,baseClock=q.get("baseClock"),frames=[
                    {k:x["receipt"][k] for k in ("seq","stateHash","previousHash","inputHash","bodyFrame","acceptedSeconds","report","sensory","handles","seams")} for x in b["frames"]],
                    rejected=b["rejected"],metrics=metrics,verifiedAt=time.time())
                vast.atomic_json(self.data/"vast-compute"/"textile-session-batch-candidate.json",self.batch_receipt)
                return dict(mode="metal" if device=="metal" else self.session.mode,session=key,seq=self.session.seq,stateHash=self.session.state_hash,bodyFrame=self.session.body_frame,
                    initial=start_checkpoint,frames=frames,rejected=b["rejected"],acceptedSeconds=sum(x["acceptedSeconds"] for x in frames),metrics=metrics)
            except (OSError,ValueError,SessionUnavailable,KeyError,TypeError,zlib.error) as exc:
                self._close();return {"mode":"local","category":getattr(exc,"category","transport"),"reason":str(exc)[:240],"retryAfter":vast.VAST_STATUS_INTERVAL}
