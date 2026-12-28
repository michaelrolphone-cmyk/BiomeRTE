"""Optional SenseNova decision evidence. No model startup or action dispatch."""
from copy import deepcopy
import base64
import hashlib
import inference_observations
import json
import math
from pathlib import Path
import subprocess
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

MODEL="SenseNova-Decision"
MAX_OPTIONS=255 # upstream choice protocol
ROOT=Path.home()/".local/share/sensenova-decision-4b"
MODEL_FILE="SenseNova-Decision-4B-Q4_K_M.gguf"
VISION_FILE="mmproj-SenseNova-Decision-4B-F16.gguf"
WEIGHT_REVISION="017e641316c3999ecac2ffcd88f678a0280994ce"
SOURCE_REVISION="757d60d89cd1759679ca64eee1ab281520644e58"

def _encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)

def action_candidates(observation):
    """Map only actual currently offered actions; preserve parameterized options."""
    candidates={}
    available=observation.get("available") or {}
    ui=observation.get("android") or {}
    def add(action,target=None,fields=None,label=None):
        operation={"action":action}
        if target is not None:operation["target"]=target
        if fields:operation.update(fields)
        ident="a_"+hashlib.sha256(_encoded(operation).encode()).hexdigest()[:24]
        if ident not in candidates:
            candidates[ident]={"id":ident,"operation":operation,"description":label or (" ".join(str(x) for x in (action,target) if x))}
    for action,targets in available.items():
        if action=="decision_assist":continue
        if not isinstance(targets,(list,tuple)) or not targets:
            add(action);continue
        for target in targets:
            # Include the actual general touch action; visible control candidates
            # give it concrete coordinates without hiding other possible touches.
            add(action,target)
            if action=="phone" and target in ("tap","hold") and not (ui.get("sensitive") or ui.get("blocked")):
                for node in ui.get("nodes",[]):
                    if not (node.get("clickable") or node.get("editable")):continue
                    x,y=node.get("x"),node.get("y")
                    if any(type(v) not in (float,int) or not math.isfinite(v) or not 0<=v<=1000 for v in (x,y)):continue
                    label=node.get("label") or node.get("hint") or "visible control"
                    add(action,target,{"input":{"x":x,"y":y}},f"{target} visible control {label} at {x},{y}")
    return candidates

def _image(value):
    if isinstance(value,inference_observations.PinnedImage):return inference_observations.ImageAsset(value)
    if isinstance(value,(bytes,bytearray)):
        fmt="png" if bytes(value).startswith(b"\x89PNG\r\n\x1a\n") else "jpeg" if bytes(value).startswith(b"\xff\xd8") else None
        if fmt is None:raise ValueError("Expected an observed PNG or JPEG image")
        return dict(type="image",format=fmt,data_base64=base64.b64encode(value).decode("ascii"))
    if isinstance(value,str):
        header,sep,data=value.partition(",")
        formats={"data:image/png;base64":"png","data:image/jpeg;base64":"jpeg","data:image/jpg;base64":"jpeg"}
        if sep and header in formats:
            base64.b64decode(data,validate=True)
            return dict(type="image",format=formats[header],data_base64=data)
    raise ValueError("Expected observed image bytes or an image data URL")

def _state(observation):
    # Pass observation facts, not raw model thoughts, stored private dialogue,
    # credentials, screen data from protected UI, or file locations.
    state={k:deepcopy(observation[k]) for k in ("available","posture","phoneHeld","near","placement","view","localTime",
        "energySense","recording","lastRecording","latestMedia","lastOutcome","lastRoomOutcome","androidOperation",
        "clothingFit","hairFit","ringLight","objects","lamp","unread","phoneService","shadowViews") if k in observation}
    ui=observation.get("android") or {}
    state["android"]={k:deepcopy(ui[k]) for k in ("package","device","online","blocked","sensitive","observedAt","observationAgeSeconds") if k in ui}
    if not (ui.get("sensitive") or ui.get("blocked")):
        state["android"]["controls"]=[{k:node[k] for k in ("label","hint","x","y","bounds","clickable","editable","focused","checked","selected","editorState","textUnits") if k in node} for node in ui.get("nodes",[])]
    turns=observation.get("roomTurns") or {}
    state["roomTurns"]={k:deepcopy(turns[k]) for k in ("latestOwnerMessageId","latestCoachMessageId","latestResidentMessageId","perceivedThroughId","incomingAfterLastResidentMessage") if k in turns}
    return state

