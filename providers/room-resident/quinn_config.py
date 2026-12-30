"""Shared, versioned owner configuration for logical lanes and native servers.

This module is inert: importing, validating, saving desired configuration or
projecting a scheduler generation never starts a model or changes a live route.
A scheduler must explicitly report its full applied generation at a boundary.
"""
from __future__ import annotations
from copy import deepcopy
import fcntl,hashlib,json,math,os,time,tempfile,uuid
from pathlib import Path
from zoneinfo import ZoneInfo

MODEL_ALIAS="huihui-qwen3.5-9b-abliterated"
STANDARD_MODEL_ALIAS="qwen3.5-9b"
SUPPORTED_MODELS=(MODEL_ALIAS,STANDARD_MODEL_ALIAS)
MODEL_CONTEXT=262144
MODEL_BYTES=5627045248
PROJECTOR_BYTES=918166016
MODEL_REPO="mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF"
MODEL_REV="419ca34f424adbd9276c09e0271cb6b718e8da1d"
RUNTIME_REPO="https://github.com/ggml-org/llama.cpp.git"
RUNTIME_REV="7b923e60af99239b876f33c192b736623ab573cf"
ARTIFACTS={
 "model":{"name":"Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf","bytes":MODEL_BYTES,
          "sha256":"ea1858ef4dc4b648b8dbb44612962a0333e945060dd0545ac0f28d7c4416e4b3"},
 "projector":{"name":"Huihui-Qwen3.5-9B-abliterated.mmproj-f16.gguf","bytes":PROJECTOR_BYTES,
          "sha256":"56f07ff42fc9ab24fc06a93dce5a48fb2dbe08bff1a1c6e519d50af450820148"}}
# Native GGUF qwen35 metadata: 32 blocks, every fourth is full attention,
# four KV heads, key/value lengths both 256. Remaining layers are recurrent.
MODEL_GEOMETRY={"blockCount":32,"fullAttentionInterval":4,"kvHeads":4,"keyLength":256,"valueLength":256,
                "ssmStateSize":128,"ssmInnerSize":4096,"ssmGroups":16,"ssmConvKernel":4}
# ggml block formats: (elements per block, bytes per block).
CACHE_TYPES={"f32":(1,4),"f16":(1,2),"bf16":(1,2),"q8_0":(32,34),"q4_0":(32,18),
             "q4_1":(32,20),"q5_0":(32,22),"q5_1":(32,24),"iq4_nl":(32,18)}

def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()

def digest(value):return hashlib.sha256(canonical(value)).hexdigest()

def write_json(path,value):
    path=Path(path);path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix=".quinn-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(canonical(value)+b"\n");f.flush();os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

def lane(id,role,prompt_ref,reasoning,*,effort,learning=False,suggestions=True,context=32768):
    return dict(id=id,role=role,promptRef=prompt_ref,enabled=True,contextTokens=context,
                reasoningEffort=effort,reasoningTokens=reasoning,outputTokens=None,
                scheduling=dict(acceptSuggestions=suggestions,acceptSuggestedDepth=suggestions,acceptSuggestedBudget=suggestions,learningPass=learning))

def server(slots=1,context=32768):
    return dict(slots=slots,contextPerSlot=context,batch=2048,ubatch=512,cacheK="f16",cacheV="f16",
                gpuLayers="all",flashAttention="auto",threads=None,threadsBatch=None,
                reasoningBudget=-1,outputTokens=None,vision=True)

def default():
    return dict(schema=1,model=MODEL_ALIAS,backend="local",
       lanes=[lane("quick","quick","quick",0,effort="none",suggestions=False),
              lane("reflect","reflect","reflect",256,effort="minimal"),
              lane("critical","critical","critical",768,effort="minimal"),
              lane("deep","learning","deep",2048,effort="low",learning=True,suggestions=False)],
       prompts={},servers={"local":server(4),"rented":server(2)},
       retention=dict(retainDisk=True,pauseHours=8.,timezone="America/Boise",pauseStart=None))

def _int(v,name,minimum=1,maximum=None):
    if type(v) is not int or v<minimum or maximum is not None and v>maximum:
        raise ValueError("Invalid "+name)
    return v

def _text(v,name):
    if not isinstance(v,str) or not v.strip():raise ValueError("Invalid "+name)
    return v

