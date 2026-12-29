"""Invoked by run.py --fields after the account-free disposable AVD checks.

This is device qualification of the insertion boundary. Inputs are controlled
Unicode fixtures. There is no network app, model call, submission or Room API.
"""
import hashlib
import json
import time
import uuid

import handset
import live_capture
import phone_control as pc
import play_avd


APP = "org.biomerte.probe"


def qualify_fields(args, phone):
    play_avd.selected(phone, args)
    jar = live_capture.build(args.sdk, args.root / "capture")
    phone.adb("shell", "am", "start", "-W", "-n", APP + "/.Probe", "--ez", "fields", "true", timeout=30)
    phone.capture_stream = live_capture.Capture(phone, jar)
    report = dict(writes=[], rejected=[], observedEdits=0)

    def observe(hint=None):
        deadline = time.monotonic() + 18
        previous = None
        while time.monotonic() < deadline:
            frame = phone.capture_stream.take()
            if not frame[4] or frame[0] != APP + "/.Probe":
                continue
            state = handset.observation(phone.adb, frame[0], None, capture=frame)
            state.update(device="play", physical=False, apps=[APP], internet=False, catalog=[])
            if state["sensitive"] or state.get("blocked"):
                continue
            if previous != state["view"]:
                previous = state["view"]
                continue
            ui = pc.observation(state)
            labels = [node["label"] for node in ui["nodes"]]
            if f'Edits {report["observedEdits"]}' not in labels:
                continue
            field = pc.observed_editor(ui)
            if not hint or field and field["requirements"]["hint"] == hint:
                return state, ui, field, frame[4]
        raise RuntimeError(f"No stable fixture observation for {hint} at edit {report['observedEdits']}")

    def focus(hint):
        play_avd.selected(phone, args)
        state, ui, _, _ = observe()
        (node,) = [n for n in ui["nodes"] if n["editable"] and n.get("hint") == hint]
        tap = dict(action="phone", target="tap", view=ui["view"], input=dict(x=node["x"], y=node["y"]))
        handset.verify_window(phone.adb, state, state["nativeComponent"], command=tap)
        handset.perform(phone.adb, tap, state)
        return observe(hint)

    def prepare(info, final):
        state, ui, field, _ = info
        operation = uuid.uuid4().hex
        choice = pc.bound_edit(field, final, operation)
        plan = pc.plan(ui, choice, resident=True)
        return dict(plan, id=operation, target=choice["target"], action="phone")

    def reject(label, command, original):
        try:
            handset.perform(phone.adb, command, original)
        except handset.Declined:
            report["rejected"].append(label)
        else:
            raise AssertionError("Stale or replayed request executed")

    def edit(info, final, command=None):
        state, _, field, _ = info
        hint = field["requirements"]["hint"]
        command = command or prepare(info, final)
        play_avd.selected(phone, args)
        start = time.monotonic()
        result = handset.perform(phone.adb, command, state)
        ms = round(1000 * (time.monotonic() - start), 2)
        if (not result or not result["editorVerified"] or result["editorId"] != field["id"]
                or result["editorOperationId"] != command["id"]
                or result["editorTextDigest"] != hashlib.sha256(final.encode()).hexdigest()):
            raise AssertionError("Missing native proof for the original value and field")
        report["observedEdits"] += 1
        fresh = observe(hint)
        if fresh[2]["existingText"] != final or fresh[2]["id"] != field["id"]:
            raise AssertionError("Wrong editor or text in independent observation")
        report["writes"].append(dict(field=hint, target=command["target"], ms=ms, **result))
        reject("duplicate-" + hint, command, state)
        return result, fresh

    try:
        search = focus("Search")
        stale = prepare(search, "Cancelled")
        comment = focus("Comment")
        reject("focus-changed", stale, search[0])
        edit(comment, "Très beau 🌤️\n東京 — café!")
        edit(focus("Search"), "été 100%s")
        edit(focus("Reply"), "Thanks 👋🏽")
        note = focus("Note")
        existing = note[2]["existingText"]
        if existing != "Draft":
            raise AssertionError("Original draft unavailable")
        _, note = edit(note, existing + "\n新しい行")
        edit(note, "Résumé 🪶")
        initials = focus("Initials")
        if initials[2]["requirements"].get("maxTextLength") != 3:
            raise AssertionError("Native length constraint missing")
        for text in ("🪶🪶", "a\nb"):
            try:
                prepare(initials, text)
            except ValueError:
                report["rejected"].append("constraint")
            else:
                raise AssertionError("Incompatible value accepted")
        edit(initials, "Å🙂")
        observe("Initials")  # TextWatcher must still report exactly six changes.
        from field_cycle import cycle
        reply = focus("Reply")
        def dispatch(command):
            return edit(reply, command["input"]["text"], command)
        report["cycle"] = cycle(args.field_model_data, reply, dispatch)
        observe("Reply")
    finally:
        phone.capture_stream.close()
        print("ROOM_FIELDS_JSON " + json.dumps(report, separators=(",", ":")), flush=True)
