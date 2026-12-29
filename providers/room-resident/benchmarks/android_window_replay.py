"""Replay an Android transition through the production loopback HTTP bridge.

Run from providers/room-resident with Python 3 and Pillow. Pass --source
/path/to/other/providers/room-resident to test another checkout in a new
process. All state is temporary. JPEGs and focused XML are generated, the
provider stops at request construction and no ADB or model call is made.
"""
import argparse
from collections import Counter
from contextlib import closing
import io
import json
from math import ceil
from pathlib import Path
import platform
from statistics import median
import sys
import tempfile
import threading
import time

from PIL import Image, ImageDraw


APP = "org.example.reader"
# (name, actual focused owner, resumed package, window type, control)
WINDOWS = [
    ("launcher", "org.example.launcher", "org.example.launcher", 1, "Reader"),
    ("opening", APP, "", 1, "Open document"),
    ("reader", APP, APP, 1, "Contents"),
    ("dialog", "android", APP, 3, "Wait"),
    ("permission", "com.android.permissioncontroller", APP, 1, "Only this time"),
    ("keyboard", "org.example.keyboard", APP, 2, "Space"),
    ("shade", "com.android.systemui", "", 3, "Notifications"),
    ("landscape", APP, APP, 1, "Rotate"),
    ("resize", APP, APP, 1, "Zoom"),
]


def fixture(name, focused, resumed, window_type, label):
    size = {"landscape":(1280,720), "resize":(960,540)}.get(name, (720,1280))
    image = Image.new("RGB", size, "#f7f8ff")
    draw = ImageDraw.Draw(image)
    draw.rectangle((120,220,380,300), fill="#acdef3")
    draw.text((135,235),label,fill="#052147")
    stream = io.BytesIO()
    image.save(stream,format="JPEG",quality=80)
    activity = resumed+"/.Main" if resumed else ""
    kind = "accessibility-window" if focused != resumed else "resumed-activity"
    component = focused+"/@window-13" if focused != resumed else activity
    xml = (f'<hierarchy resumed-component="{activity}" focused-package="{focused}" '
           f'focused-window="13" window-type="{window_type}" focus-kind="{kind}" '
           f'rotation="{int(size[0]>size[1])}"><node package="{focused}" text="{label}" '
           f'clickable="true" bounds="[120,220][380,300]"/></hierarchy>').encode()
    return component, *size, xml, stream.getvalue()


def stats(samples):
    values = sorted(samples)
    return {"n":len(values), "medianMs":round(median(values),3),
            "p95Ms":round(values[ceil(.95*len(values))-1],3)} if values else {"n":0}


def run(rounds, source):
    sys.path[:0] = [str(source),str(source/"android")]
    import bridge
    import handset
    import server
    import sensenova_android as nova

    class IsolatedPhone(bridge.Handset):
        def adb(self,*args,**options):
            if args==("shell","getprop","ro.build.version.sdk"):return b"35"
            raise AssertionError("This replay must never call a device")

    fixtures = {name:fixture(name,*attrs) for name,*attrs in WINDOWS}
    counters = Counter(wrongObservation=0)
    latencies, common, first, recoveries = [], [], [], []
    matched = Counter()
    with tempfile.TemporaryDirectory() as data:
        service = server.Resident(Path(data))
        world = service.world
        world.autonomous_resident = True
        world.s["phoneHeld"] = True
        with closing(world.db), server.Server(service,0) as http:
            bridge.HOST_PORT = http.server_address[1]
            phone = IsolatedPhone(service.keys["phone"],"play","emulator-5554")
            session = phone.lifecycle = bridge.HandsetSession(phone.token,phone.mode)
            thread = threading.Thread(target=http.serve_forever,daemon=True)
            thread.start()

            def publish(name, age=0):
                capture = fixtures[name]
                state = handset.observation(phone.adb,capture[0],None,capture=capture)
                state["capturedAt"] = time.time()-age
                result = phone.publish_play(state,capture[-1])
                if result.get("command"):raise AssertionError("Unexpected native input")
                return nova.capture(service,resident=True)

            try:
                session.ensure()
                publish("launcher")  # one unmeasured warm-up
                for _ in range(rounds):
                    launch = None
                    for name, focused, resumed, _, label in WINDOWS:
                        if name=="opening":
                            pending = handset.observation(phone.adb,"",None)
                            phone.publish_play(dict(pending,captureState="transition"),b"")
                            counters["falseFreshDuringTransition"] += int("ui" in nova.capture(service,resident=True))
                            launch = time.perf_counter()
                        start = time.perf_counter()
                        snapshot = publish(name)
                        counters["validPackets"] += 1
                        counters["ownerAvailable"] += int(service.display(time.time())==fixtures[name][-1])
                        if "ui" not in snapshot:continue
                        state = nova.payload(snapshot,"Locate the current control","choice")["state"]["android"]
                        if (state.get("package")!=focused or snapshot["frame"]!=fixtures[name][-1]
                                or not any(node["label"]==label for node in state["controls"])):
                            counters["wrongObservation"] += 1
                            continue
                        now = time.perf_counter()
                        latencies.append((now-start)*1000)
                        if resumed:common.append(latencies[-1])
                        if launch is not None:
                            first.append((now-launch)*1000)
                            launch = None
                        matched[name] += 1
                        counters["paired"] += 1
                        counters["focusMetadata"] += int(bool(state.get("focusWindow")))
                    # Same clock and session. The older image must not replace
                    # the last current packet or be relabeled on receipt.
                    late = publish("launcher",age=10)
                    counters["lateReplacedCurrent"] += int(late.get("frame")==fixtures["launcher"][-1])
                    expired = nova.capture(service,time.time()+6,resident=True)
                    counters["falseFreshAfter6s"] += int("ui" in expired)
                    start = time.perf_counter()
                    session.close()
                    while world.device.connected():
                        if time.perf_counter()-start>3:raise TimeoutError("session close")
                        time.sleep(.001)
                    session.ensure()
                    recovered = publish("launcher")
                    if "ui" in recovered:recoveries.append((time.perf_counter()-start)*1000)
            finally:
                session.close()
                service.stop.set()
                phone.worker.shutdown()
                http.shutdown()
                thread.join()
    return dict(python=platform.python_version(),host=platform.system(),rounds=rounds,**counters,
                pairedByFixture={name:matched[name] for name in fixtures},
                publishToPayload=stats(latencies),knownResumedOnly=stats(common),
                launchToFirstValid=stats(first),sessionRecovery=stats(recoveries))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(json.dumps(run(args.rounds,args.source.resolve()),indent=2))
