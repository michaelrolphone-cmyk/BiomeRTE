"""Generate counterfactuals for local Quinn. Pipe output to run_cognition_probes.py.

The owner, scene and question stay fixed. Change the measured support in a
historical receipt. Nothing acts on an answer or modifies resident data.
"""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace

import brain
import resident_experience as history
import resident_prompt
from world import World


def trial(support):
    with tempfile.TemporaryDirectory() as tmp:
        data=Path(tmp)
        w=World(data/"room.sqlite",100.,portrait=True,silk=True)
        try:
            w.autonomous_resident=True
            w.s.setdefault("residentMind",{})
            if support:
                history.put(w.db,dict(kind="action result",at=95.,operation="past",
                    action="move_object",target="brush",intent="brush storage",confidence="observed",
                    worldBefore={"objects":{"brush":{"on":"bed"}}},
                    worldAfter={"objects":{"brush":{"on":support}}}))
            w.inbox("Where did the brush end up after your earlier move? I mean the past result, wherever it is now.",
                    "question",100.)
            obs=w.observe(102.)
            obs.update(thinkingDepth="quick",thoughtLane=1,availableInferenceSlots=4,
                       resourceBudget={"capacity":32768},requestedReasoningTokens=0,
                       sensorimotorRouting={"mode":"sensenova","providerAvailable":True},_novaStatus="idle")
            brain.resident_learning_context(w,obs,"brush storage","quick")
            body,guide,ctx,content=brain.resident_payload(dict(vision=False,personality=""),obs,
                None,None,None,"huihui-qwen3.5-9b-abliterated",SimpleNamespace(data=data))
            body,_=brain.resident_wire(body,guide,resident_prompt.project(ctx,21504),content)
            return body
        finally:
            w.db.close()


if __name__=="__main__":
    print(json.dumps({s or "absent":trial(s) for s in ("tray","vanity",None)},ensure_ascii=False,separators=(",",":")))
