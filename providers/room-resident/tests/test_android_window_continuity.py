"""Paired Play observations through World, Quinn and the SenseNova selector.

The bridge and provider below are in-process fixtures. No install, app launch,
external account, social interaction or live resident is involved.
"""
import io
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image

import brain
import phone_control as pc
import resident_nova
import sensenova_android as nova
from android import handset, interaction_proof
from resident_action_evidence import Evidence
from world import World


APP = "org.example.reader"
FOCUS = dict(kind="accessibility-window", package="android", resumedPackage=APP,
             windowId=65, windowType=3, protection="", rotation=0)
OPTIONS = [
    dict(label="Reader isn't responding", x=500, y=300, bounds=[100, 200, 900, 370]),
    dict(label="Close app", clickable=True, x=300, y=520, bounds=[210, 475, 390, 565]),
    dict(label="Wait", clickable=True, x=700, y=520, bounds=[610, 475, 790, 565]),
]


def sample(at, focus=FOCUS, **fields):
    packet = dict(package=focus["package"], device="play", physical=False, sensitive=False,
                  blocked="", width=720, height=1280, captureState="current",
                  capturedAt=at-.1, receivedAt=at, frameSequence=1,
                  view="a"*64, surface="b"*64, focusWindow=focus, nodes=OPTIONS)
    return dict(packet, **fields)


def image(size=(720, 1280)):
    output = io.BytesIO()
    Image.new("RGB", size, "gray").save(output, format="JPEG")
    return output.getvalue()


