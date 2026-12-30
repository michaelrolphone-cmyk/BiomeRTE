"""Run in the Android container (or its isolated ReDroid sidecar). No published ports."""
import contextlib
import hashlib
import hmac
import http.client
import json
import os
import pathlib
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import handset
import app_identity

try:
    import catalog
except ModuleNotFoundError as exc:
    if exc.name != "catalog":
        raise
    catalog = None

ENDPOINT = "/bridge/api.sock"
HOST_PORT = None  # Set only by the explicit USB launcher.
APP = handset.APP
AVD = "system-images;android-34;default;x86_64"
MAX_BYTES = 5 << 20
FORWARD = {
    "GET": re.compile(r"/api/(phone|camera\.jpg|image/[a-zA-Z0-9_-]+)"),
    "PUT": re.compile(r"/api/capture/[a-zA-Z0-9_-]+"),
    "POST": re.compile(r"/api/ack"),
}
PNG_END = b"IEND\xae\x42\x60\x82"
DISPLAY_LIMIT = 4_500_000


def display_frame(png):
    """Keep native dimensions for hit testing. Scale only the optional preview."""
    if len(png) <= DISPLAY_LIMIT:
        return png
    try:
        small = subprocess.run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "image2pipe", "-c:v", "png",
            "-i", "pipe:0", "-frames:v", "1", "-vf",
            "scale=1280:1280:force_original_aspect_ratio=decrease", "-pix_fmt", "rgb24",
            "-threads", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1"
        ], input=png, timeout=5, capture_output=True, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if small.startswith(b"\x89PNG\r\n\x1a\n") and small.endswith(PNG_END) and len(small)<=DISPLAY_LIMIT:
        return small


def snapshot_jpeg(png):
    """Encode the exact safe Play snapshot at its original dimensions.
    The paired endpoint accepts JPEG, unlike legacy screen.png.
    """
    if not png or not png.startswith(b"\x89PNG\r\n\x1a\n") or not png.endswith(PNG_END):
        return None
    try:
        frame=subprocess.run([
            "ffmpeg","-nostdin","-loglevel","error","-f","image2pipe","-c:v","png",
            "-i","pipe:0","-frames:v","1","-threads","1","-c:v","mjpeg","-q:v","3",
            "-f","image2pipe","pipe:1"
        ],input=png,timeout=5,capture_output=True,check=True).stdout
    except (OSError,subprocess.SubprocessError):
        return None
    if frame.startswith(b"\xff\xd8") and frame.endswith(b"\xff\xd9") and len(frame)<=DISPLAY_LIMIT:
        return frame


class API(http.client.HTTPConnection):
    def connect(self):
        if HOST_PORT is not None:
            self.sock = socket.create_connection(("127.0.0.1", HOST_PORT), self.timeout)
            return
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(ENDPOINT)


class HandsetSession:
    """Own connection presence independently of observation cadence."""
    def __init__(self, token, mode):
        self.token,self.mode=token,mode
        self.conn=self.response=None
        self.ident=None

    def ensure(self):
        import select
        if self.response is not None:
            if self.response.fp is not None and not select.select([self.response.fp],[],[],0)[0]:
                return
            self.close()
        conn=API('127.0.0.1',timeout=6)
        try:
            body=json.dumps({'device':self.mode}).encode()
            conn.request('POST','/api/handset/session',body=body,headers={
                'Authorization':'Bearer '+self.token,'Content-Type':'application/json','Connection':'close'})
            response=conn.getresponse()
            ident=response.getheader('X-Handset-Session','')
            if response.status!=200 or not re.fullmatch(r'[a-f0-9]{32}',ident) or response.read(1)!=b'1':
                response.close()
                raise OSError('Room handset session not accepted')
            self.conn,self.response=conn,response
            self.ident=ident
        except BaseException:
            conn.close()
            raise

    def close(self):
        if self.response is not None:self.response.close()
        if self.conn is not None:self.conn.close()
        self.response=self.conn=self.ident=None

    def __enter__(self):return self
    def __exit__(self,*args):self.close()


