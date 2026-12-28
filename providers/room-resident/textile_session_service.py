"""Renderer-owned complete-contact-set transport, no world authority.

The existing renderer grant, room revision and physical action identity are
checked before and after a remote numerical frame. A returned frame is only
a candidate for the renderer's ordinary local acceptance/writeback.
"""
import json,os,pathlib,threading,time,uuid
import vast_compute as vast
from textile_session_placement import Placement
from textile_session import SessionUnavailable
class TextileSessions:
    def __init__(self,data,source):
        self.data=pathlib.Path(data);self.source=pathlib.Path(source);self.lock=threading.Lock()
        self.session=None;self.key=None;self.placement=None;self.closed=False
    def _close(self):
        if self.session:self.session.close()
        self.session=None;self.key=None
    def close(self):
        self.closed=True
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
            self.release_mtime=(catalog/"release.json").stat().st_mtime
        return self.placement
    def call(self,q,valid):
        begin=time.perf_counter();cpu=time.thread_time()
        result=self._call(q,valid)
        if q.get("kind") in ("prepare","cancel-prepare"):return result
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
                if q.get("kind") not in ("step","batch") or not valid(q):return {"mode":"local","reason":"Superseded physical owner"}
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
                if q.get("previousHash") not in (None,self.session.state_hash):
                    self._close();return {"mode":"local","reason":"Renderer checkpoint differs"}
                if q["kind"]=="batch":
                    b=self.session.advance_batch(q["inputs"],geometry=False)
                    if not valid(q):self._close();return {"mode":"local","reason":"Physical owner superseded during remote batch"}
                    metrics=b["metrics"]
                    init=next((x for x in reversed(self.session.stats[:-1]) if x.get("kind")=="initialization"),None)
                    if self.session.seq==len(b["frames"]) and init:metrics.update(handoffMs=init["wallMs"],handoffBytesOut=init["bytesOut"],handoffBytesIn=init["bytesIn"],assetBytes=init["assetBytes"],assetDeltaBytes=init["assetDeltaBytes"])
                    frames=[dict(checkpoint=x["checkpoint"],seq=x["receipt"]["seq"],stateHash=x["receipt"]["stateHash"],bodyFrame=x["receipt"]["bodyFrame"],
                        report=x["receipt"]["report"],handles=x["receipt"]["handles"],seams=x["receipt"].get("seams",[]),acceptedSeconds=x["receipt"]["acceptedSeconds"],
                        computeMs=x["receipt"]["computeMs"],sensory=x["receipt"]["sensory"]) for x in b["frames"]]
                    return dict(mode=self.session.mode,session=key,seq=self.session.seq,stateHash=self.session.state_hash,bodyFrame=self.session.body_frame,
                        frames=frames,rejected=b["rejected"],acceptedSeconds=sum(x["acceptedSeconds"] for x in frames),metrics=metrics)
                r=self.session.advance(q["input"],geometry=False)
                init=next((x for x in reversed(self.session.stats[:-1]) if x.get("kind")=="initialization"),None)
                if self.session.seq==1 and init:self.session.stats[-1].update(handoffMs=init["wallMs"],handoffBytesOut=init["bytesOut"],handoffBytesIn=init["bytesIn"],assetBytes=init["assetBytes"],assetDeltaBytes=init["assetDeltaBytes"])
                if not valid(q):
                    self._close();return {"mode":"local","reason":"Physical owner superseded during remote solve"}
                # State bytes cross only Mac loopback here. On the WAN the
                # fixed worker sent lossless delta, not full geometry.
                return {"mode":self.session.mode,"session":key,"seq":self.session.seq,"stateHash":self.session.state_hash,
                    "bodyFrame":self.session.body_frame,"checkpoint":self.session.checkpoint,
                    "report":r["report"],"handles":r["handles"],"seams":r.get("seams",[]),
                    "acceptedSeconds":r["acceptedSeconds"],"computeMs":r["computeMs"],"metrics":self.session.stats[-1]}
            except (OSError,ValueError,SessionUnavailable,KeyError,TypeError) as exc:
                self._close();return {"mode":"local","category":getattr(exc,"category","transport"),"reason":str(exc)[:240],"retryAfter":vast.VAST_STATUS_INTERVAL}