def build_request(observation,question,kind="choice",images=None):
    """Create official structured request and exact candidate map, without inference."""
    if kind not in ("choice","bbox","verify"):raise ValueError("Unsupported decision question kind")
    if not isinstance(question,str) or not question.strip():raise ValueError("A decision question is required")
    state=_state(observation)
    assets={};views={}
    ui=observation.get("android") or {}
    for name,value in (images or {}).items():
        if value is None:continue
        if name=="android" and (ui.get("sensitive") or ui.get("blocked")):continue
        asset=_image(value)
        identity=asset["observation"] if isinstance(asset,inference_observations.ImageAsset) else asset["data_base64"]
        key="view_"+hashlib.sha256((str(name)+identity).encode()).hexdigest()[:24]
        assets[key]=asset;views[name]=key
    if views:state["observedViews"]=views
    candidates={}
    if kind=="choice":
        candidates=action_candidates(observation)
        if not candidates:raise ValueError("No currently observed action candidates")
        rows=list(candidates.values())
        # Provider's actual per-question upper bound: don't drop candidates.
        # Independent batches return a shortlist, not an invented global winner.
        questions={f"choice_{i//MAX_OPTIONS}":{"type":"choice","instructions":question,
             "criteria":{row["id"]:row["description"] for row in rows[i:i+MAX_OPTIONS]}} for i in range(0,len(rows),MAX_OPTIONS)}
    elif kind=="bbox":
        if len(assets)!=1:raise ValueError("Bounding-box grounding needs exactly one observed image")
        questions={"result":{"type":"box","instructions":question}}
    else:
        questions={"result":{"type":"noul","instructions":question}}
    payload={"model":MODEL,"state":state,"questions":questions}
    if assets:payload["assets"]=assets
    return payload,candidates

def _probability(value):
    if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=1:
        raise ValueError("Invalid decision probability")
    return value

def interpret_response(response,kind,candidates):
    """Return advisory evidence, never authorize or dispatch a selected action."""
    answers=response.get("answers") if isinstance(response,dict) else None
    if not isinstance(answers,dict):raise ValueError("Missing decision answers")
    if response.get("model",MODEL)!=MODEL:raise ValueError("Unexpected decision provider identity")
    if kind=="choice":
        groups=[list(candidates)[i:i+MAX_OPTIONS] for i in range(0,len(candidates),MAX_OPTIONS)]
        expected={f"choice_{i}" for i in range(len(groups))}
        if set(answers)!=expected:raise ValueError("Decision answers do not match candidate groups")
        finalists=[]
        for i,group in enumerate(groups):
            answer=answers[f"choice_{i}"];ident=answer.get("choice")
            if ident not in group:raise ValueError("Unrecognized decision candidate ID")
            probabilities=answer.get("probabilities",{})
            if not isinstance(probabilities,dict) or set(probabilities)-set(group):raise ValueError("Unknown candidate probability ID")
            probabilities={key:_probability(v) for key,v in probabilities.items()}
            result={"candidate":deepcopy(candidates[ident]),"probabilities":probabilities}
            if "confidence" in answer:result["confidence"]=_probability(answer["confidence"])
            finalists.append(result)
        evidence={"kind":"choice","advisory":True,"finalists":finalists}
        if len(finalists)==1:evidence["selected"]=finalists[0]["candidate"]
        else:evidence["meaning"]="Provider maximum requires independent batches; finalists are not a global selection."
        return evidence
    if set(answers)!={"result"}:raise ValueError("Decision result ID missing")
    answer=answers["result"]
    if kind=="verify":
        return {"kind":"verify","advisory":True,"probabilityTrue":_probability(answer.get("noul")),
                "meaning":"A model estimate, not an execution or delivery receipt."}
    if kind=="bbox":
        box=answer.get("box") or answer.get("bbox")
        if not isinstance(box,dict):raise ValueError("Bounding box missing")
        names=("left","top","right","bottom") if "left" in box else ("x1","y1","x2","y2")
        x1,y1,x2,y2=(_probability(box.get(k)) for k in names)
        if x2<x1 or y2<y1:raise ValueError("Invalid bounding box ordering")
        result={"kind":"bbox","advisory":True,"box":{"x1":x1,"y1":y1,"x2":x2,"y2":y2},
                "center1000":{"x":round((x1+x2)*500),"y":round((y1+y2)*500)}}
        if "confidence" in answer:result["confidence"]=_probability(answer["confidence"])
        return result
    raise ValueError("Unsupported decision question kind")