def validate(value):
    """Validate the entire candidate atomically; preserve arbitrary lane IDs and roles.
    The only context limit comes from the actual pinned model metadata."""
    if not isinstance(value,dict) or value.get("schema")!=1:raise ValueError("Unsupported Quinn config schema")
    if value.get("model") not in SUPPORTED_MODELS:raise ValueError("Choose a supported installed Qwen3.5-9B release")
    if value.get("backend") not in ("local","rented"):raise ValueError("Invalid backend")
    rows=value.get("lanes")
    if not isinstance(rows,list):raise ValueError("Enumerate logical thinking lanes")
    ids=set()
    for row in rows:
        if not isinstance(row,dict):raise ValueError("Invalid lane")
        ident=_text(row.get("id"),"lane identity")
        if ident in ids:raise ValueError("Duplicate stable lane ID")
        ids.add(ident)
        for k in ("role","promptRef","reasoningEffort"):_text(row.get(k),k)
        if type(row.get("enabled")) is not bool:raise ValueError("Invalid lane enablement")
        size=_int(row.get("contextTokens"),"lane context",maximum=MODEL_CONTEXT)
        budget=_int(row.get("reasoningTokens"),"lane reasoning",minimum=0,maximum=size)
        output=row.get("outputTokens")
        if output is not None:
            _int(output,"lane output",maximum=size)
            if output<=budget:raise ValueError("Output allocation leaves no tokens for a final response")
        if "instruction" in row and not isinstance(row["instruction"],str):raise ValueError("Invalid lane instruction")
        scheduling=row.get("scheduling",{})
        if not isinstance(scheduling,dict) or any(type(scheduling.get(k,False)) is not bool for k in
            ("learningPass","acceptSuggestions","acceptSuggestedDepth","acceptSuggestedBudget")):
            raise ValueError("Invalid lane scheduling")
    prompts=value.get("prompts",{})
    if not isinstance(prompts,dict):raise ValueError("Invalid custom prompt registry")
    for ref,entry in prompts.items():
        _text(ref,"prompt reference")
        if ref in ("quick","reflect","critical","deep"):raise ValueError("Edit built-in layers in the owner system prompt")
        if not isinstance(entry,dict) or entry.get("base") not in ("quick","reflect","critical","deep") or not isinstance(entry.get("instruction"),str):
            raise ValueError("Custom prompt needs an existing base layer and instruction text")
    for backend in ("local","rented"):
        s=value.get("servers",{}).get(backend)
        if not isinstance(s,dict):raise ValueError("Missing server configuration")
        slots=_int(s.get("slots"),"physical server slots")
        ctx=_int(s.get("contextPerSlot"),"native slot context",maximum=MODEL_CONTEXT)
        # llama native int32 pool type is the hardware/runtime representability
        # limit, not a product cap on logical lanes.
        if slots*ctx>2147483647:raise ValueError("Total native context exceeds llama.cpp int32 capacity")
        batch=_int(s.get("batch"),"batch")
        _int(s.get("ubatch"),"microbatch",maximum=batch)
        if s.get("cacheK") not in CACHE_TYPES or s.get("cacheV") not in CACHE_TYPES:raise ValueError("Unsupported native KV cache type")
        if s.get("flashAttention") not in ("on","off","auto"):raise ValueError("Invalid native flash attention")
        if s.get("gpuLayers")!="all":_int(s.get("gpuLayers"),"GPU layers",minimum=0)
        for key in ("threads","threadsBatch","outputTokens"):
            if s.get(key) is not None:_int(s[key],key,maximum=ctx if key=="outputTokens" else None)
        _int(s.get("reasoningBudget"),"server reasoning budget",minimum=-1,maximum=ctx)
        if type(s.get("vision")) is not bool:raise ValueError("Invalid vision setting")
    r=value.get("retention",{})
    if type(r.get("retainDisk")) is not bool:raise ValueError("Invalid retention choice")
    hours=r.get("pauseHours")
    if type(hours) not in (int,float) or not math.isfinite(hours) or not 0<=hours<=24:raise ValueError("Invalid daily sleep duration")
    ZoneInfo(r["timezone"])
    if r.get("pauseStart") is not None:
        from datetime import time as clock
        clock.fromisoformat(r["pauseStart"])
    canonical(value)
    return deepcopy(value)

