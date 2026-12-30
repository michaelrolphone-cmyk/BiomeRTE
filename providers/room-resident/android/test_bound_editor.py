"""Offline Play editor qualification. Never connects to adb or an Android service."""
from concurrent.futures import Future
from copy import deepcopy
import base64
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock
from xml.sax.saxutils import quoteattr

import bridge
import handset
import live_capture

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
try:
    import phone_control as pc
finally:
    sys.path.pop(0)

COMPONENT = "lab.form/.Main"
TOKEN = "c"*32


def capture(value="", *, token=TOKEN, window=42, multiline=True, limit=120, hint="Your note"):
    xml = (f'<hierarchy resumed-component="{COMPONENT}" focused-package="lab.form" '
           f'focused-window="{window}" focus-kind="resumed-activity" window-type="1" rotation="0">'
           f'<node package="lab.form" class="android.widget.EditText" resource-id="lab.form:id/body" '
           f'editable="true" focused="true" showing-hint="{str(not value).lower()}" '
           f'text={quoteattr(value or hint)} hint={quoteattr(hint)} bounds="[0,30][720,180]" '
           f'editor-id="{token}" input-type="1" multiline="{str(multiline).lower()}" '
           f'max-text-length="{limit}"/></hierarchy>')
    return live_capture.Frame((COMPONENT, 720, 1280, xml.encode(), b"fresh JPEG"))


class Phone:
    mode = "play"
    physical = False
    capture_stream = Mock()

    def adb(self, *args, **kwargs):
        raise AssertionError("Bound text must never reach the shell")


def state(frame, mode="play"):
    phone=Phone()
    phone.mode,phone.physical=mode,mode=="physical"
    return dict(handset.observation(phone.adb, COMPONENT, None, capture=frame),
                apps=[], device=mode, physical=phone.physical, internet=False, catalog=[])


def command(frame, final, mode="play"):
    ui = pc.observation(state(frame,mode))
    field = pc.observed_editor(ui)
    decision = pc.bound_edit(field, final, "language-7")
    return dict(pc.plan(ui, decision, resident=True), action="phone",
                target=decision["target"], id="android-13")


def stream(original, after, status="ok"):
    instance = live_capture.Capture.__new__(live_capture.Capture)
    instance.lock = threading.Condition()
    instance.proc = Mock()
    instance.receipts = {}
    instance.verify_frame = Mock(return_value=original)
    instance.editor_frame = Mock(side_effect=[(1, original), (3, after)])

    def write(data):
        parts = data.decode().rstrip("\n").split(" ")
        if status:
            instance.receipts[parts[1]] = (status, 2)
    instance.proc.stdin.write.side_effect = write
    return instance


