"""Owner selection of the two installed local Qwen3.5-9B checkpoints.

Only the desired configuration is written. The existing local scheduler and
ModelRuntime own draining, load, unload, native inference, and actual capacity.
"""
import json
from pathlib import Path
from urllib.request import Request, urlopen
import quinn_config as q

LABELS={q.MODEL_ALIAS:"Huihui Qwen3.5-9B (retained)",q.STANDARD_MODEL_ALIAS:"Qwen3.5-9B (standard)"}

def inventory():
    try:
        token=Path.home()/".local/share/biome-lmstudio/api-token"
        headers={"Authorization":"Bearer "+token.read_text().strip()} if token.is_file() else {}
        req=Request("http://127.0.0.1:1234/api/v1/models",headers=headers)
        with urlopen(req,timeout=3) as f:models=json.load(f)["models"]
        available=set();loaded=[]
        for m in models:
            key=m.get("key")
            if m.get("type")!="llm" or key not in LABELS:continue
            available.add(key)
            for i in m.get("loaded_instances",[]):
                c=i.get("config") or {}
                loaded.append(dict(model=key,context=c.get("context_length"),parallel=c.get("parallel")))
        return available,loaded
    except (OSError,ValueError,TypeError,KeyError):return None,[]

def selected(data,desired):
    if desired["generation"]:return desired["config"]["model"]
    try:
        model=json.loads((Path(data)/"resident.json").read_text()).get("model")
        if model in LABELS:return model
    except (OSError,ValueError,TypeError):pass
    return desired["config"]["model"]

def status(data,controller=None):
    desired=q.Store(data).read()
    model=selected(data,desired)
    active=getattr(controller,"model",None)
    available,loaded=inventory()
    phase=("Waiting for admitted thoughts to finish" if active and active!=model and controller.lanes.running else
           "Saved; waiting for scheduler switch" if active and active!=model else
           "Loaded" if any(i["model"]==model for i in loaded) else
           "Saved; waiting for next native inference")
    return dict(generation=desired["generation"],selected=model,schedulerModel=active,
                inventoryAvailable=available is not None,loaded=loaded,phase=phase,
                options=[dict(model=key,label=label,available=available is not None and key in available) for key,label in LABELS.items()])

def select(data,model,generation,controller=None):
    if model not in LABELS:raise ValueError("Unknown Quinn model")
    store=q.Store(data);desired=store.read()
    if type(generation) is not int or desired["generation"]!=generation:raise ValueError("Model configuration changed; refresh and retry")
    if desired["generation"] and desired["config"]["model"]==model:return status(data,controller)
    available,_=inventory()
    if available is None or model not in available:raise ValueError("Requested model is unavailable in the local LM Studio inventory")
    # The CAS preserves all existing user-edited lanes, budgets, prompts and
    # resource parameters byte-for-byte in the logical configuration.
    config=dict(desired["config"],model=model)
    store.submit(config,generation)
    return status(data,controller)