def server_args(config,backend,model_path,projector_path,*,port=18778):
    c=validate(config)
    if backend=="rented" and c["model"]!=MODEL_ALIAS:
        raise ValueError("The standard checkpoint is installed locally; rented artifacts remain attested only for Huihui")
    s=c["servers"][backend];total=s["slots"]*s["contextPerSlot"]
    args=["--model",str(model_path),"--alias",c["model"],"--host","127.0.0.1","--port",str(port),
          "--parallel",str(s["slots"]),"--ctx-size",str(total),"--no-kv-unified","--fit","off",
          "--batch-size",str(s["batch"]),"--ubatch-size",str(s["ubatch"]),
          "--cache-type-k",s["cacheK"],"--cache-type-v",s["cacheV"],"--flash-attn",s["flashAttention"],
          "--gpu-layers",str(s["gpuLayers"]),"--jinja","--reasoning-format","deepseek",
          "--reasoning-budget",str(s["reasoningBudget"]),"--metrics","--slots","--no-webui"]
    if s["vision"]:args+=["--mmproj",str(projector_path)]
    if s["threads"] is not None:args+=["--threads",str(s["threads"])]
    if s["threadsBatch"] is not None:args+=["--threads-batch",str(s["threadsBatch"])]
    if s["outputTokens"] is not None:args+=["--n-predict",str(s["outputTokens"])]
    return args

def memory_estimate(config,backend):
    c=validate(config);s=c["servers"][backend];g=MODEL_GEOMETRY
    attn=g["blockCount"]//g["fullAttentionInterval"]
    def row_bytes(width,kind):
        elems,bytes_=CACHE_TYPES[kind];return math.ceil(width/elems)*bytes_
    kv_per_token=attn*(row_bytes(g["kvHeads"]*g["keyLength"],s["cacheK"])+row_bytes(g["kvHeads"]*g["valueLength"],s["cacheV"]))
    kv=kv_per_token*s["contextPerSlot"]*s["slots"]
    weight_bytes,projector_bytes=(5627044256,921704480) if c["model"]==STANDARD_MODEL_ALIAS else (MODEL_BYTES,PROJECTOR_BYTES)
    full_weights=weight_bytes+(projector_bytes if s["vision"] else 0)
    return dict(contextPerSlot=s["contextPerSlot"],slots=s["slots"],totalContext=s["slots"]*s["contextPerSlot"],
                kvBytesPerToken=kv_per_token,kvBytes=kv,fullWeightFileBytes=full_weights,
                fullOffloadLowerBoundBytes=full_weights+kv,
                unknown=["recurrent state","CUDA graph/workspace","allocator padding","vision activation","driver and server"],
                meaning="Estimate only; file bytes plus nominal dense KV, not a measured GPU requirement. Require native startup and concurrent full-context benchmark.")

def schedule_state(retention,now=None):
    """Describe an explicitly configured daily window. An unset clock means
    no schedule, even if the owner has chosen an eight-hour retention plan."""
    from datetime import datetime,time as clock,timedelta
    if retention.get("pauseStart") is None or retention.get("pauseHours",0)==0:
        return dict(enabled=False,asleep=False)
    stamp=time.time() if now is None else float(now)
    zone=ZoneInfo(retention["timezone"]);local=datetime.fromtimestamp(stamp,zone)
    chosen=clock.fromisoformat(retention["pauseStart"])
    # The requested duration is elapsed hours, including DST transitions.
    candidates=[datetime.combine(local.date()+timedelta(days=offset),chosen,zone) for offset in (-1,0,1)]
    prior=max(x.timestamp() for x in candidates if x.timestamp()<=stamp)
    future=min(x.timestamp() for x in candidates if x.timestamp()>stamp)
    end=prior+retention["pauseHours"]*3600;asleep=stamp<end
    return dict(enabled=True,asleep=asleep,window=datetime.fromtimestamp(prior,zone).isoformat(),
                startAt=prior,endAt=end,nextTransition=end if asleep else future)


