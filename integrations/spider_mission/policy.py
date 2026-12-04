"""Pure data bindings used by the spider BPMN activities. No I/O or motor entry point."""
import json
import math

DIRECTIONS = {"forward", "backward", "shift_left", "shift_right"}
MODEL = "qwen3.5-9b"
PROJECT = "Spider missions"
PRIORITIES = {"critical": 0, "high": 1, "normal": 2, "low": 3}


def select_mission(rows, completed_dependencies):
    """The queue binding supplies all pages and resolved dependencies at one read."""
    eligible = [row for row in rows if row["project"] == PROJECT and row["status"] == "queue"
                and row.get("kind", "work") == "work" and row.get("estimateRole") != "reference"
                and row.get("startCondition", "ready") == "ready"
                and not set(row.get("dependencies", ())) - completed_dependencies]
    if not eligible:
        return None
    row = min(eligible, key=lambda item: (PRIORITIES[item["priority"]], item["position"], item["id"]))
    criteria = row.get("completionCriteria", "").splitlines()
    return {"mode": "mission", "id": row["id"], "revision": row["revision"], "goal": row["title"],
            "instructions": row.get("notes", ""), "criteria": [s.strip() for s in criteria if s.strip()]}


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def fresh(observation, now):
    sampled = observation.get("observed_at")
    return finite(sampled) and 0 <= now - sampled <= 1.0


def map_identity(frame):
    return tuple(frame[key] for key in ("robot_id", "world_id", "local_map_id", "pose_epoch"))


def valid_frame(frame, world, now):
    return (frame.get("robot_id") == "spider" and frame.get("world_id") == world
            and all(isinstance(frame.get(k), str) and frame[k] for k in
                    ("local_map_id", "pose_epoch", "stream_epoch", "frame_id"))
            and type(frame.get("range_revision")) is int and frame["range_revision"] >= 0
            and fresh(frame, now))


def prepare(frame, world, now):
    """The stream adapter supplies certified local paths, coverage and sensor identities."""
    usable = valid_frame(frame, world, now)
    routes = {}
    if usable and frame.get("localized") is True and frame.get("lidar_ready") is True:
        for route in frame.get("routes", ()):
            key = route.get("id")
            if not isinstance(key, str) or not key or len(key) > 120:
                continue
            if key in routes:
                raise ValueError("ambiguous candidate identity")
            if route.get("clear") is True and route.get("direction") in DIRECTIONS:
                routes[key] = {k: route[k] for k in
                               ("id", "direction", "target", "new_cells", "uncertain_cells", "loop_closure", "places", "path_length_cells")}
    # Keep each kind of goal represented even when many nearby frontiers are visible.
    # The final choice belongs to the model and can include a named mission destination.
    ordered = sorted(routes.values(), key=lambda r: (r["path_length_cells"], r["id"]))
    chosen = {}
    for key in ("places", "loop_closure", "uncertain_cells", "new_cells"):
        for route in [r for r in ordered if r[key]][:3]:
            chosen[route["id"]] = route
    for route in ordered:
        if len(chosen) >= 12:
            break
        chosen[route["id"]] = route
    ranked = list(chosen.values())
    context = {k: frame.get(k) for k in ("robot_id", "world_id", "local_map_id", "range_revision",
                                         "frame_id", "pose", "sensors", "map_quality", "places")}
    context["candidates"] = ranked
    return {"plan_ready": bool(usable and frame.get("localized") is True and frame.get("lidar_ready") is True),
            "planner_context": context, "frame": {k: frame.get(k) for k in
            ("robot_id", "world_id", "local_map_id", "pose_epoch", "stream_epoch", "frame_id",
             "range_revision", "observed_at", "map_quality", "localized", "lidar_ready")}}


def review(before, reply):
    hold = {"disposition": "hold"}
    if reply.get("model") != MODEL or not isinstance(reply.get("text"), str) or len(reply["text"]) > 4096:
        return hold
    try:
        choice = json.loads(reply["text"])
    except ValueError:
        return hold
    if not isinstance(choice, dict) or set(choice) != {"intent", "candidate_ids", "reason"}:
        return hold
    ids = choice["candidate_ids"]
    if not isinstance(ids, list) or len(ids) > 3 or not isinstance(choice["reason"], str):
        return hold
    if choice["intent"] == "observe" and not ids:
        return {"disposition": "observe"}
    if not before["plan_ready"] or choice["intent"] != "walk" or not ids:
        return hold
    routes = {r["id"]: r for r in before["planner_context"]["candidates"]}
    if any(not isinstance(key, str) or key not in routes for key in ids):
        return hold
    route = routes[ids[0]]
    return {"disposition": "walk", "proposal": {"candidate": route, "baseline": before["frame"]}}


def guard(proposal, latest, world, now):
    """Called inside the admitted turn. Return one direction from current trusted geometry."""
    before = proposal["baseline"]
    if not valid_frame(latest, world, now) or map_identity(before) != map_identity(latest):
        return {"allowed": False}
    if (latest["stream_epoch"] != before["stream_epoch"] or latest["frame_id"] == before["frame_id"]
            or latest["observed_at"] <= before["observed_at"]
            or latest["range_revision"] < before["range_revision"]
            or not all(latest.get(k) is True for k in
                       ("localized", "lidar_ready", "actuator_ready", "counted_gait_ready", "stopped"))):
        return {"allowed": False}
    candidate = proposal["candidate"]
    for route in prepare(latest, world, now)["planner_context"]["candidates"]:
        if all(route[k] == candidate[k] for k in ("id", "direction", "target")):
            return {"allowed": True, "action": route["direction"]}
    return {"allowed": False}


def measure(before, after, world, now):
    """A newer sequence or database revision alone says nothing about map quality."""
    old = before["frame"]
    if (not valid_frame(after, world, now) or map_identity(old) != map_identity(after)
            or after["stream_epoch"] != old["stream_epoch"] or after["frame_id"] == old["frame_id"]
            or after["observed_at"] <= old["observed_at"] or after["range_revision"] < old["range_revision"]
            or after.get("localized") is not True or after.get("lidar_ready") is not True):
        return {"state": "hold", "checkpoint_due": False}
    previous, current = old.get("map_quality") or {}, after.get("map_quality") or {}
    keys = ("observed_cells", "uncertain_cells", "confirmed_loop_closures")
    comparable = (previous.get("region_id") and previous.get("region_id") == current.get("region_id")
                  and all(type(values.get(k)) is int and values[k] >= 0
                          for values in (previous, current) for k in keys))
    gains = {}
    if comparable and after["range_revision"] > old["range_revision"]:
        gains = {"new_cells": current["observed_cells"] - previous["observed_cells"],
                 "fewer_uncertain_cells": previous["uncertain_cells"] - current["uncertain_cells"],
                 "new_loop_closures": current["confirmed_loop_closures"] - previous["confirmed_loop_closures"]}
    # Losing coverage must not look like reduced uncertainty. Keep the signed deltas in evidence.
    improved = bool(gains and gains["new_cells"] >= 0 and any(v > 0 for v in gains.values()))
    return {"state": "observed", "checkpoint_due": improved, "local_map_id": after["local_map_id"],
            "world_id": world, "range_revision": after["range_revision"], "baseline_revision": old["range_revision"],
            "frame_id": after["frame_id"], "region_id": current.get("region_id"), "gains": gains}


def criteria_met(mission, witnessed):
    """Evidence references are resolved by the observation adapter, never supplied by Qwen."""
    criteria = mission.get("criteria", ())
    return bool(criteria) and all(isinstance(witnessed.get(c), str) and witnessed[c].strip() for c in criteria)