class Continuity(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.at = time.time()
        self.world = World(Path(directory.name)/"room.sqlite", self.at-2, portrait=True)
        self.addCleanup(self.world.db.close)
        self.world.autonomous_resident = True
        self.world.s["phoneHeld"] = True
        self.world.device.attach("local-fixture")
        self.service = SimpleNamespace(world=self.world, data=Path(directory.name), brain={}, epoch=1,
                                       stop=threading.Event(), eye=None, screen=None, screen_at=0, screen_view=None)
        self.jpeg = image()
        self.pair(sample(self.at), self.at)

    def pair(self, packet, at, frame=None):
        frame = (frame or self.jpeg) if not packet.get("blocked") else None
        reply = self.world.handset(packet, at, frame)
        self.service.screen = frame
        self.service.screen_at = packet["capturedAt"]
        self.service.screen_view = packet["view"] if frame else None
        return reply.get("command")

    def test_both_dialog_options_are_real_independent_decisions(self):
        snapshot = nova.capture(self.service, self.at, resident=True)
        self.assertTrue(snapshot["meta"]["matched"])
        self.assertAlmostEqual(snapshot["meta"]["ageSeconds"], .1, places=5)
        quinn = brain.resident_context(self.world.observe(self.at))["android"]
        self.assertEqual(quinn["focusWindow"], FOCUS)
        self.assertEqual([quinn["width"], quinn["height"]], [720, 1280])
        self.assertEqual([n["label"] for n in quinn["nodes"]], [n["label"] for n in OPTIONS])
        for node in OPTIONS[1:]:
            def model(payload):
                android = payload["state"]["android"]
                self.assertEqual(android["focusWindow"], FOCUS)
                self.assertEqual([n["label"] for n in android["controls"]], [n["label"] for n in OPTIONS])
                return {"answers": {k: {"choice": next(key for key, value in q["criteria"].items()
                        if value.startswith("tap #") and node["label"] in value)}
                        for k, q in payload["questions"].items()}}
            selected, _ = nova.select(SimpleNamespace(predict=model), snapshot, "Read the waiting document")
            self.assertEqual(selected["input"], {k:node[k] for k in ("x", "y")})
            _, meta = nova.validate_input(self.service, selected, snapshot, self.at)
            self.assertEqual(meta["interactionValidation"]["status"], "verified")
        self.assertIsNone(self.world.s.get("residentPendingAndroid"))

    def test_actual_autonomous_step_tracks_input_then_observed_window(self):
        goal = "Read the waiting document"
        resident_nova.apply(self.world, {"goal":goal}, {}, "thought-1", self.at)
        def model(payload):
            return {"answers": {k: {"choice": next(key for key, value in q["criteria"].items()
                    if value.startswith("tap #") and "Wait" in value)}
                    for k, q in payload["questions"].items()}}
        self.assertEqual(resident_nova.step(self.service, SimpleNamespace(predict=model)), "started")
        command = self.pair(sample(self.at+1, frameSequence=2), self.at+1)
        self.assertEqual(command["input"], dict(x=700, y=520))
        receipt = dict(id=command["id"], ok=True, inputStarted=True,
                       touchPixels=[[503,665]], displaySize=[720,1280])
        self.world.ack(receipt, self.at+1.1)
        waiting = self.world.device.action_evidence.current
        self.assertEqual(waiting["status"], "input accepted; effect pending")
        self.assertNotIn("ui", nova.capture(self.service, self.at+1.1, resident=True))
        state = sample(self.at+1.3, blocked="unavailable", sensitive=True, package="", focusWindow=None,
                       nodes=[], afterReceipt=command["id"], captureState="transition", captureReason="focus")
        self.assertIsNone(self.pair(state, self.at+1.3))
        self.assertEqual(nova.readiness(self.service, self.at+1.3)["captureState"], "transition")
        self.assertEqual(waiting["status"], "input accepted; effect pending")
        focus = dict(FOCUS, kind="resumed-activity", package=APP, windowType=1, windowId=25)
        changed = sample(self.at+1.6, focus, view="c"*64, surface="d"*64, frameSequence=4,
                         afterReceipt=command["id"], nodes=[dict(x=300, y=400, label="Contents")])
        self.assertIsNone(self.pair(changed, self.at+1.6))
        snapshot = nova.capture(self.service, self.at+1.6, resident=True)
        current = nova.payload(snapshot, goal, "choice")["state"]["android"]
        self.assertEqual(current["lastInput"]["touchPixels"], receipt["touchPixels"])
        self.assertEqual(current["lastInput"]["status"], "post-input change observed")
        self.assertNotIn("lastInput", nova.payload(snapshot, goal)["state"]["android"])
        self.assertIn("focusWindow", waiting["changed"])
        self.assertIn("not established", waiting["observation"])
        self.assertEqual(self.world.s["residentMind"]["novaGoal"]["goal"], goal)

    def test_autonomous_read_navigation_with_revised_capture_clock(self):
        focus=dict(FOCUS,kind="resumed-activity",package=APP,windowType=1,windowId=25)
        node=dict(label="View post",clickable=True,x=300,y=520,bounds=[210,475,390,565])
        before=sample(self.at,focus,bridgeInstance="native-stream",nodes=[node],frameSequence=1)
        self.pair(before,self.at)
        goal="Read the catalog entry"
        resident_nova.apply(self.world,{"goal":goal},{}, "thought-1",self.at)
        def model(payload):
            return {"answers":{k:{"choice":next(key for key,value in q["criteria"].items()
                if value.startswith("tap #") and "View post" in value)} for k,q in payload["questions"].items()}}
        self.assertEqual(resident_nova.step(self.service,SimpleNamespace(predict=model)),"started")
        command=self.pair(dict(before,frameSequence=2,capturedAt=self.at+.9),self.at+1)
        self.assertEqual(command["input"],dict(x=300,y=520))
        self.world.ack(dict(id=command["id"],ok=True,inputStarted=True),self.at+1.1)
        self.assertEqual(self.world.device.action_evidence.current["status"],"input accepted; effect pending")
        opened=dict(focus,windowId=26)
        after=sample(self.at+1.3,opened,bridgeInstance="native-stream",frameSequence=3,
            capturedAt=self.at+1.05,afterReceipt=command["id"],view="c"*64,surface="d"*64,
            nodes=[dict(label="Catalog contents",x=400,y=500)])
        self.assertIsNone(self.pair(after,self.at+1.3))
        snap=nova.capture(self.service,self.at+1.3,resident=True)
        self.assertTrue(snap["meta"]["matched"]);self.assertIn("ui",snap)
        self.assertEqual(snap["lastInput"]["status"],"post-input change observed")
        self.assertEqual(self.world.s["residentMind"]["novaGoal"]["goal"],goal)
        self.assertFalse(self.world.s.get("residentPendingAndroid"))

    def test_stale_and_mismatched_frames_do_not_reach_decision(self):
        delayed = self.at + pc.FRAME_MAX_AGE
        self.assertNotIn("ui", nova.capture(self.service, delayed, resident=True))
        stale = brain.resident_context(self.world.observe(delayed))["android"]
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["nodes"], [])
        self.assertNotIn("focusWindow", stale)
        self.assertEqual(pc.targets(self.world.device.current(delayed)), [])
        self.service.screen_at = self.at
        self.assertFalse(nova.readiness(self.service, self.at)["matched"])
        self.pair(sample(delayed), delayed, image((1280, 720)))
        self.assertFalse(nova.readiness(self.service, delayed)["matched"])
        focus = dict(FOCUS, rotation=1)
        state = sample(delayed+1, focus, width=1280, height=720, surface="c"*64)
        self.pair(state, delayed+1, image((1280, 720)))
        self.assertTrue(nova.readiness(self.service, delayed+1)["matched"])
        self.world.device.detach("local-fixture")
        self.assertFalse(nova.readiness(self.service, delayed+1)["matched"])

    def test_overlay_retains_its_mapping_even_while_resumed_app_changes(self):
        snapshot = nova.capture(self.service, self.at, resident=True)
        op = dict(target="tap", input=dict(x=300, y=520))
        for resumed in ("", "android", "org.example.map"):
            self.pair(sample(self.at+1, dict(FOCUS,resumedPackage=resumed)), self.at+1)
            _, meta = nova.validate_input(self.service, op, snapshot, self.at+1)
            self.assertEqual(meta["interactionValidation"]["status"], "verified")
        for change in ({"windowId":66}, {"rotation":2}, {"windowType":2}):
            self.pair(sample(self.at+2, dict(FOCUS, **change)), self.at+2)
            with self.assertRaisesRegex(ValueError, "coordinate mapping"):
                nova.validate_input(self.service, op, snapshot, self.at+2)

    def test_replaced_screen_cannot_yield_or_report_completion(self):
        snapshot = nova.capture(self.service, self.at, resident=True)
        snapshot["_refreshAndroid"] = lambda: nova.refresh_android(self.service,snapshot,self.at+1)
        def model(payload):
            self.pair(sample(self.at+1, dict(FOCUS,windowId=78)),self.at+1)
            return {"answers": {k: {"choice": next(key for key, value in q["criteria"].items()
                    if value.startswith("No physical input"))} for k, q in payload["questions"].items()}}
        with self.assertRaisesRegex(ValueError, "coordinate mapping"):
            nova.select(SimpleNamespace(predict=model), snapshot, "Read the waiting document")

    def test_normal_runtime_permissions_are_user_interface_choices(self):
        package = "com.android.permissioncontroller"
        focus = dict(FOCUS, package=package, resumedPackage=package, windowType=1, kind="resumed-activity")
        tap=dict(x=300,y=520)
        for label in ("While using the app","Only this time","Don't allow"):
            with self.subTest(label=label):
                nodes=[dict(OPTIONS[1],label=label)]
                play=pc.observation(sample(self.at,focus,nodes=nodes))
                physical=pc.observation(sample(self.at,focus,nodes=nodes,device="physical",physical=True))
                self.assertTrue(nova.authorize_measured_operation(play,"tap",tap))
                self.assertIsNotNone(interaction_proof.public_mapping(play,[720,1280]))
                self.assertIsNotNone(interaction_proof.public_mapping(physical,[720,1280]))
                if label=="Don't allow":
                    self.assertTrue(nova.authorize_measured_operation(physical,"tap",tap))
                else:
                    self.assertFalse(pc.resident_effect_safe(physical,"tap",tap))
                    with self.assertRaisesRegex(ValueError,"protected device"):
                        nova.authorize_measured_operation(physical,"tap",tap)
                for ui in (play,physical):
                    self.assertFalse(pc.resident_effect_safe(dict(ui,sensitive=True),"tap",tap))

    def test_contradictory_device_pair_never_grants_native_mapping(self):
        for device,physical in (("play",True),("physical",False)):
            with self.subTest(device=device,physical=physical):
                packet=sample(self.at,device=device,physical=physical)
                ui=pc.observation(packet)
                # Device consistency is measured at the actual native proof
                # and readiness boundary, not inferred from a permission label.
                self.assertIsNone(interaction_proof.public_mapping(ui,[720,1280]))
                self.pair(packet,self.at)
                self.assertFalse(nova.readiness(self.service,self.at)["matched"])

    def test_both_launcher_projections_are_distinct_from_actual_receipts(self):
        for y, pixel in ((495, [613,633]), (772, [613,987])):
            data = dict(x=852,y=y)
            mapping = nova._visual_mapping({"screenSize":[720,1280]},data,{})
            self.assertEqual(mapping["points"][0]["projectedPixel"],pixel)
            adb = Mock(return_value=b"")
            state = sample(self.at)
            handset.perform(adb,dict(action="phone",target="tap",view=state["view"],input=data),state)
            self.assertEqual(adb.call_args.kwargs["stdin"],f"input tap {pixel[0]} {pixel[1]}\n".encode())
            action = dict(id="one",target="tap")
            evidence = Evidence()
            evidence.start(action,sample(1),1)
            evidence.receipt(action,dict(ok=True),2)
            self.assertNotIn("touchPixels",evidence.current)
            evidence.receipt(action,dict(ok=True,touchPixels=[pixel],displaySize=[720,1280]),2)
            self.assertEqual(evidence.current["touchPixels"],[pixel])
            self.assertIsNone(evidence.observe({"afterReceipt":"one"},sample(1.9),2.3))
            self.assertIn("predates",evidence.current["observation"])
