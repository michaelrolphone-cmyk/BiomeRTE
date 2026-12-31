"""Shared Quinn configuration consumed by the existing local native scheduler.

Logical lane changes never start a model, alter a native load profile, rent
compute or replace world/goal state. Removed and edited work drains naturally.
"""
from copy import deepcopy
import json, threading
from pathlib import Path
import quinn_config as q

DEPTHS={"quick":"none","reflect":"minimal","critical":"minimal","deep":"low"}
BASE_BUDGET={"quick":0,"reflect":256,"critical":768,"deep":2048}

def resolve(row, config):
    ref=row["promptRef"]
    if ref in DEPTHS:
        return dict(base=ref,instruction=row.get("instruction",""))
    entry=config.get("prompts",{}).get(ref)
    if entry is None:return None
    return dict(base=entry["base"],instruction="\n".join(x for x in (entry["instruction"],row.get("instruction","")) if x))

def configured_native(model, slots_hint):
    """Existing local runtime load profile, not attested native capacity."""
    path=Path.home()/".local/share/biome-model-runtime/config.json"
    options={}
    try:
        c=json.loads(path.read_text());options=dict(c.get("default_load",{}) if model==c.get("default_llm_model") else {})
        options.update(c.get("model_load_overrides",{}).get(model,{}))
    except (OSError,ValueError,TypeError):pass
    context=options.get("context_length",32768)
    return dict(slots=slots_hint,contextPerSlot=context if type(context) is int and context>0 else 32768,
                known={},source="existing native load profile; not attested")

def observed_native(model, instance=None):
    """Read only LM Studio loaded-instance metadata; no admission or load."""
    import urllib.request
    token=Path.home()/".local/share/biome-lmstudio/api-token"
    headers={}
    try:
        if token.is_file():headers["Authorization"]="Bearer "+token.read_text().strip()
        req=urllib.request.Request("http://127.0.0.1:1234/api/v1/models",headers=headers)
        with urllib.request.urlopen(req,timeout=3) as f:r=json.load(f)
        hits=[(m,i) for m in r.get("models",[]) for i in m.get("loaded_instances",[]) if
              (instance and i.get("id")==instance) or (not instance and (m.get("key")==model or i.get("id")==model))]
        if len(hits)!=1:return None
        _,entry=hits[0];c=entry.get("config") or {}
        slots,context=c.get("parallel"),c.get("context_length")
        if type(slots) is not int or slots<=0 or type(context) is not int or context<=0:return None
        known={"slots":slots,"contextPerSlot":context}
        for source,field in (("eval_batch_size","batch"),("physical_batch_size","ubatch")):
            if type(c.get(source)) is int:known[field]=c[source]
        if c.get("flash_attention") is True:known["flashAttention"]="on"
        elif c.get("flash_attention") is False:known["flashAttention"]="off"
        return dict(slots=slots,contextPerSlot=context,known=known,source="LM Studio loaded instance",instance=entry["id"])
    except (OSError,ValueError,KeyError,TypeError):return None