def call(token, method, path, data=None, mime=None, source=None, view=None, participants=False):
    headers = {"Authorization": "Bearer " + token, "Connection": "close"}
    if mime:
        headers["Content-Type"] = mime
    if source:
        headers["X-Camera-Source"] = source
    if view:
        headers["X-View"] = view
    # Only the message poll negotiates native sender labels. Older APKs
    # rely on the service to add labels to their display copy.
    if participants and method == "GET" and path == "/api/phone":
        headers["X-Room-Participants"] = "1"
    with contextlib.closing(API("127.0.0.1", timeout=6)) as conn:
        conn.request(method, path, body=data, headers=headers)
        result = conn.getresponse()
        body = result.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("room response too large")
        return result.status, result.getheader("Content-Type", "application/octet-stream"), body


class PhoneAPI(BaseHTTPRequestHandler):
    """The APK only sees its own endpoints via adb reverse. No arbitrary URL or ADB commands."""
    def log_message(self, *_):
        pass

    def route(self):
        key = "Bearer " + self.server.token
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), key.encode()):
            return self.send_error(403)
        if not FORWARD[self.command].fullmatch(self.path):
            return self.send_error(404)
        try:
            self.connection.settimeout(10)
            count = int(self.headers.get("Content-Length", 0))
            if self.headers.get("Transfer-Encoding") or not 0 <= count <= MAX_BYTES:
                return self.send_error(413)
            data = self.rfile.read(count) if self.command != "GET" else None
            if data is not None and len(data) != count:
                return self.send_error(400)
            camera = self.server.camera
            if camera and (self.path == "/api/camera.jpg" or self.path.startswith("/api/capture/")):
                if not camera.fresh():
                    return self.send_error(503, "Waiting for room camera")
            status, mime, body = call(self.server.token, self.command, self.path, data,
                                      self.headers.get("Content-Type"), self.headers.get("X-Camera-Source"),
                                      participants=self.headers.get_all("X-Room-Participants") == ["1"])
        except (OSError, ValueError, http.client.HTTPException):
            return self.send_error(502)
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_PUT = do_POST = route


def encoder():
    # Camera2 sees a landscape sensor. The native app restores portrait orientation.
    return ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "mjpeg", "-framerate", "5",
            "-analyzeduration", "0", "-probesize", "32", "-threads", "1", "-i", "pipe:0",
            "-filter_threads", "1", "-vf",
            "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,transpose=cclock,format=yuyv422",
            "-threads", "1", "-f", "v4l2", "/dev/video0"]


class Camera:
    def __init__(self, token):
        self.token = token
        self.last = 0.0
        self.writer = None

    def fresh(self):
        return (self.writer is not None and self.writer.poll() is None
                and time.monotonic() - self.last < 2.5)

    def stream(self):
        # Keep the device configured even if a renderer temporarily goes away.
        dark = subprocess.check_output([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=360x640",
            "-frames:v", "1", "-threads", "1", "-f", "mjpeg", "-"])
        while True:
            with subprocess.Popen(encoder(), stdin=subprocess.PIPE, bufsize=0) as writer:
                self.writer = writer
                while writer.poll() is None:
                    started = time.monotonic()
                    image = dark
                    try:
                        code, mime, body = call(self.token, "GET", "/api/camera.jpg")
                        if code == 200 and body.startswith(b"\xff\xd8") and body.endswith(b"\xff\xd9"):
                            image = body
                    except (OSError, ValueError, http.client.HTTPException):
                        pass
                    try:
                        view = memoryview(image)
                        while view:
                            n = writer.stdin.write(view)
                            if not n:
                                raise BrokenPipeError()
                            view = view[n:]
                    except BrokenPipeError:
                        break
                    self.last = started if image is not dark else 0
                    time.sleep(max(0, 0.2 - (time.monotonic() - started)))
            self.last = 0
            time.sleep(1)


def launch_emulator(mode):
    for path in (os.environ["ANDROID_USER_HOME"], os.environ["ANDROID_AVD_HOME"]):
        pathlib.Path(path).mkdir(exist_ok=True, parents=True)
    avd = pathlib.Path(os.environ["ANDROID_AVD_HOME"])
    if not (avd / "Room.ini").exists():
        subprocess.run(["avdmanager", "create", "avd", "-n", "Room", "-k", AVD,
                        "-d", "pixel_4"], input=b"no\n", timeout=90, check=True)
    # With exclusive_caps=1 v4l2loopback will be visible only once FFmpeg starts writing.
    for _ in range(24):
        check = subprocess.run(["emulator", "-webcam-list"], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=20)
        if b"webcam0" in check.stdout:
            break
        time.sleep(1)
    else:
        raise RuntimeError("RoomCamera not found by emulator. Check V4L2 and FFmpeg logs.")
    if mode == "tcg":
        os.environ["ANDROID_I_WANT_MY_TCG"] = "yes"
    return subprocess.Popen(["emulator", "-avd", "Room", "-port", "5554", "-no-window",
                             "-no-snapshot", "-no-audio", "-no-boot-anim", "-no-metrics",
                             "-gpu", "swiftshader", "-accel", "on" if mode == "kvm" else "off",
                             "-camera-front", "none", "-camera-back", "webcam0",
                             "-memory", "2048", "-cores", "2"])


