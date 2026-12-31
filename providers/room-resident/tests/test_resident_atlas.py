"""Only local differential fixtures, never a live GPU or the owner's room."""
import base64
from copy import deepcopy
import io
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch
from PIL import Image
import resident_atlas as atlas
import resident_experience as history
import resident_spatial as spatial
import sensenova_manual as manual
import sensenova_provider as sp


def point(ident, status="changed", xy=(.2, .3), action="move_object"):
    return dict(eventId=ident, xy=list(xy), records=[
        dict(kind="decision and dispatch result", expectedEffect="private forecast"),
        dict(kind="action result", action=action, target="brush", operation="private handle",
             observation="private chat", physicalEffect=dict(status=status, changes={
                 "objects": {"after": {"brush": {"on": "rug"}}} if status == "changed" else {},
                 "hairSet": {"after": {"private cue": "private note"}}}))])


def snapshot():
    return dict(revision=12, focus={"topic": "private idea"},
                regions=[point(99812), point(19912, "unchanged", (.8, .6))])


def question(request):
    return next(k for k in request["questions"] if k.startswith("focus_"))


class Atlas(unittest.TestCase):
    def setUp(self):
        data = io.BytesIO()
        Image.new("RGB", (36, 64), "#654321").save(data, format="JPEG")
        self.eye = data.getvalue()
        self.payload, self.candidates = sp.build_request(
            {"available": {"stand": [], "sit": []}}, "Goal", images={"room": self.eye})
        self.motor = {"choice_0": {"choice": next(iter(self.candidates))}}

    def test_one_extra_question_in_first_call_only_and_frozen_binding(self):
        page = snapshot()
        old = deepcopy(self.payload)
        def reply(request):
            key = question(request)
            self.assertEqual(request["state"], old["state"])
            self.assertEqual(request["questions"]["choice_0"], old["questions"]["choice_0"])
            self.assertEqual(len(request["assets"]), 2)
            eye_id = request["state"]["observedViews"]["room"]
            self.assertEqual(base64.b64decode(request["assets"][eye_id]["data_base64"]), self.eye)
            chart_id, = set(request["assets"]) - {eye_id}
            chart = Image.open(io.BytesIO(base64.b64decode(request["assets"][chart_id]["data_base64"])))
            self.assertEqual(chart.format, "PNG")
            self.assertLessEqual(max(chart.size), 1568)
            self.assertGreater(len(chart.getcolors(maxcolors=chart.width * chart.height)), 2)
            q = request["questions"][key]
            self.assertEqual(q["instructions"].count(chart_id), 1)
            self.assertIn("Explore", q["instructions"])
            self.assertIn("observed on rug", q["criteria"]["point_1"])
            self.assertIn("unchanged", q["criteria"]["point_2"])
            self.assertNotIn("private", json.dumps(request))
            self.assertNotIn("99812", json.dumps(q))
            return {"answers": {**self.motor, key: {"choice": "point_1"}}, "providerMetrics": {"sequence": 5}}

        provider = Mock()
        provider.predict.side_effect = reply
        proxy = atlas.wrap(provider, page, goal="Explore")
        page["revision"] += 1
        page["regions"].reverse()
        page["regions"][1]["eventId"] = 0
        page["regions"][1]["xy"][0] = .9
        response = proxy.predict(self.payload)
        self.assertEqual(self.payload, old)
        self.assertEqual(response["answers"], self.motor)
        self.assertEqual(response["providerMetrics"]["sequence"], 5)
        self.assertEqual((proxy.selection, proxy.revision), (99812, 12))
        provider.predict.side_effect = lambda payload: {"answers": self.motor}
        proxy.predict(self.payload)
        self.assertEqual(provider.predict.call_count, 2)
        self.assertIs(provider.predict.call_args.args[0], self.payload)

    def test_real_selector_keeps_motor_action_independent(self):
        requests = []
        def reply(payload):
            requests.append(payload)
            answers = {}
            for key, q in payload["questions"].items():
                if key.startswith("focus_"):
                    choice = "point_2"
                else:
                    choice = next(k for k, v in q["criteria"].items() if v.startswith(("walk:", "vanity:")))
                answers[key] = {"choice": choice}
            return {"answers": answers}
        provider = Mock()
        provider.predict.side_effect = reply
        proxy = atlas.wrap(provider, snapshot())
        frame = dict(available={"walk": ["vanity", "bed"]}, nativeObservation={}, telemetry={}, eye=self.eye)
        operation, _ = manual.select(proxy, frame, "Go towards the vanity")
        self.assertEqual(operation, {"action": "walk", "target": "vanity"})
        self.assertEqual(proxy.selection, 19912)
        self.assertEqual([len(p["questions"]) for p in requests], [2, 1])

    def test_unavailable_or_invalid_choice_does_not_block_a_valid_motor_decision(self):
        for label in ("keep", None, "point_0", "point_3", 1, ["point_1"]):
            provider = Mock()
            def reply(payload):
                answers = dict(self.motor)
                if label is not None:
                    answers[question(payload)] = {"choice": label}
                return {"answers": answers}
            provider.predict.side_effect = reply
            proxy = atlas.wrap(provider, snapshot())
            motor = proxy.predict(self.payload)
            self.assertIsNone(proxy.selection)
            self.assertIn("selected", sp.interpret_response(motor, "choice", self.candidates))
            provider.predict.assert_called_once()

    def test_compatibility_and_private_events_pass_through(self):
        for allowed, points in ((False, snapshot()["regions"]),
                                (True, [point(i+1, action=name) for i, name in enumerate(
                                    ["phone", "room_message", "memory", "text", "pick_up"])]),
                                (True, [point(1, xy=[float("nan"), 0]), point(True), point(3, xy=[])])):
            provider = Mock(supports_attention_atlas=allowed)
            proxy = atlas.wrap(provider, {"regions": points})
            proxy.predict(self.payload)
            provider.predict.assert_called_once_with(self.payload)
            self.assertIsNone(proxy.selection)
        with patch.object(atlas, "_chart", side_effect=ImportError):
            provider = Mock()
            atlas.wrap(provider, snapshot()).predict(self.payload)
            provider.predict.assert_called_once_with(self.payload)

    def test_transport_failure_is_not_replayed(self):
        provider = Mock()
        provider.predict.side_effect = ConnectionError()
        with self.assertRaises(ConnectionError):
            atlas.wrap(provider, snapshot()).predict(self.payload)
        provider.predict.assert_called_once()

    def test_protocol_boundaries_leave_unrelated_requests_untouched(self):
        provider = Mock()
        payload = {"questions": self.payload["questions"], "images": ["native-image-url"]}
        atlas.wrap(provider, snapshot()).predict(payload)
        provider.predict.assert_called_once_with(payload)
        provider.reset_mock()
        oversized = {"regions": [point(i+1) for i in range(sp.MAX_OPTIONS)]}
        proxy = atlas.wrap(provider, oversized)
        proxy.predict(self.payload)
        self.assertEqual(proxy.status, "chart-exceeds-protocol")
        provider.predict.assert_called_once_with(self.payload)
        provider.reset_mock()
        bad = {"regions": [dict(point(3), records="bad"), dict(point(4), records=5)]}
        atlas.wrap(provider, bad).predict(self.payload)
        provider.predict.assert_called_once_with(self.payload)

    def test_selection_reaches_real_spatial_memory_without_rebinding_on_a_late_result(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE " + history.TABLE +
                   "(seq INTEGER PRIMARY KEY, identity TEXT UNIQUE, body TEXT)")
        for i in range(2):
            history.put(db, dict(kind="action result", at=i, action="walk", target="vanity",
                                 worldBefore={"x": 0}, worldAfter={"x": i}))
        mind = {}
        view = spatial.view(db, mind, "walk")
        self.assertEqual(len(view["regions"]), 2)
        provider = Mock()
        provider.predict.side_effect = lambda p: {"answers": {**self.motor, question(p): {"choice": "point_2"}}}
        proxy = atlas.wrap(provider, view)
        proxy.predict(self.payload)
        self.assertEqual(proxy.selection, view["regions"][1]["eventId"])
        obs = {"spatialAttention": view}
        self.assertTrue(spatial.apply(db, mind, {"eventId": proxy.selection}, obs, "motor", 2))
        self.assertFalse(spatial.apply(db, mind, {"eventId": view["regions"][0]["eventId"]}, obs, "late", 3))
        self.assertEqual(spatial.view(db, mind)["focus"]["eventId"], proxy.selection)