class Controller:
    def __init__(self,data,model,slots_hint,*,native=None):
        self.data=Path(data);self.model=model;self.store=q.Store(data);self.lock=threading.RLock()
        try:prior=json.loads(self.store.applied.read_text())
        except (OSError,ValueError,KeyError):prior=None
        self.lanes=q.Lanes(prior);self.slots={};self.rows={};self.order=[]
        self.native=native or configured_native(model,slots_hint)
        self.desired=None;self.error=None;self.seeded=False;self.last_receipt=None
        self.refresh(force=True)
    def refresh(self,*,force=False):
        with self.lock:
            try:
                desired=self.store.read()
                # A desired model is applied only at the drained cohort
                # boundary; never relabel already admitted work.
                if self.desired is not None and self.model in q.SUPPORTED_MODELS and desired["config"]["model"]!=self.model:return False
                if not force and self.desired and desired["sha256"]==self.desired["sha256"] and desired["generation"]==self.desired["generation"]:return False
                config=desired["config"]
                self.lanes.reconcile(desired,backend="local",actual_slots=self.native["slots"],actual_context=self.native["contextPerSlot"],native_config=self.native["known"] or None,implicit_native_context=desired["generation"]==0)
                self.desired=desired;self.error=None
                self.rows={r["id"]:r for r in config["lanes"]};self.order=list(self.rows)
                for i,ident in enumerate(self.order,1):
                    row=self.rows[ident]
                    slot=self.slots.setdefault(ident,dict(slot=i,laneId=ident,resourceKey="quinn:"+ident,status="idle"))
                    if ident not in self.lanes.running:slot.update(slot=i,role=row["role"],depth=(resolve(row,config) or {}).get("base",row["promptRef"]),reasoning=row["reasoningEffort"]!="none")
                self.publish()
                return True
            except (OSError,ValueError,KeyError,TypeError) as exc:
                self.error=str(exc)
                if self.desired is None:
                    prior=self.store.applied
                    try:
                        receipt=json.loads(prior.read_text());generation=receipt["appliedGeneration"];sha=receipt["desiredSHA256"]
                        desired=json.loads((self.store.root/"generations"/(str(generation)+"-"+sha+".json")).read_text())
                        assert desired["generation"]==generation and desired["sha256"]==sha
                    except (OSError,ValueError,KeyError,TypeError,AssertionError):
                        desired=dict(generation=0,config=q.default(),sha256=q.digest(q.default()))
                    self.lanes.reconcile(desired,backend="local",actual_slots=self.native["slots"],actual_context=self.native["contextPerSlot"],native_config=self.native["known"] or None,implicit_native_context=desired["generation"]==0)
                    self.desired=desired;self.rows={r["id"]:r for r in desired["config"]["lanes"]};self.order=list(self.rows)
                    for i,ident in enumerate(self.order,1):
                        row=self.rows[ident];self.slots[ident]=dict(slot=i,laneId=ident,resourceKey="quinn:"+ident,status="idle",role=row["role"],depth=(resolve(row,desired["config"]) or {}).get("base",row["promptRef"]),reasoning=row["reasoningEffort"]!="none")
                    self.publish()
                return False
    def switch_model(self,model,slots_hint):
        with self.lock:
            if self.lanes.running or self.lanes.native_active:return False
            desired=self.store.read()
            if desired["config"]["model"]!=model:return False
            prior=(self.model,self.native)
            self.model=model
            self.native=configured_native(model,slots_hint)
            if not self.refresh(force=True):
                self.model,self.native=prior
                return False
            return True
    def attest(self,instance):
        with self.lock:
            # Read only once per loaded cohort unless actual capacity becomes
            # different; the native slot manager independently owns admission.
            if (self.lanes.native_active and self.native.get("instance")==instance and
                self.native.get("source")=="LM Studio loaded instance"):return
            actual=observed_native(self.model,instance)
            if actual is not None:
                self.native=actual
                # Capacity attestation cannot advance the desired generation:
                # the scheduler reconciles logical edits only between launch
                # batches. Already admitted work remains frozen.
                self.lanes.reconcile(self.desired,backend="local",actual_slots=actual["slots"],actual_context=actual["contextPerSlot"],
                                     native_config=actual["known"],implicit_native_context=self.desired["generation"]==0)
                self.publish()
    def publish(self):
        receipt=self.lanes.receipt()
        receipt["native"].update(source=self.native["source"],actualModel=self.model,knownSettings=deepcopy(self.native["known"]))
        receipt["nativeContextAttested"]=self.native["source"]=="LM Studio loaded instance"
        receipt["unresolvedPrompts"]=[r["id"] for r in self.rows.values() if r["enabled"] and resolve(r,self.desired["config"]) is None]
        receipt["modelSwitchRequired"]=self.model!=self.desired["config"]["model"]
        if self.error:receipt["configurationError"]=self.error
        configured=self.desired["config"]["servers"]["local"]
        if configured.get("flashAttention")=="auto" and self.native["known"].get("flashAttention") in ("on","off"):
            receipt["restartRequired"]=[k for k in receipt["restartRequired"] if k!="flashAttention"]
        try:self.store.publish(receipt)
        except (OSError,ValueError,KeyError,TypeError) as exc:receipt["configurationError"]=str(exc)
        self.last_receipt=deepcopy(receipt)
        return receipt
    def threads(self):
        with self.lock:
            result=[]
            for ident in self.order+[i for i in self.lanes.running if i not in self.rows]:
                slot=deepcopy(self.slots[ident]);row=self.rows.get(ident)
                if ident in self.lanes.running:
                    if row is None or not row["enabled"]:slot["draining"]=True
                elif not row["enabled"]:slot["status"]="disabled"
                elif not resolve(row,self.desired["config"]):slot["status"]="prompt unavailable"
                elif self.desired["generation"]>0 and row["contextTokens"]>self.native["contextPerSlot"]:slot["status"]="native context unavailable"
                result.append(slot)
            return result
    def plan(self,pending,*,night=False,done=False):
        with self.lock:
            candidates=[r for r in self.lanes.available() if resolve(r,self.desired["config"]) is not None]
            if night:
                if self.lanes.running or done:return []
                candidates=[r for r in candidates if r.get("scheduling",{}).get("learningPass") or resolve(r,self.desired["config"])["base"]=="deep"][:1]
            else:candidates=candidates[:max(0,self.native["slots"]-len(self.lanes.running))]
            result=[]
            for row in candidates:
                sched=row.get("scheduling",{})
                proposal=pending.pop(0) if not night and self.seeded and pending and sched.get("acceptSuggestions") else {}
                effective=deepcopy(row);profile=resolve(row,self.desired["config"])
                if self.desired["generation"]==0:effective["contextTokens"]=self.native["contextPerSlot"]
                if proposal and sched.get("acceptSuggestedDepth",sched.get("acceptSuggestions",False)) and proposal.get("depth") in DEPTHS:
                    profile["base"]=proposal["depth"]
                    if row["reasoningEffort"]==DEPTHS.get(row["promptRef"]):effective["reasoningEffort"]=DEPTHS[profile["base"]]
                if proposal and sched.get("acceptSuggestedBudget",sched.get("acceptSuggestions",False)):
                    fallback=BASE_BUDGET[profile["base"]] if self.desired["generation"]==0 else effective["reasoningTokens"]
                    effective["reasoningTokens"]=0 if effective["reasoningEffort"]=="none" else max(fallback,proposal.get("budgetTokens",BASE_BUDGET[profile["base"]]) or 0)
                if effective["reasoningTokens"]>=effective["contextTokens"] or (effective.get("outputTokens") is not None and effective["reasoningTokens"]>=effective["outputTokens"]):
                    effective["reasoningTokens"]=row["reasoningTokens"]
                result.append((row,effective,profile,proposal))
            if result and not night:self.seeded=True
            return result
    def admit(self,row,effective,profile,proposal,ticket,topic,now):
        with self.lock:
            ident=row["id"]
            if (len(self.lanes.running)>=self.native["slots"] or row!=self.rows.get(ident) or
                ident not in {r["id"] for r in self.lanes.available()}):return None
            t=self.lanes.admit(ident,ticket);slot=self.slots[ident]
            slot.update(role=row["role"],depth=profile["base"],reasoning=effective["reasoningEffort"]!="none",status="thinking",attention=topic,started=now,ticket=ticket,generation=t["generation"])
            execution=dict(row=deepcopy(effective),profile=deepcopy(profile),generation=t["generation"],id=ident,
                           slot=slot["slot"],resourceKey=slot["resourceKey"],explicit=t["generation"]>0)
            self.publish();return execution
    def native_enter(self,execution,ticket,instance,*,attest=True):
        with self.lock:
            if attest:self.attest(instance)
            ident=execution["id"]
            if not self.lanes.native_enter(ident,ticket):raise ValueError("Native Quinn slot receipt exceeds observed capacity")
            if execution["explicit"] and execution["row"]["contextTokens"]>self.native["contextPerSlot"]:
                self.lanes.native_leave(ident,ticket)
                raise ValueError("Configured lane context exceeds the loaded native context")
            self.publish()
    def native_leave(self,execution,ticket):
        with self.lock:
            self.lanes.native_leave(execution["id"],ticket);self.publish()
    def settled(self,ident,ticket,receipt):
        with self.lock:
            value=self.lanes.settled(ident,ticket,receipt)
            self.slots[ident].update(status="idle")
            if ident in self.rows:
                row=self.rows[ident];profile=resolve(row,self.desired["config"])
                self.slots[ident].update(slot=self.order.index(ident)+1,role=row["role"],
                    depth=(profile or {}).get("base",row["promptRef"]),reasoning=row["reasoningEffort"]!="none")
            self.publish();return value


def record_result(db, execution, ticket, status, now):
    """Durable scheduler receipt, separate from the cognitive result and world action."""
    db.execute("""CREATE TABLE IF NOT EXISTS quinn_lane_receipts(
        ticket TEXT PRIMARY KEY,lane_id TEXT NOT NULL,generation INTEGER NOT NULL,
        status TEXT NOT NULL,finished REAL NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO quinn_lane_receipts VALUES(?,?,?,?,?)",
               (ticket,execution["id"],execution["generation"],status,now))
    row=db.execute("SELECT lane_id,generation,status FROM quinn_lane_receipts WHERE ticket=?",(ticket,)).fetchone()
    if tuple(row)!=(execution["id"],execution["generation"],status):raise ValueError("Quinn lane result receipt conflict")
    return dict(id="quinn:"+ticket,status=status)
