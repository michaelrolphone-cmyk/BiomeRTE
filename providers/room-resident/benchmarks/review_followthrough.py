"""Rebuild an isolated second Quinn turn after a synthetic rest trial.

PYTHONPATH=.:tests:android python -B benchmarks/review_followthrough.py \
  --steps steps.json --goal goal.json | python -B benchmarks/run_cognition_probes.py

Steps is the JSON array of cognition_followthrough rows. Goal is the unchanged
synthetic Quinn delegation string. Only the original correspondence, native
receipts and motor selection enter the prompt. No evaluator labels or new
owner messages are supplied. This generator makes no model calls.
"""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import brain
from benchmarks import cognition_followthrough as trial
import resident_nova as nova
import resident_prompt


REQUEST = "Turn the vanity lamp off, then sit on the bed to rest."
_TERMINAL = {
    "none": ("no-action-selected", "No physical operation selected. Outcome unverified."),
    "done": ("goal-reported-complete", "SenseNova reports completion. Outcome unverified."),
    "unavailable": ("action-unavailable", "Selected action unavailable. Outcome unverified."),
}
_ACTIONS = {"walk", "switch_lamp", "sit", "stand", "lie", "open_closet", "close_closet"}


def yield_control(body):
    """Experimental emphasis only. Use on a text review with no new correspondence."""
    messages = list(body["messages"])
    facts = json.loads(messages[-1]["content"])
    if facts["novaGoal"]["state"] != "yielded" or facts.get("incomingMessages"):
        raise ValueError("Expected a yielded goal without new correspondence")
    for field in ("near", "posture", "lamp", "phoneHeld", "closetOpen", "observationSource"):
        if field in facts:
            facts[field] = facts.pop(field)
    facts["observationSource"] += (
        " SenseNova yielded. It will take no more steps on this goal by itself. A reply cannot restart it. "
        "Compare the present scene with the original request. You can revise the outcome or guidance and "
        "resume with state active, seek new evidence, or move on. Proximity does not identify a support.")
    messages[-1] = dict(messages[-1], content=json.dumps(facts, ensure_ascii=False, separators=(",", ":")))
    return dict(body, messages=messages)


def _check_state(w, row, field):
    if json.dumps(trial._body(w), sort_keys=True) != json.dumps(row.get(field), sort_keys=True):
        raise ValueError(f"Native {field} state mismatch at step {row['step']}")


def _replay(w, now, steps):
    g = w.s["residentMind"]["novaGoal"]
    origin = dict(goalId=g["id"], goalRevision=g["revision"], thoughtId=g["thoughtId"])
    for index, row in enumerate(steps, 1):
        if row.get("step") != index or g["state"] != "active":
            raise ValueError("Expected consecutive observations before a single yield")
        _check_state(w, row, "before")
        action, target = row["action"], row.get("target")
        if action in _TERMINAL:
            if row.get("executed") is not False or target is not None:
                raise ValueError("Invalid terminal selection")
            status, observation = _TERMINAL[action]
            g["state"] = "yielded"
            nova._notice(w, g, origin, observation, now, outcome=status,
                         reason_source="model selection report")
        else:
            offered = w.observe(now)["available"]
            if (action not in _ACTIONS or action not in offered or
                    (target not in offered[action] if offered[action] else target is not None)):
                raise ValueError("Unexpected native operation or target")
            op = dict(action=action)
            if target is not None:
                op["target"] = target
            now, ok = trial._advance(w, op, now, origin)
            if ok == "not-started":
                if row.get("executed") is not False or row.get("status") != "not-started":
                    raise ValueError("Native operation did not start")
            elif ok is None or row.get("executed") is not True or row.get("receiptOK") is not ok:
                raise ValueError("Native operation receipt mismatch")
        _check_state(w, row, "after")
    if g["state"] != "yielded":
        raise ValueError("No terminal selection to review")
    return now


def request(steps, goal, layout, depth="quick", seed=701):
    if not isinstance(goal, str) or not goal.strip() or layout not in (0, 1):
        raise ValueError("Expected a synthetic goal and a known fixture layout")
    with trial.physical_scene(layout, goal) as (w, now, _):
        # This is the already-perceived source of the first Quinn turn.
        w.inbox(REQUEST, "fixture-rest", 100.)
        w.acknowledge_room_observation(w.pending_room_messages(), thought="probe", now=now)
        now = _replay(w, now, steps)
        obs = w.observe(now)
        obs.update(thinkingDepth=depth, thoughtLane=1, availableInferenceSlots=4,
                   resourceBudget={"capacity":32768}, requestedReasoningTokens=0 if depth == "quick" else 256,
                   sensorimotorRouting={"mode":"sensenova","providerAvailable":True},
                   _novaStatus="yielded")
        brain.resident_learning_context(w, obs, "", depth)
        body, guide, ctx, content = brain.resident_payload(dict(vision=False, personality=""), obs,
            None, None, None, "huihui-qwen3.5-9b-abliterated", SimpleNamespace(data=w.media_data))
        body, _ = brain.resident_wire(body, guide, resident_prompt.project(ctx, 21504), content)
        return dict(body, seed=seed, temperature=0)


def reviews(rows, goal, *, layout=None, depth="quick", seed=701):
    if not isinstance(rows, list):
        raise ValueError("Expected a JSON array of synthetic observations")
    trials = {}
    for row in rows:
        if row.get("case") != "rest" or row.get("kind") != "step":
            continue
        if layout is None or layout == row.get("layout"):
            trials.setdefault(row["layout"], []).append(row)
    if not trials:
        raise ValueError("No rest trial observations selected")
    return {f"rest-review-{key}": request(steps, goal, key, depth, seed)
            for key, steps in trials.items()}


def resume(model, rows, goal, layout, proposal, decisions=7):
    """Measure a state-only second decision from the exact yielded pose."""
    steps = [r for r in rows if r.get("case") == "rest" and r.get("layout") == layout
             and r.get("kind") == "step"]
    if not proposal.get("decoded") or proposal.get("case") not in (
            f"rest-review-{layout}", f"rest-review-{layout}-emphasis"):
        raise ValueError("Expected the decoded review for this layout")
    edit = proposal.get("edit") or {}
    if edit.keys() - {"state", "reviewEvery", "reviewSeconds"}:
        raise ValueError("This control is limited to resuming unchanged work")
    with trial.physical_scene(layout, goal) as (w, now, eye):
        now = _replay(w, now, steps)
        mind = w.s["residentMind"]
        nova.apply(w, edit, dict(novaGoal=nova.view(mind, now)), "review", now)
        if mind["novaGoal"]["state"] != "active":
            yield dict(case="rest", layout=layout, kind="result", stop="not-resumed",
                       achieved=trial.endpoint("rest", trial._body(w)))
            return
        yield from trial.trial(model, "rest", goal, layout, decisions, resumed_scene=(w, now, eye))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps", type=Path, required=True)
    parser.add_argument("--goal", type=Path, required=True)
    parser.add_argument("--layout", type=int, choices=(0,1))
    parser.add_argument("--depth", choices=("quick", "reflect"), default="quick")
    parser.add_argument("--seed", type=int, default=701)
    parser.add_argument("--yield-control", action="store_true", help="Also emit the paired emphasis control")
    args = parser.parse_args()
    cases = reviews(json.loads(args.steps.read_text()), json.loads(args.goal.read_text()),
                    layout=args.layout, depth=args.depth, seed=args.seed)
    if args.yield_control:
        cases.update({key+"-emphasis":yield_control(body) for key, body in cases.items()})
    print(json.dumps(cases, ensure_ascii=False, separators=(",", ":")))
