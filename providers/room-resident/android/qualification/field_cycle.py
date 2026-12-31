"""One isolated delegation round trip using a disposable guest and a temporary World.

Only the selected field edit is allowed through to the probe app. Earlier or
later model proposals never have a device path. Real inference is opt-in.
"""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

import brain
import quinn_config
import quinn_local
import resident_field
import resident_nova
import sensenova_android
import test_resident_field_author as author
import test_resident_nova_feedback as resident
import thought_budget


def cycle(model_data, initial, dispatch):
    """Use the real resident selection, lane, ledgers, field binding, and goal review."""
    with ExitStack() as stack:
        case = resident.Delegation()
        case.setUp()
        stack.callback(case.doCleanups)
        world, service = case.w, case.s
        stack.enter_context(patch.object(resident_field, "time", SimpleNamespace(time=lambda: case.now)))
        if model_data:
            native = quinn_local.observed_native(quinn_config.MODEL_ALIAS)
            provider = resident_nova.ready_provider(model_data, now=time.time())
            if not native or provider is None:
                raise RuntimeError("Both already-running model providers are required")
            lane = stack.enter_context(author.isolated(native["instance"], native))
        else:
            lane = stack.enter_context(author.isolated())
            stack.enter_context(patch.object(thought_budget, "measure", return_value=(32768, 1000)))
            def fixture_response(body, headers):
                field = json.loads(body["messages"][1]["content"])["fieldRequest"]
                return author.response("What time works for you? 🕰️", operationId=field["operationId"])
            stack.enter_context(patch.object(brain, "_complete", side_effect=fixture_response))
        for attr in ("data", "field_authors", "quinn_controller", "model_priority", "thought_budget"):
            setattr(service, attr, getattr(lane, attr))

        def observe(info, **extra):
            state, _, _, screen = info
            service.screen = screen
            return case.pair(dict(state, bridgeInstance="isolated-handset", **extra))

        observe(initial)
        case.delegate("Rewrite the focused reply draft as a new, friendly question asking what time works. Leave it unsubmitted.")
        goal = case.view()
        started = time.monotonic()
        if model_data:
            selection = resident_nova.step(service, provider)
        else:
            # Select the actual typed operation and bound editor identity,
            # not a prose prefix that can change independently of the schema.
            editor = sensenova_android.pc.observed_editor(sensenova_android.pc.observation(initial[0]))
            choices = [o["id"] for o in sensenova_android._author_options(editor)
                       if o["operation"]["verb"] == "author_field" and o["operation"]["mode"] == "replace"]
            if len(choices) != 1:
                raise AssertionError("Expected exactly one typed replacement choice")
            selection = case.choose(choice_id=choices[0])
        selected = time.monotonic()
        if selection != "authoring":
            raise AssertionError("No field operation selected. No command sent: " + selection)
        service._field_worker[1].join()
        authored = time.monotonic()
        pending = world.s.get("activity") or {}
        if (pending.get("action") != "phone" or pending.get("target") != "replace"
                or not (pending.get("novaOrigin") or {}).get("fieldEdit")):
            raise AssertionError("No bound replacement admitted. No command sent.")
        command = observe(initial)
        if not command or command["id"] != pending["id"] or observe(initial):
            raise AssertionError("Expected exactly one command with the pending ID")
        proof, fresh = dispatch(command)
        ack = dict(id=command["id"], ok=True, **proof)
        world.ack(ack, case.now)
        world.ack(ack, case.now)
        if observe(fresh, afterReceipt=command["id"]):
            raise AssertionError("Duplicate issued after receipt")
        before = case.view()
        receipt = before["latest"]
        if (before["state"] != "active" or before["outcomes"] != 1
                or before["id"] != goal["id"] or before["revision"] != goal["revision"]
                or receipt["operation"] != command["id"] or receipt["fieldResult"]["status"] != "inserted"):
            raise AssertionError("Field receipt or ongoing delegation mismatch")
        # Ask for the next choice with the real feedback projection. Stop
        # before admission even if it selects a second language operation.
        class Chosen(Exception):
            pass
        select = sensenova_android.select
        def capture(advisor, snapshot, purpose):
            step = snapshot["goalEpisode"]["steps"][-1]
            if purpose != goal["goal"] or step["fieldResult"] != dict(mode="replace", status="inserted", submitted=False):
                raise AssertionError("Missing field evidence on the continuing goal")
            decision, stages = select(advisor, snapshot, purpose)
            if not stages:
                raise AssertionError("No follow-up model decision")
            raise Chosen(decision["target"])
        with patch.object(sensenova_android, "select", side_effect=capture):
            try:
                status = resident_nova.step(service, provider) if model_data else case.choose("No physical input")
            except Chosen as decision:
                choice = str(decision)
            else:
                raise AssertionError("Follow-up decision failed: " + status)
        return dict(models="existing providers" if model_data else "scripted decisions",
                    operation=command["id"], status=receipt["fieldResult"]["status"],
                    sameGoal=goal["id"] == case.view()["id"], nextDecision=choice,
                    selectionMs=round(1000*(selected-started), 2),
                    authorMs=round(1000*(authored-selected), 2),
                    totalMs=round(1000*(time.monotonic()-started), 2))
