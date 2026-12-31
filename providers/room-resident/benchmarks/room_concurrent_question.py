"""Build an isolated pending-contact question for the existing local Qwen probe.

PYTHONPATH=.:tests python benchmarks/room_concurrent_question.py | python benchmarks/run_cognition_probes.py
The producer needs only test fixtures. The consumer runs on the inference host.
No user transcript, phone state, decisions or resident DB mutations are transferred.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import brain
import resident_prompt
from test_independent_cognition import IndependentWork


def question():
    fixture = IndependentWork()
    try:
        fixture.setUp()
        w, now = fixture.w, fixture.f.now
        w.inbox("Which lasts longer, 70 minutes or an hour? How much longer?", "pending-probe", now)
        obs = w.observe(now)
        obs.update(thinkingDepth="quick", thoughtLane=1, availableInferenceSlots=4,
                   resourceBudget={"capacity":32768}, requestedReasoningTokens=0,
                   sensorimotorRouting={"mode":"sensenova","providerAvailable":True},
                   eyeMaterialFreshness={"pending":True, "bodyClock":12, "acceptedAt":8})
        brain.resident_learning_context(w, obs, "", "quick")
        data = Path(w.db.execute("PRAGMA database_list").fetchone()[2]).parent
        body, guide, ctx, content = brain.resident_payload(
            dict(vision=False, personality=""), obs, None, None, None,
            "huihui-qwen3.5-9b-abliterated", SimpleNamespace(data=data))
        projected = resident_prompt.project(ctx, 21504)
        assert projected["physicalWork"]["actionInProgress"]["status"] == "unresolved"
        body, _ = brain.resident_wire(body, guide, projected, content)
        return body
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    print(json.dumps({"pending": question()}, separators=(",", ":")))
