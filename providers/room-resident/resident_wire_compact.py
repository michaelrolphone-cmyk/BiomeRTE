"""Lossless, self-describing compact model wire context.
The canonical observation, tools and durable evidence remain unchanged.
"""
import json
from copy import deepcopy

def size(v):
    return len(json.dumps(v,ensure_ascii=False,separators=(',',':')).encode())

FORMAT="Tables: columns name values in each row, common applies to every row; extra is an optional final object for row-specific fields. No facts omitted."

def table(items):
    if len(items)<2 or not all(isinstance(row,dict) for row in items):return items
    shared=set(items[0])
    for row in items[1:]:shared.intersection_update(row)
    # Keep input field ordering and all optional values exactly.
    keys=[k for k in items[0] if k in shared]
    common={k:items[0][k] for k in keys if all(json.dumps(row[k],sort_keys=True,ensure_ascii=False)==json.dumps(items[0][k],sort_keys=True,ensure_ascii=False) for row in items)}
    columns=[k for k in keys if k not in common]
    optional=any(set(row)-shared for row in items)
    rows=[]
    for row in items:
        values=[row[k] for k in columns]
        if optional:values.append({k:v for k,v in row.items() if k not in shared})
        rows.append(values)
    result={"$table":{"columns":columns,"rows":rows}}
    if common:result["$table"]["common"]=common
    if optional:result["$table"]["extra"]=True
    return result if size(result)<size(items) else items

def pack(value):
    if isinstance(value,list):
        result=[pack(v) for v in value]
        return table(result)
    if isinstance(value,dict):
        if set(value) in ({'$table'},{'$literal'}):return {'$literal':value}
        return {k:pack(v) for k,v in value.items()}
    return value

def unpack(value):
    if isinstance(value,list):return [unpack(v) for v in value]
    if isinstance(value,dict):
        if set(value)=={'$literal'}:return value['$literal']
        if set(value)=={"$table"}:
            t=value["$table"]
            return [dict(unpack(t.get("common",{})),**{k:unpack(v) for k,v in zip(t["columns"],row)},**(unpack(row[-1]) if t.get("extra") else {})) for row in t["rows"]]
        return {k:unpack(v) for k,v in value.items()}
    return value

# Only system-generated factual projections are candidates, not user-provided
# personality, message text, prompts, or output contracts.
FIELDS=("mediaCatalog","actionFeedback","activityContinuity","criticalEvidence","experienceReview",
        "android","androidEditor","learnedSkills","memories","workingMemory","androidOperation")

def _effects(value):
    if isinstance(value,dict):
        for k,v in value.items():
            if k=="physicalEffect" and isinstance(v,dict):
                yield v
            else:yield from _effects(v)
    elif isinstance(value,list):
        for v in value:yield from _effects(v)

def compact(context):
    result=dict(context)
    selected={k:deepcopy(result[k]) for k in FIELDS if k in result}
    effects=list(_effects(selected))
    common={}
    if len(effects)>1:
        for name in ("measured","meaning"):
            if name in effects[0] and all(name in e and e[name]==effects[0][name] for e in effects):
                common[name]=effects[0][name]
        if common:
            for e in effects:
                for name in common:e.pop(name)
            result["physicalEffectCommon"]=common
    result.update(selected)
    for k in FIELDS:
        if k in result:
            candidate=pack(result[k])
            if size(candidate)<size(result[k]):result[k]=candidate
    if result!=context:result["tableFormat"]=FORMAT+(" physicalEffectCommon supplies shared measured fields and interpretation for every physicalEffect." if common else "")
    return result

def expand(context):
    result=dict(context)
    result.pop("tableFormat",None)
    for k in FIELDS:
        if k in result:result[k]=unpack(result[k])
    common=result.pop("physicalEffectCommon",{})
    if common:
        for e in _effects({k:result[k] for k in FIELDS if k in result}):
            for key,value in common.items():e.setdefault(key,deepcopy(value))
    return result