class Store:
    """Owner-authorized compare-and-swap desired config; applied receipt separate."""
    def __init__(self,data):
        self.root=Path(data)/"quinn-config";self.path=self.root/"desired.json";self.applied=self.root/"applied.json"
    def read(self):
        if not self.path.exists():return dict(generation=0,config=default(),sha256=digest(default()))
        row=json.loads(self.path.read_text());checked=validate(row["config"])
        if row["sha256"]!=digest(checked):raise ValueError("Quinn config integrity mismatch")
        _int(row["generation"],"config generation",minimum=1);return row
    def status(self):
        applied=json.loads(self.applied.read_text()) if self.applied.is_file() else None
        return dict(desired=self.read(),applied=applied)
    def submit(self,value,expected_generation):
        checked=validate(value);_int(expected_generation,"expected generation",minimum=0)
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        with (self.root/"lock").open("a+") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            old=self.read()
            if old["generation"]!=expected_generation:raise ValueError("Stale Quinn configuration generation")
            # Immutable generation evidence survives a later desired edit.
            archive=self.root/"generations";archive.mkdir(mode=0o700,exist_ok=True)
            write_json(archive/(str(old["generation"])+"-"+old["sha256"]+".json"),old)
            row=dict(generation=old["generation"]+1,config=checked,sha256=digest(checked),submittedAt=time.time())
            write_json(archive/(str(row["generation"])+"-"+row["sha256"]+".json"),row)
            write_json(self.path,row);return row
    def publish(self,receipt):
        generation=_int(receipt.get("appliedGeneration"),"applied generation",minimum=0)
        sha=_text(receipt.get("desiredSHA256"),"desired digest")
        if len(sha)!=64 or any(c not in "0123456789abcdef" for c in sha):raise ValueError("Invalid desired digest")
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        with (self.root/"lock").open("a+") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            current=self.read()
            if generation>current["generation"]:raise ValueError("Cannot apply an unsubmitted generation")
            if generation==current["generation"]:
                if sha!=current["sha256"]:raise ValueError("Applied receipt does not match desired generation")
            else:
                archive=self.root/"generations"/(str(generation)+"-"+sha+".json")
                if not archive.is_file() or digest(json.loads(archive.read_text())["config"])!=sha:
                    raise ValueError("Unknown prior generation")
            if self.applied.exists() and json.loads(self.applied.read_text())["appliedGeneration"]>generation:
                raise ValueError("Cannot overwrite a newer applied generation")
            write_json(self.applied,receipt)

