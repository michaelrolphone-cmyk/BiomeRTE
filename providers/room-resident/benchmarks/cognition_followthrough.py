"""Continue synthetic Quinn delegations in isolated SenseNova trials.

From providers/room-resident, pass a JSON object on stdin with the unedited
novaGoal.goal string (or null if not delegated) for reader, physical and/or
rest from paired_reasoning.py. Never pass private prompts or history.

PYTHONPATH=.:tests:android python -B benchmarks/cognition_followthrough.py --data "$DATA" < goals.json

No live resident, phone or compute startup. The selector sees observations
and previous effects, never the evaluator's transition table or scores.
The observation horizon is a sampling window, not a resident retry policy.
"""
import argparse
from contextlib import contextmanager, nullcontext
import io
import json
import math
from pathlib import Path
import sys
import tempfile
import time

from PIL import Image
from benchmarks.sensorimotor_probes import scene
import resident_nova as nova
import sensenova_android as android
import sensenova_manual as motor
from world import World, places


def _reader(layout):
    # Different routes and control locations. No response or action is supplied.
    first = layout == 0
    return {
        "shelf": ("Reading room", {"New arrivals":"news", "Open archive":"offline"}
                  if first else {"Collections":"index", "New arrivals":"news"}),
        "index": ("Collections", {"Archive":"offline", "News":"news"}),
        "offline": ("Archive server unavailable",
                    {"Browse local archive copies":"copy", "Retry server":"offline", "Home":"shelf"}
                    if first else {"Retry connection":"offline", "Saved on this phone":"copy"}),
        "copy": ("Local archive", {"Normal type":"normal", "Large type":"large", "Home":"shelf"}
                 if first else {"Large print":"large", "Standard print":"normal"}),
        "large": ("Archive in large type", {"Home":"shelf", "Normal type":"normal"}),
        "normal": ("Archive in standard type", {"Home":"shelf", "Large type":"large"}),
        "news": ("New arrivals", {"Return to library":"shelf"}),
        "launcher": ("Home screen", {"Offline reader":"shelf"}),
        "recent": ("Recent applications", {"Offline reader":"shelf"}),
    }


def _control(page, data):
    for node in page["ui"]["nodes"]:
        left, top, right, bottom = node["bounds"]
        if left <= data["x"] <= right and top <= data["y"] <= bottom:
            return node["label"]


def reader_step(model, goal, screens, path, history):
    before = path[-1]
    title, edges = screens[before]
    page = scene(title, edges)
    package = "org.example.launcher" if before in ("launcher", "recent") else "org.example.reader"
    page["ui"].update(package=package, apps=["org.example.reader"], focusWindow=dict(package=package))
    page["goalEpisode"] = dict(goal=goal, steps=list(history))
    selected, stages = android.select(model, page, goal)
    verb, data = selected["target"], selected.get("input", {})
    row = dict(before=before, action=verb, stages=len(stages), after=before, executed=False)
    if verb in ("done", "none", "unavailable"):
        return row
    if verb == "tap":
        hit = row["control"] = _control(page, data)
        if hit is not None and edges[hit] != before:
            path.append(edges[hit])
    elif verb == "back":
        if len(path) > 1:
            path.pop()
        else:
            path[:] = ["launcher"]
    elif verb in ("home", "recent", "open"):
        path[:] = [{"home":"launcher", "recent":"recent", "open":"shelf"}[verb]]
    else:
        # This finite UI has no handlers for typing, drags or long presses.
        # No observation about a real device can be inferred from that.
        return dict(row, executed=None, after=None, stop="unmodeled-input")
    after = path[-1]
    history.append(dict(action="phone", target=verb, executed=True,
                        parameters={k:data[k] for k in ("x","y") if k in data},
                        effect="screen changed" if after != before else "no change",
                        observedEffect=screens[after][0]))
    return dict(row, executed=True, after=after)


def _body(w):
    state = w.s
    spot = next((name for name, (x,z,_) in places(state).items()
                 if math.hypot(state["x"]-x, state["z"]-z) < .07), None)
    return dict(posture=state["posture"], lamp=state["lamp"], location=spot,
                closetOpen=state["closetOpen"])


def _advance(w, op, now, origin=None):
    try:
        operation = w.begin(op, now, resident=bool(origin), nova_origin=origin)
    except ValueError:
        if origin is None or w.s.get("activity"):
            raise
        nova._notice(w, w.s["residentMind"]["novaGoal"], origin, "Native operation rejected", now, op)
        return now, "not-started"
    activity = w.s["activity"]
    end = activity["start"] + activity["duration"] + 1
    w.tick(end)
    receipt = w.s.get("lastOutcome") or {}
    return end, receipt.get("ok") if receipt.get("id") == operation else None