class Handset:
    def __init__(self, token, mode, serial=None):
        self.token = token
        self.mode = mode
        self.serial = "127.0.0.1:5555" if mode == "redroid" else "emulator-5554"
        self.physical = mode == "physical"
        if mode == "play":
            self.serial = serial or ""
            port = re.fullmatch(r"emulator-([0-9]{4})", self.serial)
            if not port or not 5554 <= int(port[1]) <= 5584 or int(port[1]) % 2:
                raise ValueError("Play mode requires a selected local Android emulator serial")
        elif self.physical:
            self.serial = serial or ""
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", self.serial):
                raise ValueError("Physical mode requires an explicitly selected USB serial")
        self.inventory = []
        self.inventory_job = None
        self.app_identity_inventory = app_identity.Inventory(self.adb)
        self.inventory_generation = 0
        self.frame_sequence = 0
        self.refresh_at = 0.
        self.receipt = self.installing = self.editing = None
        self.pending = False
        self.issuing = None
        self.last_observed_receipt = None
        self.receipt_barrier = None
        self.bridge_instance = uuid.uuid4().hex
        self.last_operation = None
        self.lifecycle = None
        self.raw_worker = None
        # One command at a time, plus independent launcher inventory.
        # PackageManager must not delay an already verified touch.
        self.worker = ThreadPoolExecutor(max_workers=2)

    def adb(self, *args, timeout=10, stdin=None):
        # Never print Android intent contents or shell output containing pairing credentials.
        p = subprocess.run(["adb", "-s", self.serial, *args], input=stdin, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if p.returncode:
            raise RuntimeError("ADB failure during " + args[0])
        return p.stdout

    def ready(self):
        if self.mode == "redroid":
            subprocess.run(["adb", "connect", self.serial], stdout=subprocess.DEVNULL, timeout=10)
        return self.adb("shell", "getprop", "sys.boot_completed").strip() == b"1"

    def connect(self):
        if self.physical or self.mode == "play":
            raise RuntimeError("A host-connected phone requires its own loopback relay")
        self.adb("reverse", "tcp:8765", "tcp:18765")

    def open_room(self):
        if not self.physical:
            self.adb("shell", "input", "keyevent", "KEYCODE_WAKEUP")
            if self.mode != "play":
                self.adb("shell", "wm", "dismiss-keyguard")
            self.adb("shell", "settings", "put", "system", "screen_off_timeout", "2147483647")
        camera = "room" if self.mode in ("redroid", "physical", "play") else "camera2"
        if camera == "camera2":
            self.adb("shell", "pm", "grant", APP, "android.permission.CAMERA")
        # The token was validated on the host. Use stdin to keep it out of process arguments.
        request = f"am start -W -n {APP}/.MainActivity --es token {self.token} --es camera {camera}\n"
        result = self.adb("shell", "sh", stdin=request.encode(), timeout=50)
        if b"Error" in result:
            raise RuntimeError("Android could not launch Room")

    def provision(self):
        self.connect()
        self.adb("shell", "wm", "size", "720x1280")
        self.adb("shell", "wm", "density", "320")
        install = self.adb("install", "-r", "/room.apk", timeout=180)
        if b"Success" not in install:
            raise RuntimeError("APK install failed. Check persistent signing key and APK.")

    def capture(self):
        png = self.adb("exec-out", "screencap", "-p", timeout=12)
        if (not png.startswith(b"\x89PNG\r\n\x1a\n") or not png.endswith(PNG_END)
                or not 24 <= len(png) <= 40_000_000):
            raise RuntimeError("Invalid Android screenshot")
        return png

    def screen(self, png=None, view=None):
        if png is None:
            png = self.capture()
        code = call(self.token, "PUT", "/api/screen.png", png, "image/png", view=view)[0]
        if code // 100 != 2:
            raise OSError(f"Room rejected screen with HTTP {code}")

    def operation_lineage(self):
        return dict(bridgeInstance=self.bridge_instance, lastOperation=self.last_operation,
                    activeOperation=(self.editing or self.installing or self.issuing or (None,))[0])

    def post(self, path, obj):
        if path=='/api/handset':
            obj=dict(obj,afterReceipt=getattr(self,'last_observed_receipt',None),**self.operation_lineage())
            if self.lifecycle:obj.update(sessionId=self.lifecycle.ident,rawTouch=self.raw_worker is not None)
        code, _, data = call(self.token, "POST", path,
                             json.dumps(obj, ensure_ascii=False).encode(), "application/json")
        if path == "/api/ack" and code == 409:
            return {}  # The room was paused or the phone operation expired.
        if code // 100 != 2:
            raise OSError(f"Room rejected handset update with HTTP {code}")
        return json.loads(data)

    def publish_play(self,state,frame):
        """One authenticated observation packet for stream and fallback.
        Protected/unavailable captures carry metadata only. Receipt lineage
        is attached once here; no input is retried on observation failure.
        """
        if self.mode not in ("play","physical") or self.physical != (self.mode=="physical"):
            raise ValueError("Paired capture requires an enrolled handset")
        if state.get("sensitive") or state.get("blocked"):
            frame=b""
        if frame and (not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9") or len(frame)>DISPLAY_LIMIT):
            raise ValueError("Invalid paired Android JPEG")
        state=dict(state,device=self.mode,physical=self.physical,rawTouch=self.raw_worker is not None,
                   afterReceipt=getattr(self,"last_observed_receipt",None),**self.operation_lineage())
        if self.lifecycle:state["sessionId"]=self.lifecycle.ident
        self.frame_sequence+=1
        timing=state.get('captureTiming') or {}
        state.update(frameSequence=self.frame_sequence, capturedAt=timing.get('capturedAt',
                     state.get('capturedAt',time.time())))
        rotation=(state.get('focusWindow') or {}).get('rotation')
        if rotation is not None:state['rotation']=rotation
        meta=json.dumps(state,separators=(",",":"),ensure_ascii=False).encode()
        payload=len(meta).to_bytes(4,"big")+meta+(frame or b"")
        try:
            code,_,data=call(self.token,"POST","/api/handset",payload,"application/x-room-android")
            if code!=200:raise OSError("Room rejected Android snapshot")
            return json.loads(data)
        except (OSError,http.client.HTTPException,ValueError):
            # The response could contain an issued command. Re-pair so the
            # existing recovery ledger can distinguish lost reply from input.
            if self.lifecycle:self.lifecycle.close()
            raise

    def acknowledge(self):
        # If the reply is lost, retry the receipt, never the touch.
        self.pending = True
        self.post("/api/ack", self.receipt)
        if self.receipt.get("retryableBeforeInput"):
            # Server retained this ID; no actual input occurred.
            self.receipt=None
            self.last_operation=None
        else:
            self.begin_receipt_barrier(self.receipt["id"])
        self.pending = False

    def begin_receipt_barrier(self,uid):
        # A repeated receipt or duplicate command cannot create another marker.
        pending=self.receipt_barrier
        if self.last_observed_receipt==uid or (pending and pending["id"]==uid):return
        stream=getattr(self,"capture_stream",None)
        if not stream:
            self.last_observed_receipt=uid
            self.receipt_barrier=None
            return
        self.receipt_barrier=dict(id=uid,after=time.monotonic(),stream=None,job=None)
        self.arm_receipt_barrier(stream)

    def arm_receipt_barrier(self,stream):
        pending=self.receipt_barrier
        if pending and pending["stream"] is not stream:
            pending.update(stream=stream,job=self.worker.submit(stream.synchronize,time.monotonic()))

    def correlate_receipt(self,stream,capture,*,snapshot_started=None):
        pending=self.receipt_barrier
        if not pending:return
        if stream is None:
            # Only a checked snapshot begun after the ACK can replace a
            # retired stream's independent marker.
            if snapshot_started is None or snapshot_started<=pending["after"]:return
        else:
            self.arm_receipt_barrier(stream)
            job=pending["job"]
            if not job or not job.done() or not capture[4]:return
            try:generation=job.result()
            except (EOFError,OSError,RuntimeError,ValueError):return
            if type(generation) is not int or getattr(capture,"sync_generation",0)<generation:return
        self.last_observed_receipt=pending["id"]
        self.receipt_barrier=None

    def confirm_launch(self, package):
        # am start can return success while the launcher, chooser or a login
        # prompt remains on top. Do not dispatch the intent again.
        for attempt in range(4):
            if attempt:
                time.sleep(.3)
            active = handset.focus(self.adb)
            if handset.authentication(active):
                raise handset.Declined("Android requires owner sign-in on the phone")
            if active.partition("/")[0] == package:
                return
        raise handset.Declined("Requested app is not in the foreground. Check the screen.")

    def verify_command(self,cmd,state,component,interaction_validation):
        handset.validate(cmd,state)
        if state.get("focusWindow"):
            if cmd.get("interactionProof"):
                interaction_validation.update(status="rejected",reason="Fresh native window proof not established",
                    selectedView=cmd["interactionProof"].get("observedView"),currentView=state.get("view"))
            handset.verify_window(self.adb,state,component,command=cmd,evidence=interaction_validation)
        elif cmd.get("interactionProof"):
            raise handset.Declined("Focused Android window unavailable for visual interaction proof")
        elif component != handset.focus(self.adb):
            raise handset.Declined("Android foreground changed")

    def streaming_receipt(self,cmd,state,component):
        # Validate the actual paired window and issue the one admitted input
        # independently of the public frame publisher.
        uid=cmd["id"];target=cmd.get("target");validation={};evidence={};started=False
        begin=time.monotonic();validated=None;refresh=False
        try:
            self.verify_command(cmd,state,component,validation)
            if target in ("tap","hold","swipe") and "input" in cmd:
                points=[list(map(int,handset.position(cmd["input"],suffix,state)))
                        for suffix in (("", "2") if target=="swipe" else ("",))]
                evidence.update(touchPixels=points,displaySize=[state["width"],state["height"]])
            validated=time.monotonic()
            if target=="install":
                package=cmd["input"].get("package")
                if self.physical or not catalog or package not in state["catalog"]:
                    raise handset.Declined("Not in the phone catalog")
                started=True
                if catalog.install(package,self.adb) is False:raise handset.Declined("Install declined")
                refresh=True
            else:
                started=True
                result=self.perform_input(cmd,state)
                if isinstance(result,dict):
                    if result.get("editorVerified") is True:
                        evidence.update({k:result[k] for k in
                            ("editorVerified","editorId","editorOperationId","editorTextDigest")})
                elif result:self.confirm_launch(result)
                refresh=state.get("package")==handset.PLAY or result==handset.PLAY
            receipt=dict(id=uid,ok=True,**evidence)
        except handset.Uncertain as error:
            receipt=dict(id=uid,ok=False,uncertain=True,error=str(error),**evidence)
        except handset.Declined as error:
            receipt=dict(id=uid,ok=False,inputStarted=started,error=str(error),**evidence)
            if started and target not in ("type","replace"):receipt["uncertain"]=True
        except (OSError,RuntimeError,subprocess.TimeoutExpired):
            receipt=dict(id=uid,ok=False,inputStarted=started,retryableBeforeInput=not started,
                         uncertain=started,transportInterrupted=True,error="Android input transport interrupted",**evidence)
        except (TypeError,KeyError,ValueError):
            receipt=dict(id=uid,ok=False,inputStarted=started,error="Android input failed. Check the screen.",**evidence)
        if validation:receipt["interactionValidation"]=validation
        end=time.monotonic()
        # Only operation timing metadata; never typed strings, URLs or pixels.
        print("Android input timing "+json.dumps(dict(id=uid,target=target,ok=receipt["ok"],
            started=started,validationSeconds=(validated or end)-begin,nativeSeconds=end-validated if validated else 0,
            totalSeconds=end-begin),separators=(",",":")),flush=True)
        return dict(receipt=receipt,refresh=refresh)

    def dispatch(self, cmd, state, component, *, streaming=False):
        # Older resident revisions may emit an unsolicited foreground return.
        if cmd.get("action") == "return":
            return
        uid = cmd["id"]
        self.last_operation = uid
        if self.receipt and uid == self.receipt["id"]:
            self.acknowledge()
            return
        if getattr(self,"issuing",None):
            if uid != self.issuing[0]:
                self.receipt=dict(id=uid,ok=False,inputStarted=False,error="An Android action is in progress")
                self.acknowledge()
            return
        if getattr(self,"editing",None):
            if uid != self.editing[0]:
                self.receipt=dict(id=uid,ok=False,error="An actual editor write is still awaiting its result")
                self.acknowledge()
            return
        if self.installing:
            if uid != self.installing[0]:
                self.receipt=dict(id=uid, ok=False, error="Another Android installation is still running")
                self.acknowledge()
            return
        if streaming and self.mode in ("play","physical") and getattr(self,"capture_stream",None):
            self.issuing=(uid,self.worker.submit(self.streaming_receipt,cmd,state,component),{})
            return
        input_started=False
        interaction_validation={}
        try:
            self.verify_command(cmd,state,component,interaction_validation)
            if cmd.get("target") == "install":
                package = cmd["input"].get("package")
                if self.physical or not catalog or package not in state["catalog"]:
                    raise handset.Declined("Not in the phone catalog")
                input_started=True
                self.installing = (uid, self.worker.submit(catalog.install, package, self.adb))
                return
            if (self.mode in ("play","physical") and cmd.get("target") in ("type","replace")
                    and state.get("package")!=APP and getattr(self,"capture_stream",None)):
                self.editing=(uid,self.worker.submit(handset.perform,self.adb,cmd,state))
                return
            target=cmd.get("target")
            evidence={}
            if interaction_validation:evidence["interactionValidation"]=interaction_validation
            if self.mode in ("play","physical") and target in ("tap","hold","swipe") and "input" in cmd:
                # Use the same inclusive pixel translation as the shell argv.
                points=[list(map(int,handset.position(cmd["input"],suffix,state)))
                        for suffix in (("", "2") if target=="swipe" else ("",))]
                evidence.update(touchPixels=points,displaySize=[state['width'],state['height']])
            # Both am start -W and InputManager's wait-for-finish can block
            # while Android draws a chooser or an ANR dialog. Keep polling.
            intent=target in ("open","browse","store","compose")
            gesture=target in ("tap","swipe","hold") or target in handset.KEYS
            if (self.mode in ("play","physical") and getattr(self,"capture_stream",None)
                    and (intent or streaming and gesture)):
                self.issuing=(uid,self.worker.submit(self.issue_input,cmd,state),evidence)
                return
            input_started=True
            expected = self.perform_input(cmd, state)
            if expected:
                self.confirm_launch(expected)
            if state["package"] == handset.PLAY or expected == handset.PLAY:
                self.refresh_at = 0
            self.receipt = dict(id=uid, ok=True, **evidence)
        except handset.Uncertain as exc:
            self.receipt = dict(id=uid, ok=False, uncertain=True, error=str(exc))
        except handset.Declined as exc:
            self.receipt = dict(id=uid, ok=False, inputStarted=input_started, error=str(exc))
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            self.receipt=dict(id=uid,ok=False,inputStarted=input_started,
                              retryableBeforeInput=not input_started,uncertain=input_started,transportInterrupted=True,
                              error="Android input transport interrupted")
        except (TypeError, KeyError, ValueError):
            self.receipt = dict(id=uid, ok=False, inputStarted=input_started, error="Android input failed. Check the screen.")
        if interaction_validation:self.receipt["interactionValidation"]=interaction_validation
        self.acknowledge()

    def owner_gesture(self,g,state,component,capture):
        # No arbitrary keys, text or shell fragments. Never route to model tasks.
        if (self.physical or self.mode!="play" or not state["sensitive"] or not component
                or g.get("view")!=state["view"] or g.get("target") not in ("tap","swipe","hold")
                or self.locked()):
            raise handset.Declined("Android screen changed")
        if state.get("focusWindow"):
            handset.verify_window(self.adb,state,component)
        elif handset.focus(self.adb)!=component:
            raise handset.Declined("Android screen changed")
        dims=dict(width=capture[1],height=capture[2])
        start=handset.position(g["input"],"",dims)
        if g["target"]=="tap":
            self.adb("shell","input","tap",*start)
        else:
            swipe=g["target"]=="swipe"
            end=handset.position(g["input"],"2",dims) if swipe else start
            self.adb("shell","input","swipe",*start,*end,"350" if swipe else "850")

    def perform_input(self, cmd, state):
        if (cmd.get('target') == 'open' and (cmd.get('input') or {}).get('package') == APP
                and APP in state['apps']):
            self.open_room()
            return APP
        return handset.perform(self.adb, cmd, state)

    def issue_input(self,cmd,state):
        expected=self.perform_input(cmd,state)
        if expected:self.confirm_launch(expected)
        return expected or state.get("package")

    def poll(self):
        # Only the bridge sees these endpoints. No new APK permissions or
        # untrusted arguments are needed to interact with another app.
        if self.pending:
            self.acknowledge()
        if self.issuing and self.issuing[1].done():
            uid,job,evidence=self.issuing
            try:
                result=job.result()
                if isinstance(result,dict) and "receipt" in result:
                    self.receipt=result["receipt"]
                    if result.get("refresh"):self.refresh_at=0
                else:
                    if result==handset.PLAY:self.refresh_at=0
                    self.receipt=dict(id=uid,ok=True,**evidence)
            except handset.Declined as exc:
                self.receipt=dict(id=uid,ok=False,uncertain=True,error=str(exc),**evidence)
            except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired):
                self.receipt=dict(id=uid,ok=False,uncertain=True,transportInterrupted=True,error="Android action response lost",**evidence)
            self.issuing=None
            self.acknowledge()
        if getattr(self,"editing",None) and self.editing[1].done():
            uid,job=self.editing
            try:
                verification=job.result()
                self.receipt=dict(id=uid,ok=True)
                if isinstance(verification,dict) and verification.get("editorVerified") is True:
                    self.receipt.update({k:verification[k] for k in
                        ("editorVerified","editorId","editorOperationId","editorTextDigest")})
            except handset.Uncertain as exc:
                self.receipt=dict(id=uid,ok=False,uncertain=True,error=str(exc))
            except handset.Declined as exc:
                self.receipt=dict(id=uid,ok=False,error=str(exc))
            except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired):
                self.receipt=dict(id=uid,ok=False,uncertain=True,transportInterrupted=True,error="Editor transport interrupted; outcome unknown")
            self.editing=None
            self.acknowledge()
        if self.installing and self.installing[1].done():
            uid, job = self.installing
            try:
                if job.result() is False:
                    raise ValueError("Install declined")
                self.receipt = dict(id=uid, ok=True)
            except Exception:
                self.receipt = dict(id=uid, ok=False, error="Android download or install failed")
            self.installing = None
            self.refresh_at = 0
            self.acknowledge()
        stream=getattr(self,"capture_stream",None)
        if self.inventory_job and self.inventory_job.done():
            try:
                self.inventory=self.inventory_job.result()
                self.inventory_generation+=1
            except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired):
                self.refresh_at=time.monotonic()+3
            self.inventory_job=None
        if time.monotonic() >= self.refresh_at and not self.inventory_job:
            if stream:
                self.inventory_job=self.worker.submit(handset.packages,self.adb)
            else:
                self.inventory = handset.packages(self.adb)
                self.inventory_generation+=1
            # A store tap starts a download. Observe the installed launcher
            # independently instead of reporting the tap as an installation.
            self.refresh_at = time.monotonic() + 20
        if stream:
            try:
                capture=stream.take()
            except EOFError:
                # A warmed stream may fail long after its launch cooldown.
                # Retire it first, establish a new recovery window measured
                # from this failure, then actually use the snapshot path.
                self.capture_stream=None
                self.capture_fallback_pending=True
                try:
                    stream.close()
                finally:
                    self.capture_retry_at=time.monotonic()+15
                print("Persistent capture stopped; checked snapshot recovery before stream retry",flush=True)
                return self.poll_snapshot()
            component=capture[0]
            state=handset.observation(self.adb,component,None,capture=capture)
            frame=b"" if state['sensitive'] else capture[4]
            state.update(apps=self.inventory,physical=self.physical,device=self.mode,internet=os.getenv("ROOM_INTERNET")=="1",
                         canCompose=not self.physical and not state["sensitive"] and any(p in self.inventory for p in handset.TIKTOK),
                         catalog=catalog.apps() if catalog and not self.physical else [])
            self.app_identity_inventory.update(state,self.inventory,self.inventory_generation)
            if state["package"]==handset.PLAY:self.refresh_at=min(self.refresh_at,time.monotonic()+3)
            self.correlate_receipt(stream,capture)
            reply=self.publish_play(state,frame)
            cmd=reply.get("command")
            ticket=reply.get("ownerPreview")
            if (ticket and not cmd and state["sensitive"] and capture[4]
                    and state.get("blocked") in ("authentication","private")):
                gesture=reply.get("ownerTouch")
                if gesture:
                    try:self.owner_gesture(gesture,state,component,capture)
                    except handset.Declined:pass
                    finally:self.after_input=time.monotonic()+.08
                else:
                    call(self.token,"POST","/api/owner-preview",capture[4],"image/jpeg",view=ticket)
            if cmd:self.dispatch(cmd,state,component,streaming=True)
            return
        return self.poll_snapshot()

    def poll_snapshot(self):
        component = handset.focus(self.adb)
        if component.startswith(handset.PLAY + "/"):self.refresh_at=min(self.refresh_at,time.monotonic()+3)
        started=time.time();started_mono=time.monotonic()
        png = self.capture() if component and not handset.authentication(component) else None
        state = handset.observation(self.adb, component, png)
        if handset.focus(self.adb) != component:
            return
        state.update(apps=self.inventory, physical=self.physical, device=self.mode,
                     canCompose=(self.mode == "play" and not self.physical and not state["sensitive"]
                                 and any(p in self.inventory for p in handset.TIKTOK)),
                     internet=os.getenv("ROOM_INTERNET") == "1",
                     catalog=catalog.apps() if catalog and not self.physical else [])
        self.app_identity_inventory.update(state,self.inventory,self.inventory_generation)
        frame=None
        paired=self.mode in ("play","physical")
        if not state["sensitive"] and not state.get("blocked"):
            frame=snapshot_jpeg(png) if paired else display_frame(png)
            if frame is not None:
                if not paired:self.screen(frame,state["view"])
            else:
                # Preserve the actual accessible controls, but do not attach
                # an earlier screenshot to nodes-only observation.
                state["view"]=hashlib.sha256(("nodes/"+state["view"]).encode()).hexdigest()
        if paired:
            state.update(capturedAt=started,captureSource="checked-snapshot")
            if frame is not None:self.correlate_receipt(None,None,snapshot_started=started_mono)
            cmd=self.publish_play(state,frame).get("command")
        else:
            cmd=self.post("/api/handset",state).get("command")
        if frame is not None and getattr(self,"capture_fallback_pending",False):
            self.capture_fallback_pending=False
            print("Checked snapshot restored after persistent capture loss",flush=True)
        if cmd:
            self.dispatch(cmd, state, component)