def capture_shadow_snapshot(service,now=None):
    """Reuse current grounded observation and existing owner-safe viewport buffers."""
    now=time.time() if now is None else now
    world=service.world
    with world.lock,world.db:
        observed=deepcopy(world.observe(now));images={};views={}
        ui=world.device.current(now) or {}
        def metadata(stamp,**more):
            result=dict(more)
            if isinstance(stamp,(int,float)) and stamp>0:
                result.update(observedAt=stamp,ageSeconds=max(0,now-stamp))
            return result
        screen=getattr(service,"screen",None);screen_view=getattr(service,"screen_view",None)
        android_view=metadata(getattr(service,"screen_at",None),cachedView=screen_view,currentView=ui.get("view"))
        if ui.get("sensitive") or ui.get("blocked"):android_view["status"]="protected or unavailable"
        elif not world.device.live_observation():android_view["status"]="device disconnected"
        elif not screen:android_view["status"]="no cached image"
        elif not screen_view or screen_view!=ui.get("view"):android_view["status"]="cached view identity mismatch"
        else:
            android_view["status"]="matching cached observation"
            images["android"]=screen
        eye,eye_revision,stamp,material=inference_observations.eye(service,now)
        room_view=metadata(stamp,cachedRevision=eye_revision,currentRevision=world.s.get("roomRevision"))
        if not eye:room_view["status"]="no cached image"
        elif eye_revision is None or eye_revision!=world.s.get("roomRevision"):room_view["status"]="cached revision mismatch"
        else:
            room_view["status"]="matching cached room revision"
            room_view["meaning"]="A historical image may differ from current body motion despite the matching room revision."
            room_view["materialState"]=material
            images["room"]=eye
        observed["shadowViews"]={"room":room_view,"android":android_view}
        return observed,images

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

class LocalDecisionProvider:
    """Dormant fallback; explicit enablement is required for every client instance.

    The pinned split GGUF model/projector use the native one-shot binary.
    HTTP mode only connects to an explicitly started loopback service;
    this module never starts a server or a background process.
    """
    def __init__(self,*,enabled=False,mode="cli",root=ROOT,endpoint="http://127.0.0.1:18777",timeout=None,context=16384):
        self.enabled=enabled is True;self.mode=mode;self.root=Path(root);self.timeout=timeout;self.context=context
        parsed=urlsplit(endpoint)
        if parsed.scheme!="http" or parsed.hostname not in ("127.0.0.1","::1") or parsed.username or parsed.password or parsed.path not in ("","/") or parsed.query or parsed.fragment:
            raise ValueError("Local provider endpoint must be a loopback HTTP origin")
        self.endpoint=endpoint.rstrip("/")
    def predict(self,payload):
        if not self.enabled:raise RuntimeError("SenseNova local decision provider is disabled")
        payload,_,images=inference_observations.prepare(payload)
        raw=_encoded(payload).encode()
        if self.mode=="http":
            headers={"Content-Type":"application/json"}
            if payload.get("assets"):headers["SenseNova-Danger-Zone-Images"]="true"
            request=Request(self.endpoint+"/v1/decisions",data=raw,headers=headers,method="POST")
            with build_opener(ProxyHandler({}),_NoRedirect()).open(request,timeout=self.timeout) as reply:result=json.load(reply)
            inference_observations.verify(images)
            return result
        if self.mode!="cli":raise ValueError("Unsupported local decision transport")
        import os
        binary=self.root/"source/build/metal/bin/sensenova-decision-infer"
        model=self.root/"weights"/MODEL_FILE;vision=self.root/"weights"/VISION_FILE
        if not all(x.is_file() for x in (binary,model,vision)):raise RuntimeError("SenseNova installation incomplete")
        env=dict(os.environ,SENSENOVA_DECISION_MAX_CTX=str(self.context))
        result=subprocess.run([str(binary),str(model),str(vision)],input=raw,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,timeout=self.timeout,check=True)
        inference_observations.verify(images)
        return json.loads(result.stdout)

def assess(provider,observation,question,kind="choice",images=None):
    """Shared provider-neutral entry point; transport is injected, never auto-selected."""
    payload,candidates=build_request(observation,question,kind,images)
    return interpret_response(provider.predict(payload),kind,candidates)