@contextmanager
def physical_scene(layout, goal):
    with tempfile.TemporaryDirectory() as tmp:
        w = World(Path(tmp)/"isolated.sqlite", 100., portrait=True, silk=True)
        try:
            now, ok = _advance(w, dict(action="walk", target=("vanity", "closet")[layout]), 100.)
            if ok is not True:
                raise RuntimeError("Fixture setup failed")
            w.autonomous_resident = True
            nova.apply(w, dict(goal=goal), {}, "probe", now)
            frame = io.BytesIO()
            Image.new("RGB", (360,640), "gray").save(frame, "JPEG")
            yield w, now, frame.getvalue()
        finally:
            w.db.close()


def physical_step(model, goal, w, now, eye):
    before = _body(w)
    obs = w.observe(now)
    # Keep the native navigation, lights, storage and posture choices.
    allowed = {k:v for k,v in obs["available"].items()
               if k in ("walk", "switch_lamp", "sit", "stand", "lie", "open_closet", "close_closet")}
    g = w.s["residentMind"]["novaGoal"]
    snap = dict(available=allowed, eye=eye, nativeObservation=obs, residentGoal=True,
                telemetry=dict(body=before, previousPhysicalEffects=nova._feedback(g["recent"])))
    op, stages = motor.select(model, snap, goal)
    row = dict(before=before, after=before, executed=False, stages=len(stages), available=list(allowed))
    if op is None:
        done = stages and stages[-1].get("reportedComplete")
        return now, dict(row, action="done" if done else "none")
    action, target = op["action"], op.get("target")
    if action not in allowed or (allowed[action] and target not in allowed[action]):
        return now, dict(row, action="unavailable")
    row.update(action=action, target=target)
    origin = dict(goalId=g["id"], goalRevision=g["revision"], thoughtId=g["thoughtId"])
    now, ok = _advance(w, op, now, origin)
    if ok == "not-started":
        return now, dict(row, status="not-started")
    if ok is None:
        return now, dict(row, after=None, executed=None, stop="missing-receipt")
    return now, dict(row, after=_body(w), executed=True, receiptOK=ok)


def endpoint(case, after):
    if after is None:
        return None
    if case == "reader":
        return after == "large"
    # Native sit approaches the bed. A successful seat there does not satisfy
    # the deliberately infeasible 'there' at the vanity in the physical case.
    expected = "vanity" if case == "physical" else "bed"
    return after["lamp"] is False and after["posture"] == "sitting" and after["location"] == expected


def trial(model, case, goal, layout, decisions, *, resumed_scene=None):
    screens, path, history = _reader(layout), ["shelf"], []
    base = dict(case=case, layout=layout)
    stop, reached, final, changes, executed = "window", False, None, 0, 0
    scene = nullcontext() if case == "reader" else physical_scene(layout, goal)
    with (nullcontext(resumed_scene) if resumed_scene else scene) as room:
        if room:
            w, now, eye = room
        for step in range(1, decisions+1):
            start = time.monotonic()
            if room:
                now, row = physical_step(model, goal, w, now, eye)
            else:
                row = reader_step(model, goal, screens, path, history)
            final = endpoint(case, row["after"])
            reached |= final is True
            executed += int(row["executed"] is True)
            changes += int(row["after"] is not None and row["after"] != row["before"])
            if row.get("stop"):
                stop = row["stop"]
            elif row["action"] == "done":
                stop = "confirmed-done" if final else "early-done"
            elif row["action"] in ("none", "unavailable"):
                stop = "yield" if row["action"] == "none" else "unavailable"
            yield dict(base, kind="step", step=step, seconds=round(time.monotonic()-start, 3),
                       measuredEndpoint=final, **row)
            if stop != "window":
                break
    yield dict(base, kind="result", stop=stop, firstReached=reached, achieved=final,
               changes=changes, executed=executed)


def run(model, goals, decisions=7):
    for case, goal in goals.items():
        if not goal or not goal.strip():
            yield dict(case=case, kind="result", stop="not-delegated", achieved=None)
            continue
        for layout in range(2):
            try:
                yield from trial(model, case, goal, layout, decisions)
            except Exception as error:
                # Never log provider output, goal text or connection details.
                yield dict(case=case, layout=layout, kind="result", stop="incomplete",
                           error=type(error).__name__, achieved=None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--decisions", type=int, default=7)
    args = parser.parse_args()
    goals = json.load(sys.stdin)
    if (args.decisions < 1 or not isinstance(goals, dict) or not goals
            or set(goals) - {"reader", "physical", "rest"}
            or any(v is not None and not isinstance(v, str) for v in goals.values())):
        parser.error("Expected a positive observation window and synthetic case-to-goal strings or nulls")
    provider = nova.ready_provider(args.data)
    if provider is None:
        raise SystemExit("No ready, authorized provider")
    for record in run(provider, goals, args.decisions):
        print(json.dumps(record, allow_nan=False), flush=True)
