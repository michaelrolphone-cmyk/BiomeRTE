"""Offline coordinate checks and optional isolated model calibration.

From providers/room-resident with an already running local decision server:
PYTHONPATH=. python tests/test_visual_mapping.py --endpoint http://127.0.0.1:18777

No resident, real screens, device, rental or model startup. The endpoint
receives only synthetic images and a spatial question without answer labels.
"""
import base64
import hashlib
import io
import json
import sys
import time
import unittest
from types import SimpleNamespace

from PIL import Image, ImageDraw

from android import handset, interaction_proof
import sensenova_android as android
import sensenova_provider as provider


SIZES = ((720, 1280), (736, 1280), (1280, 720), (641, 641))
POSITIONS = ((.09, .12), (.50, .50), (.924, .552), (.25, .89))


def fixture(size, xy):
    """One visible red square and one distractor. No target metadata in the UI."""
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    x, y = xy
    draw.ellipse((size[0]//2-20, 25, size[0]//2+20, 65), fill="blue")
    draw.rectangle((x-16, y-16, x+16, y+16), fill="red")
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=72)
    frame = buffer.getvalue()
    ui = dict(device="play", package="org.example.fixture", nodes=[], sensitive=False,
              apps=[], catalog=[], internet=False, physical=False, view="a"*64, surface="b"*64,
              width=size[0], height=size[1], focusWindow=dict(package="org.example.fixture"))
    return dict(frame=frame, ui=ui, residentGoal=True,
                meta=dict(screenSize=list(size), screenSHA256=hashlib.sha256(frame).hexdigest(),
                          view=ui["view"], observedAt=1.0))


def calibration(model):
    """Report per-position residuals so translation and scale can be distinguished."""
    for size in SIZES:
        for u, v in POSITIONS:
            expected = [round((size[0]-1)*u), round((size[1]-1)*v)]
            snapshot = fixture(size, expected)
            stages = []
            start = time.monotonic()
            data = android.ground(model, snapshot, "Locate the red square.", False, stages)
            pixel = list(map(int, handset.position(data, "", snapshot["ui"])))
            error = [a-b for a,b in zip(pixel, expected)]
            yield dict(size=size, expected=expected, projected=pixel, residual=error,
                       insideSquare=max(map(abs, error))<=16, seconds=time.monotonic()-start,
                       prediction=stages[0]["boxes"][0])


def decoded(payload):
    key = payload["state"]["observedViews"]["android"]
    return base64.b64decode(payload["assets"][key]["data_base64"], validate=True)


def reference_detector(payload):
    # Independent, fixture-only image measurement. This deliberately reads
    # the actual request asset instead of using the test's expected center.
    with Image.open(io.BytesIO(decoded(payload))) as image:
        mask = image.convert("RGB").getchannel("G").point(lambda p: 255 if p<100 else 0)
        red = image.convert("RGB").getchannel("R").point(lambda p: 255 if p>160 else 0)
        mask.paste(0, mask=red.point(lambda p: 255-p))
        x1, y1, x2, y2 = mask.getbbox()
        box = dict(left=x1/(image.width-1), top=y1/(image.height-1),
                   right=(x2-1)/(image.width-1), bottom=(y2-1)/(image.height-1))
    return {"answers":{"result":{"box":box}}}


class Mapping(unittest.TestCase):
    def test_frame_to_native_projection(self):
        rows = list(calibration(SimpleNamespace(predict=reference_detector)))
        self.assertEqual(len(rows), len(SIZES)*len(POSITIONS))
        for row in rows:
            self.assertLessEqual(max(map(abs, row["residual"])), 1, row)

    def test_entire_gesture_grid_agrees_with_bridge(self):
        for size in SIZES:
            ui = dict(width=size[0], height=size[1])
            for value in range(1001):
                point = (value, 1000-value)
                projected = interaction_proof._pixels(point, size)
                native = handset.position(dict(x=point[0], y=point[1]), "", ui)
                self.assertEqual(list(projected), list(map(int, native)))
                for p, n, d in zip(projected, point, size):
                    self.assertLessEqual(abs(p-n*(d-1)/1000), .5)

    def test_recorded_miss_is_not_corrected_or_certified(self):
        snapshot = fixture((720, 1280), (664, 706))
        snapshot["ui"]["nodes"] = [dict(label="Marker", x=924, y=552, bounds=[902,540,946,564],
                                         editable=False, focused=False, clickable=True)]
        snapshot["goalEpisode"] = dict(guidance="Look for a red shape", steps=[
            dict(action="phone", target="tap", parameters=dict(x=917,y=674), effect="unchanged"),
            dict(action=dict(target="tap",input=dict(x=918,y=675)), status="operation-complete",
                 decisionEvidence=[dict(box=dict(left=.918))])])
        def predict(payload):
            self.assertEqual(decoded(payload), snapshot["frame"])
            q = next(iter(payload["questions"].values()))
            state = payload["state"]
            node = state["android"]["controls"][0]
            if q["type"]=="choice":
                self.assertEqual(node["x"], 924)
                self.assertEqual(state["goalEpisode"], snapshot["goalEpisode"])
                ident = next(k for k,v in q["criteria"].items() if v=="tap at visual coordinates")
                return dict(answers=dict(choice_0=dict(choice=ident)))
            self.assertEqual(node["bounds"], [.902,.54,.946,.564])
            self.assertEqual([node["x"], node["y"]], [.924,.552])
            self.assertEqual(state["goalEpisode"]["steps"], [
                dict(action="phone", target="tap", effect="unchanged"),
                dict(target="tap", status="operation-complete")])
            self.assertEqual(state["goalEpisode"]["guidance"], "Look for a red shape")
            return dict(answers=dict(result=dict(box=dict(left=.91, top=.668, right=.93, bottom=.688),
                                                 confidence=.8)),
                        transportMetrics=dict(requestId="c"*32, decisionTraceId="d"*32))
        selected, _ = android.select(SimpleNamespace(predict=predict), snapshot, "Find a red shape")
        self.assertEqual(selected["input"], dict(x=920,y=678))
        mapping = selected["visualMapping"]
        self.assertEqual(mapping["source"], "model-box")
        self.assertEqual(mapping["requestId"], "c"*32)
        self.assertEqual(mapping["points"][0]["confidence"], .8)
        self.assertEqual(mapping["points"][0]["projectedPixel"], [661,867])
        self.assertEqual(snapshot["ui"]["nodes"][0]["x"], 924)
        self.assertNotIn("Marker", json.dumps(mapping))
        calls = []
        def record_only(*args, **kwargs):
            calls.append(kwargs["stdin"])
            return b""
        handset.perform(record_only, dict(action="phone", **selected), snapshot["ui"])
        self.assertEqual(calls, [b"input tap 661 867\n"])
        # A valid unchanged local patch is possible even when the point missed.
        check = interaction_proof.verify(selected["interactionProof"], snapshot["ui"],
                                         snapshot["frame"], "tap", selected["input"])
        self.assertEqual(check["status"], "verified")
        self.assertFalse(android.pc.inside_control(snapshot["ui"]["nodes"][0], selected["input"]))

    def test_named_control_and_swipe_have_distinct_evidence(self):
        snapshot = fixture((1280, 720), (639, 360))
        snapshot["ui"]["nodes"] = [dict(label="Marker", x=500, y=500, bounds=[480,470,520,530],
                                         editable=False, focused=False, clickable=True)]
        def predict(payload):
            answers = {}
            for k,q in payload["questions"].items():
                if q["type"]=="choice":
                    answers[k] = dict(choice=next(i for i,v in q["criteria"].items() if v.startswith(prefix)))
                else:
                    x,y = (0.,1.) if k=="start" else (1.,0.)
                    answers[k] = dict(box=dict(left=x, top=y, right=x, bottom=y))
            return dict(answers=answers)
        prefix = "tap #"
        model = SimpleNamespace(predict=predict)
        named, _ = android.select(model, snapshot, "Find the marker")
        mapping = named["visualMapping"]
        self.assertEqual(mapping["source"], "measured-control")
        self.assertEqual(mapping["points"], [dict(center1000=[500,500], projectedPixel=[640,360])])
        prefix = "swipe"
        swipe, _ = android.select(model, snapshot, "Move across the image")
        points = swipe["visualMapping"]["points"]
        self.assertEqual([p["projectedPixel"] for p in points], [[0,719],[1279,0]])
        self.assertEqual(handset.position(swipe["input"], "2", snapshot["ui"]), ["1279","0"])


if __name__=="__main__":
    if sys.argv[1:2]==["--endpoint"]:
        model = provider.LocalDecisionProvider(enabled=True, mode="http", endpoint=sys.argv[2])
        for row in calibration(model):
            print(json.dumps(row), flush=True)
    else:
        unittest.main()