class BoundEditor(unittest.TestCase):
    def test_native_metadata_and_limits(self):
        ui = pc.observation(state(capture("🪶", multiline=False, limit=3)))
        field = pc.observed_editor(ui)
        self.assertEqual(field["window"]["windowId"], 42)
        self.assertEqual(field["existingText"], "🪶")
        self.assertEqual(field["requirements"], dict(multiline=False, maxTextLength=3, hint="Your note"))
        self.assertEqual(pc.bound_edit(field, "x🪶", "a")["target"], "replace")
        for value in ("🪶🪶", "a\nb", "a\rb", "x\0", "🪶"):
            with self.assertRaises(ValueError):
                pc.bound_edit(field, value, "a")
        unlimited = pc.observed_editor(pc.observation(state(capture(limit=-1))))
        self.assertNotIn("maxTextLength", unlimited["requirements"])
        self.assertEqual(pc.bound_edit(unlimited, "á"*5000, "b")["target"], "type")

    def test_requires_a_single_verified_public_focus(self):
        ui = pc.observation(state(capture()))
        for override in (dict(stale=True), dict(sensitive=True), dict(blocked="unavailable"),
                         dict(physical=True), dict(focusWindow=None), dict(nodes=ui["nodes"]*2),
                         dict(captureState="transition"), dict(device="redroid")):
            self.assertIsNone(pc.observed_editor(dict(ui, **override)))
        for key in ("editorId", "showingHint", "inputType", "multiline"):
            bad = deepcopy(ui)
            bad["nodes"][0].pop(key)
            self.assertIsNone(pc.observed_editor(bad))

    def test_recovery_never_rebinds_to_another_field_or_draft(self):
        original = capture("draft")
        action = command(original, "revised")
        swapped = deepcopy(action)
        swapped["input"]["editorBinding"]["operationId"] = "different-request"
        self.assertFalse(pc.rebind(swapped, pc.observation(state(original))))
        for other in (capture("draft", token="d"*32), capture("draft", window=43),
                      capture("draft!"), capture("draft", multiline=False)):
            ui = pc.observation(state(other))
            # Even an accidentally reused view reference cannot disarm the binding.
            ui["view"] = action["view"]
            self.assertFalse(pc.rebind(action, ui))
            self.assertFalse(pc.recovery_rebind(action, ui))
            with self.assertRaises(ValueError):
                pc.plan(ui, action, resident=True)
            with self.assertRaises(handset.Declined):
                handset.perform(Phone().adb, action, dict(state(other), view=action["view"]))

    def test_same_native_editor_survives_unrelated_notification(self):
        original=capture("I put a pin in my hair.")
        old=pc.observation(state(original))
        self.assertFalse(old["sensitive"])
        field=pc.observed_editor(old)
        self.assertEqual(field["existingText"],"I put a pin in my hair.")
        unusual=capture("pin",hint="Search for a pin")
        self.assertFalse(state(unusual)["sensitive"])
        duplicated=live_capture.Frame((unusual[0],unusual[1],unusual[2],
            unusual[3].replace(b'editable="true"',b'content-desc="pin" editable="true"'),unusual[4]))
        self.assertFalse(state(duplicated)["sensitive"])

        action=command(original,"A different ordinary draft.")
        frame=live_capture.Frame((original[0],original[1],original[2],
            original[3].replace(b"</hierarchy>",b'<node package="com.android.systemui" text="New notification" bounds="[0,0][100,20]"/></hierarchy>'),original[4]))
        new=pc.observation(state(frame))
        self.assertNotEqual(action["view"],new["view"])
        self.assertTrue(pc.rebind(action,new))
        self.assertEqual(action["view"],new["view"])
        self.assertTrue(pc.recovery_rebind(action,new))
        handset.validate(action,state(frame))
        pc.plan(new,action,resident=True)
        # Actual password inputType is still private, even with innocent text.
        for secret_type in (129,145,225,18):
            private=live_capture.Frame((original[0],original[1],original[2],original[3].replace(b'input-type="1"',('input-type="%d"'%secret_type).encode()),original[4]))
            self.assertTrue(state(private)["sensitive"])
            self.assertIsNone(pc.observed_editor(pc.observation(state(private))))

    def test_single_action_readback_proof_reaches_bridge_receipt(self):
        for before in ("", "Draft: "):
            final = before + "¡Sí, 👋🏽!\n東京 — café %s"
            original = capture(before)
            action = command(original, final)
            phone = Phone()
            phone.capture_stream = stream(original, capture(final))
            proof = handset.perform(phone.adb, action, state(original))
            write = phone.capture_stream.proc.stdin.write
            write.assert_called_once()
            parts = write.call_args.args[0].decode().rstrip("\n").split(" ")
            self.assertEqual(len(parts), 10)
            self.assertEqual(parts[0], "edit")
            self.assertEqual([base64.b64decode(v).decode() for v in parts[6:8]], [before, final])
            self.assertEqual(parts[8:], [TOKEN, hashlib.sha256(b"language-7").hexdigest()])
            relay = bridge.Handset("offline", "play", "emulator-5580")
            self.addCleanup(relay.worker.shutdown)
            relay.acknowledge = Mock()
            relay.poll_snapshot = Mock()
            relay.refresh_at = float("inf")
            job = Future()
            job.set_result(proof)
            relay.editing = (action["id"], job)
            relay.poll()
            self.assertEqual(relay.receipt, dict(id="android-13", ok=True, editorVerified=True,
                editorId=TOKEN, editorOperationId="language-7", editorTextDigest=hashlib.sha256(final.encode()).hexdigest()))
            relay.dispatch(action, state(original), COMPONENT)
            self.assertEqual(relay.acknowledge.call_count, 2)
            write.assert_called_once()

    def test_actual_physical_transport_bound_fill_and_replacement(self):
        for original_value in ("","Existing value"):
            final="An exact new value 🌊"
            original=capture(original_value)
            ui=pc.observation(state(original,"physical"))
            self.assertTrue(ui["canReplace"])
            field=pc.observed_editor(ui)
            self.assertEqual(field["existingText"],original_value)
            action=command(original,final,"physical")
            phone=Phone()
            phone.mode,phone.physical="physical",True
            phone.capture_stream=stream(original,capture(final))
            result=handset.perform(phone.adb,action,state(original,"physical"))
            self.assertEqual(result,dict(editorVerified=True,editorId=TOKEN,
                editorOperationId="language-7",editorTextDigest=hashlib.sha256(final.encode()).hexdigest()))
            phone.capture_stream.proc.stdin.write.assert_called_once()
            self.assertIsNone(pc.observed_editor(dict(ui,physical=False)))
            self.assertIsNone(pc.observed_editor(dict(ui,sensitive=True)))
            self.assertIsNone(pc.observed_editor(dict(ui,captureState="transition")))

    def test_accepted_write_can_precede_accessibility_refresh(self):
        original = capture()
        phone = Phone()
        worker = phone.capture_stream = stream(original, capture("Thanks 👋🏽"))
        worker.editor_frame.side_effect = [(1, original), (3, original), (4, capture("Thanks 👋🏽"))]
        result = handset.perform(phone.adb, command(original, "Thanks 👋🏽"), state(original))
        self.assertTrue(result["editorVerified"])
        worker.proc.stdin.write.assert_called_once()
        worker = phone.capture_stream = stream(original, original)
        worker.editor_frame.side_effect = [(1, original), (3, original), EOFError()]
        with self.assertRaises(handset.Uncertain):
            handset.perform(phone.adb, command(original, "Thanks 👋🏽"), state(original))
        worker.proc.stdin.write.assert_called_once()

    def test_ambiguous_or_failed_readback_is_never_replayed(self):
        original = capture()
        action = command(original, "new")
        for after, status, exc in ((capture("new", token="d"*32), "ok", handset.Uncertain),
                                   (capture("new"), None, handset.Uncertain),
                                   (capture("new"), "rejected", handset.Uncertain),
                                   (capture("ne"), "ok", handset.Declined),
                                   (capture(), "rejected", handset.Declined)):
            phone = Phone()
            phone.capture_stream = stream(original, after, status)
            with self.assertRaises(exc):
                handset.perform(phone.adb, action, state(original))
            phone.capture_stream.proc.stdin.write.assert_called_once()

    @unittest.skipUnless(shutil.which("java"), "JDK required for capture fixture")
    def test_java_capture_checks_the_actual_current_node_at_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "Bundle.java"
            bundle.write_text("""package android.os;
                public class Bundle {
                    public CharSequence value;
                    public void putCharSequence(String key,CharSequence text){value=text;}
                }""")
            compiler = ["javac"] if shutil.which("javac") else ["java", "-m", "jdk.compiler/com.sun.tools.javac.Main"]
            subprocess.run([*compiler, "-encoding", "UTF-8", "-d", directory, str(bundle),
                str(HERE / "RoomCapture.java"), str(HERE / "testdata" / "EditorProbe.java")], check=True)
            subprocess.run(["java", "-cp", directory, "EditorProbe"], check=True)


if __name__ == "__main__":
    unittest.main()
