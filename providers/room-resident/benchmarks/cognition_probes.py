"""Generate isolated Quinn requests. No resident paths, tools, messages or device inputs.

Run from the resident source root: PYTHONPATH=. python benchmarks/cognition_probes.py > probes.json
Feed that JSON to benchmarks/run_cognition_probes.py on a host with the already loaded model.
Probes measure independent decisions on supplied evidence, not end-to-end action success.
"""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import brain
import resident_nova as nova
import resident_prompt
from world import World


def cases():
    yield "new", "Find a short collection of nature essays in my offline reader and read the opening paragraph.", None
    yield "busy", "Set up a comfortable place to read. What colors do you enjoy?", "Arrange the reading area so it is comfortable."
    yield "obstacle", "Put the brush away on an uncluttered surface.", "Store the brush on a clear surface."
    yield "uncertain", "Did my earlier note get delivered?", "Send the previously prepared note once."


def probe(key, message, objective, *, connected=False, depth="reflect"):
    with tempfile.TemporaryDirectory() as tmp:
        data = Path(tmp)
        w = World(data / "room.sqlite", 100., portrait=True, silk=True)
        try:
            w.autonomous_resident = True
            mind = w.s.setdefault("residentMind", {})
            w.inbox(message, "fixture-"+key, 100.)
            if objective:
                nova.apply(w, dict(goal=objective), {}, "initial", 101.)
                g = mind["novaGoal"]
                if key == "busy":
                    g.update(inFlight="carrying", pendingOperation=dict(operation="carrying",
                             action="move_object", target="pillow", status="started, awaiting receipt"))
                elif key == "obstacle":
                    nova._record(g, dict(action="move_object", target="brush", status="not-started",
                        executed=False, observation="Destination occupied. Placement rejected.",
                        placementFeedback=dict(reason="collision", support="vanity")))
                    g["state"] = "yielded"
                else:
                    nova._record(g, dict(action="phone", target="submit", operation="prior",
                        confidence="unknown", status="outcome-unknown", executed=None,
                        observation="Connection lost after dispatch. No receipt.", goalOutcome="unverified"))
                    g["state"] = "yielded"
            if connected:
                w.s["phoneHeld"] = True
            obs = w.observe(102.)
            if connected:
                obs.update(online=True, phoneService="available", android=dict(
                    package="org.example.reader", internet=False, sensitive=False,
                    nodes=[dict(label="Reading room", clickable=False)],
                    apps=["org.example.reader"]))

            obs.update(thinkingDepth=depth, thoughtLane=1, availableInferenceSlots=4,
                       resourceBudget={"capacity":32768}, requestedReasoningTokens=0 if depth == "quick" else 256,
                       sensorimotorRouting={"mode":"sensenova","providerAvailable":True},
                       _novaStatus="body busy" if key=="busy" else "idle")
            brain.resident_learning_context(w, obs, "", depth)
            body, guide, ctx, content = brain.resident_payload(dict(vision=False, personality=""), obs,
                None, None, None, "huihui-qwen3.5-9b-abliterated", SimpleNamespace(data=data))
            body, _ = brain.resident_wire(body, guide, resident_prompt.project(ctx, 21504), content)
            return body
        finally:
            w.db.close()


if __name__ == "__main__":
    print(json.dumps({k:probe(k,m,o) for k,m,o in cases()}, ensure_ascii=False, separators=(',',':')))