def main():
    token = pathlib.Path("/bridge/token").read_text().strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,512}", token):
        sys.exit("Invalid pairing token")
    mode = os.environ["ROOM_ANDROID"]
    if mode in ("physical", "play"):
        sys.exit("Use the host launcher with an explicitly selected phone")
    device = Handset(token, mode)
    lifecycle=HandsetSession(token,mode)
    device.lifecycle=lifecycle
    camera = emu = None
    if mode not in ("redroid", "physical"):
        camera = Camera(token)
        video = threading.Thread(target=camera.stream, daemon=True)
        video.start()
        emu = launch_emulator(mode)
    endpoint = ThreadingHTTPServer(("127.0.0.1", 18765), PhoneAPI)
    endpoint.token, endpoint.camera = token, camera
    threading.Thread(target=endpoint.serve_forever, daemon=True).start()
    print("Waiting for Android to boot")
    installed = connected = False
    check_at = warning_at = 0
    disconnected_at = time.monotonic()
    while True:
        if not connected and time.monotonic() - disconnected_at > (1200 if mode == "tcg" else 180):
            sys.exit("Android boot or connection timed out. Restarting with the existing data volume.")
        if emu and (emu.poll() is not None or not video.is_alive()):
            sys.exit("Emulator or virtual camera process stopped")
        try:
            if not connected:
                if not device.ready():
                    time.sleep(2)
                    continue
                if installed:
                    device.connect()
                else:
                    device.provision()
                    installed = True
                connected = True
                print("Android booted, native app installed, ADB reverse established")
            if time.monotonic() >= check_at:
                if b"tcp:8765 tcp:18765" not in device.adb("reverse", "--list"):
                    device.connect()
                check_at = time.monotonic() + 15
            lifecycle.ensure()
            device.poll()
            time.sleep(.5)
        except (RuntimeError, subprocess.TimeoutExpired, OSError, http.client.HTTPException) as problem:
            lifecycle.close()
            if isinstance(problem, (RuntimeError, subprocess.TimeoutExpired)):
                if connected:
                    disconnected_at = time.monotonic()
                connected = False
            if time.monotonic() >= warning_at:
                print("Retrying:", str(problem) if isinstance(problem, (RuntimeError, OSError))
                      else type(problem).__name__)
                warning_at = time.monotonic() + 15
            time.sleep(2)


if __name__ == "__main__":
    main()