class Lanes:
    """Scheduler-side projection: call reconcile only between admissions.
    Stable IDs retain state and in-flight ownership; removed lanes drain
    naturally and may be restored later. Physical slot concurrency is separate.
    """
    def __init__(self,prior_receipt=None):
        self.generation=-1;self.rows={};self.order=[];self.running={}
        self.last=deepcopy((prior_receipt or {}).get("priorResults",{}))
        self.cursor=0;self.native=None;self.native_active=set()
        self.native_desired=None;self.native_pending=set()
        self.sha=None;self.native_unknown=[];self.native_changes=[];self.native_attested=False
    def reconcile(self,desired,*,backend,actual_slots,actual_context,native_config=None,implicit_native_context=False):
        c=validate(desired["config"])
        if digest(c)!=desired["sha256"]:raise ValueError("Desired generation integrity mismatch")
        _int(actual_slots,"observed physical slots");_int(actual_context,"observed slot context",maximum=MODEL_CONTEXT)
        if desired["generation"]<self.generation:raise ValueError("Cannot apply older lane generation")
        new={row["id"]:deepcopy(row) for row in c["lanes"]};self.rows.update(new)
        self.order=[r["id"] for r in c["lanes"] if r["enabled"]]
        self.implicit_native_context=implicit_native_context;self.generation=desired["generation"];self.native=dict(slots=actual_slots,contextPerSlot=actual_context,backend=backend)
        self.requested_backend=c["backend"]
        configured=c["servers"][backend]
        # Server changes do not pretend to hot apply. Logical lane edits can
        # still be applied to the actually available slots and contexts.
        known=dict(native_config or {})
        known.update(slots=actual_slots,contextPerSlot=actual_context)
        if self.native_desired is not None:
            self.native_pending.update(k for k,v in configured.items() if self.native_desired.get(k)!=v)
        self.native_desired=deepcopy(configured)
        self.native_pending.difference_update(k for k,v in configured.items() if k in known and known[k]==v)
        changes=[k for k,v in configured.items() if (k in known and known[k]!=v) or k in self.native_pending]
        self.native_unknown=[k for k in configured if k not in known]
        self.native_changes=changes
        self.native_attested=native_config is not None and not self.native_unknown
        self.sha=desired["sha256"]
        return self.receipt(self.sha,changes,self.native_attested)
    def receipt(self,sha=None,changes=None,native_attested=None):
        return dict(schema=1,appliedGeneration=self.generation,desiredSHA256=sha or self.sha,appliedAt=time.time(),
                    native=deepcopy(self.native),nativeConfigAttested=self.native_attested if native_attested is None else native_attested,
                    restartRequired=deepcopy(self.native_changes if changes is None else changes),nativeUnknownFields=deepcopy(self.native_unknown),
                    requestedBackend=self.requested_backend,routeSwitchRequired=self.requested_backend!=self.native["backend"],
                    nativeActive=[dict(id=i,ticket=self.running[i]["ticket"]) for i in sorted(self.native_active)],
                    lanes=[dict(id=i,state=("generating" if i in self.native_active else "waiting-native" if i in self.running else "enabled"),
                                contextFits=self.implicit_native_context or self.rows[i]["contextTokens"]<=self.native["contextPerSlot"]) for i in self.order],
                    draining=[dict(id=i,ticket=t["ticket"]) for i,t in self.running.items() if i not in self.order],
                    priorResults=deepcopy(self.last))
    def available(self):
        if self.native is None:return []
        n=len(self.order)
        if not n:return []
        rotated=self.order[self.cursor%n:]+self.order[:self.cursor%n]
        return [deepcopy(self.rows[i]) for i in rotated if i not in self.running and (self.implicit_native_context or self.rows[i]["contextTokens"]<=self.native["contextPerSlot"])]
    def admit(self,ident,ticket=None):
        if ident not in {r["id"] for r in self.available()}:raise ValueError("Lane unavailable in measured server capacity")
        t=dict(ticket=ticket or uuid.uuid4().hex,lane=deepcopy(self.rows[ident]),generation=self.generation,admittedAt=time.time())
        self.running[ident]=t
        if self.order:self.cursor=(self.order.index(ident)+1)%len(self.order)
        return deepcopy(t)
    def native_enter(self,ident,ticket):
        t=self.running.get(ident)
        if not t or t["ticket"]!=ticket:raise ValueError("Lane ticket identity mismatch")
        if ident in self.native_active:return True
        if len(self.native_active)>=self.native["slots"]:return False
        self.native_active.add(ident);return True
    def native_leave(self,ident,ticket):
        t=self.running.get(ident)
        if not t or t["ticket"]!=ticket:raise ValueError("Lane ticket identity mismatch")
        self.native_active.discard(ident)
    def settled(self,ident,ticket,result_receipt):
        t=self.running.get(ident)
        if not t or t["ticket"]!=ticket:raise ValueError("Lane ticket identity mismatch")
        # Preserve receipt identity, not private model prompt or result text.
        if not isinstance(result_receipt,dict) or not isinstance(result_receipt.get("id"),str):raise ValueError("Actual durable result receipt required")
        self.last[ident]=dict(ticket=ticket,generation=t["generation"],receiptId=result_receipt["id"],status=result_receipt.get("status"),finishedAt=time.time())
        self.native_active.discard(ident);self.running.pop(ident);return deepcopy(self.last[ident])


def lane_wire(body,lane,*,prompt_tokens=None,actual_context=None):
    """Preserve existing OpenAI role/messages/tools/schema contract. Map only
    the owner-selected lane's native reasoning/output choices. No text truncation."""
    selected=deepcopy(body)
    selected["reasoning_effort"]=lane["reasoningEffort"]
    selected["thinking_budget_tokens"]=lane["reasoningTokens"]
    if lane.get("outputTokens") is None:selected.pop("max_tokens",None)
    else:selected["max_tokens"]=lane["outputTokens"]
    if prompt_tokens is not None:
        capacity=min(lane["contextTokens"],actual_context if actual_context is not None else lane["contextTokens"])
        requested=lane["outputTokens"] if lane.get("outputTokens") is not None else lane["reasoningTokens"]
        if prompt_tokens+requested>capacity:raise ValueError("Measured prompt and requested token allocation do not fit lane context")
        if lane.get("outputTokens") is None and actual_context is not None and lane["contextTokens"]<actual_context:
            selected["max_tokens"]=capacity-prompt_tokens
    return selected
