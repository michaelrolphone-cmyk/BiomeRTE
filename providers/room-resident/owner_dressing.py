"""Return the resident to the observed origin of an owner-triggered garment change."""
from copy import deepcopy
import room_paths

POSE=("x","z","yaw","distance","posture","phoneHeld","closetOpen","outfit","hair")

def origin(state, now):
    p={k:state[k] for k in ("x","z","yaw","posture","phoneHeld","outfit")}
    g=(state.get("residentMind") or {}).get("novaGoal") or {}
    active=state.get("activity") or {}
    return dict(origin=p,originWasFloor=room_paths.floor_clear(state,p["x"],p["z"]),
                admittedAt=now,stage="dressing",
                interruptedActivity={k:active[k] for k in ("id","action","target") if k in active},
                priorPhysicalInstruction={k:g[k] for k in ("id","revision","state") if k in g})

def merge_objects(state, baseline, planned):
    """Only apply changes attributable to the planned phases, not external moves."""
    current=deepcopy(state.get("objects",{}));old=baseline.get("objects",{});new=planned.get("objects",old)
    for key in set(old)|set(new):
        if old.get(key)==new.get(key) or current.get(key)!=old.get(key):continue
        if key in new:current[key]=deepcopy(new[key])
        else:current.pop(key,None)
    return current

def current_fields(state, observed, baseline):
    values={k:deepcopy(observed[k]) for k in POSE if k in observed}
    if "objects" in state:values["objects"]=merge_objects(state,baseline,observed)
    if "ringLight" in state:
        v=observed.get("ringLight",state["ringLight"])
        values["ringLight"]=deepcopy(v if state["ringLight"]==baseline.get("ringLight") else state["ringLight"])
    for key in ("graspSkills","repertoire"):
        if key in observed:values[key]=deepcopy(observed[key])
    return values

def layout_signature(state):
    return [list(v) for v in sorted(room_paths.obstacles(state))]

def return_goal(state, record):
    old=record.get("origin") or {}
    wanted=(old["x"],old["z"],old["yaw"]) if all(k in old for k in ("x","z","yaw")) else room_paths.center_goal(state["yaw"])
    goal=room_paths.nearest_floor(state,wanted,reachable=True)
    return goal,("original location" if goal==wanted else "nearest reachable clear floor")

def report(state, action, error):
    record=action["ownerGarment"]
    return dict(origin=deepcopy(record["origin"]),admittedAt=record["admittedAt"],
                interruptedActivity=record["interruptedActivity"],
                priorPhysicalInstruction=record["priorPhysicalInstruction"],
                returnTarget=record.get("returnTarget"),returnStatus=record.get("returnStatus","interrupted"),
                actualPosition={k:state[k] for k in ("x","z","yaw","posture","phoneHeld","outfit")},
                garmentChanged=state["outfit"]==action["target"],error=error or "")
