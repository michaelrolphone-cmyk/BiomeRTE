"""Session-bound presentation telemetry; never a physical freshness receipt."""
import math,re,threading,time
STAGES=frozenset(("eye-accepted","eye-error","boot","state-ready","state-error","mount-start","mount-error","portrait-loading","portrait-ready","portrait-error","channel-open","channel-ready","channel-error","channel-stop","pose-queued","pose-received","pose-applied","cold-source-unavailable","pose-ack","wait-result","demand","demand-error","draw-start","draw-complete","draw-error","encode-start","encode-complete","encode-discarded","upload-accepted","upload-error"))
DETAILS=frozenset(("publication","poseAt","bodyClock","materialPending","generation","eligible","reason","frameBytes","httpStatus","error","child"))
def scrub(value):
    return re.sub(r"(?i)(?:bearer\s+\S+|https?://\S+|[a-f0-9]{32,})","[redacted]",value[:500])[:180]
class PresentationDiagnostics:
    def __init__(self):
        self.lock=threading.Lock();self.session=None;self.events={}
    def begin(self,session):
        with self.lock:self.session=session;self.events={}
    def record(self,value):
        if not isinstance(value,dict) or set(value)-({"session","source","stage"}|DETAILS):raise ValueError("invalid presentation diagnostic")
        source=value.get("source");stage=value.get("stage")
        if not isinstance(source,str) or not isinstance(stage,str) or source not in ("parent","child") or stage not in STAGES:raise ValueError("invalid presentation stage")
        entry={}
        for key,v in value.items():
            if key not in DETAILS:continue
            if key in ("publication","frameBytes","httpStatus"):
                if type(v) is not int or v<0:raise ValueError("invalid diagnostic count")
            elif key in ("poseAt","bodyClock"):
                if type(v) not in (int,float) or not math.isfinite(v):raise ValueError("invalid diagnostic clock")
            elif key in ("materialPending","eligible"):
                if type(v) is not bool:raise ValueError("invalid diagnostic flag")
            elif key in ("generation","child"):
                if not isinstance(v,str) or not re.fullmatch("[a-f0-9-]{32,36}",v):raise ValueError("invalid diagnostic identity")
                # This identity correlates stages, not the credential/session.
            elif key in ("error","reason"):
                if not isinstance(v,str):raise ValueError("invalid diagnostic text")
                v=scrub(v)
            entry[key]=v
        with self.lock:
            if not self.session or value.get("session")!=self.session:return False
            stages=self.events.setdefault(source,{})
            prior=stages.get(stage,{})
            stages[stage]={**entry,"at":time.time(),"count":prior.get("count",0)+1}
            return True
    def snapshot(self):
        with self.lock:return {source:{stage:dict(event) for stage,event in entries.items()} for source,entries in self.events.items()}
