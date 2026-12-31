"""Local Play AVD only. Keep a single fresh image/hierarchy pair, never a FIFO."""
import base64
import contextlib
import uuid
from xml.etree import ElementTree as ET
import hashlib
import re
from pathlib import Path
import struct
import subprocess
import tempfile
import threading
import time

import handset

HERE=Path(__file__).resolve().parent
REMOTE="/data/local/tmp/BiomeRoomCapture.jar"


def build(sdk, directory):
    src=HERE/"RoomCapture.java"
    d8=Path(sdk)/"build-tools/35.0.0/d8"
    if not d8.is_file():d8=Path(sdk)/"cmdline-tools/latest/bin/d8"
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    tag=hashlib.sha256(src.read_bytes()).hexdigest()[:20]
    jar=directory/("capture-"+tag+".jar")
    if not jar.exists():
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            subprocess.run(["javac","--release","11","-d",tmp,str(src)],timeout=30,check=True)
            out=Path(tmp)/"capture.jar"
            subprocess.run([str(d8),"--min-api","33","--output",str(out),str(Path(tmp)/"RoomCapture.class")],
                           timeout=45,check=True)
            out.replace(jar)
    return jar


class Frame(tuple):
    """Keep the legacy tuple interface for the bridge and editor consumers."""
    timing=None
    state=None
    reason=None
    sync_generation=0


def _read(stream,size):
    data=stream.read(size)
    if len(data)==size:return data
    # An unbuffered pipe/socket may fragment the length, XML or JPEG.
    data=bytearray(data)
    while len(data)<size:
        chunk=stream.read(size-len(data))
        if not chunk:
            if size==8 and not data:raise EOFError
            raise ValueError("Incomplete Android packet")
        data.extend(chunk)
    return bytes(data)


def empty(state,reason):
    data=Frame(("",0,0,b"",b""))
    data.state=state
    data.reason=reason
    return data


def packet(stream):
    head=_read(stream,8)
    m,n=struct.unpack(">II",head)
    if 0<m<=128 and n==0:
        receipt=_read(stream,m).decode("ascii")
        if re.fullmatch(r"@sync [a-f0-9]{32}",receipt):
            return ("@sync",0,0,receipt.encode(),b"")
        if receipt=="@work accessibility":
            return ("@work",0,0,receipt.encode(),b"")
        if re.fullmatch(r"@state (?:locked keyguard|transition (?:display|focus|accessibility)|unavailable (?:worker|screenshot))",receipt):
            _,state,reason=receipt.split()
            return empty(state,reason)
        if not re.fullmatch(r"@edit [a-f0-9]{32} (?:ok|rejected)",receipt):
            raise ValueError("Invalid edit receipt")
        return ("@edit",0,0,receipt.encode(),b"")
    if m>4000000 or n>4500000 or bool(m)!=bool(n):raise ValueError("Invalid capture lengths")
    if not m:return empty("unavailable","empty")
    meta,frame=_read(stream,m),_read(stream,n)
    if len(meta)!=m or len(frame)!=n or not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
        raise ValueError("Incomplete Android frame")
    component,size,tree=meta.split(b"\n",2)
    width,height=map(int,size.split())
    if not 0<width<=16384 or not 0<height<=16384:raise ValueError("Invalid dimensions")
    return Frame((component.decode(),width,height,tree,frame))


class StreamClock:
    """Map the guest monotonic timeline into host time without trusting wall-clock sync.

    The minimum observed offset includes irreducible pipe latency. transportMs
    measures excess queuing above this floor; capturedAt is a host estimate.
    A native marker, not a clock comparison, establishes post-input ordering.
    """
    offset=None
    sequence=0
    header=re.compile(rb'^<hierarchy capture-seq="(\d{1,19})" guest-ms="(\d{1,19})" shot-ns="(\d{1,19})" captured-ns="(\d{1,19})" ready-ns="(\d{1,19})"')

    def observe(self,data,now,wall):
        match=self.header.match(data[3])
        if not match:
            if data[3].startswith(b'<hierarchy capture-seq='):raise ValueError("Invalid Android frame clock")
            return
        sequence,guest,shot,captured,ready=map(int,match.groups())
        if not shot<=captured<=ready or sequence<=self.sequence:
            raise ValueError("Disordered Android frame")
        self.sequence=sequence
        delta=now-ready/1e9
        self.offset=delta if self.offset is None else min(self.offset,delta)
        transport=delta-self.offset
        data.timing=dict(sequence=sequence,guestAt=guest/1000,receivedAt=wall,
                         capturedAt=wall-(ready-shot)/1e9-transport,
                         captureMs=(ready-shot)/1e6,screenshotMs=(captured-shot)/1e6,
                         transportMs=round(transport*1000,3))


class Capture:
    def __init__(self,phone,jar):
        if phone.mode not in ("play","physical") or (phone.physical != (phone.mode=="physical")):raise ValueError("Enrolled Android handset required")
        if phone.physical:phone.check_usb()
        phone.adb("shell","rm","-f",REMOTE)
        phone.adb("push",str(jar),REMOTE)
        phone.adb("shell","chmod","444",REMOTE)
        command="CLASSPATH=/system/framework/android.test.runner.jar:/system/framework/uiautomator.jar:"+REMOTE
        # Shell v2 separates stderr from the binary frame stream. Wait briefly
        # for a timed-out snapshot dump to release Android's automation service.
        for _ in range(8):
            if b"uiautomator" not in phone.adb("shell","ps","-A","-o","NAME",timeout=3).split():
                break
            time.sleep(.25)
        self.proc=subprocess.Popen(["adb","-s",phone.serial,"shell","-T",
            command+" exec app_process /system/bin RoomCapture"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=None)
        self.lock=threading.Condition()
        self.writer=threading.Lock()
        self.clock=StreamClock()
        self.sync_after=0
        self.sync_id=None
        self.sync_generation=self.completed_sync=0
        self.superseded=0
        self.latest=None
        self.editor_latest=None
        self.receipts={}
        self.dead=False
        self.started=time.monotonic()
        self.last_frame=None
        self.last_packet=None
        self.native_read_at=None
        self.failure="worker exited"
        self.thread=threading.Thread(target=self.read,daemon=True)
        self.thread.start()

    def read(self):
        try:
            while True:
                data=packet(self.proc.stdout)
                with self.lock:
                    self.last_packet=time.monotonic()
                    if data[0]=="@work":
                        # Actual in-progress status, not a new observation.
                        # Do not consume or revoke a recent valid paired
                        # frame merely because its replacement is working.
                        self.native_read_at=self.last_packet
                        self.lock.notify_all()
                        continue
                    if data[0]=="@edit":
                        _,ident,status=data[3].decode().split()
                        self.receipts[ident]=(status,time.monotonic())
                        self.lock.notify_all()
                        continue
                    if data[0]=="@sync":
                        if data[3].decode().split()[1]==self.sync_id:
                            self.sync_id=None
                            self.completed_sync=self.sync_generation
                            self.lock.notify_all()
                        continue
                    now=time.monotonic()
                    self.native_read_at=None
                    # Every packet following an acknowledged native marker is
                    # independently identifiable. The marker never consumes
                    # or invalidates the public publisher's current slot.
                    data.sync_generation=self.completed_sync
                    if self.latest and self.latest[1][4]:
                        self.superseded+=1
                    if data[4]:
                        self.clock.observe(data,now,time.time())
                        if data.timing is not None:
                            data.timing["superseded"]=self.superseded
                        self.last_frame=now
                    if data.state=="locked":
                        # Android is deliberately withholding pixels. Repeated
                        # service restarts cannot help until the user unlocks.
                        self.last_frame=now
                    self.latest=(now,data)
                    self.editor_latest=(now,data)
                    self.lock.notify_all()
        except (OSError,EOFError,ValueError) as exc:
            self.failure=type(exc).__name__
        finally:
            with self.lock:
                self.dead=True
                self.lock.notify_all()

    def synchronize(self,after):
        # Do not hold the reader condition across a potentially blocking
        # stdin flush. Edit writes share only this separate writer lock.
        with self.lock:
            if after<=self.sync_after:return self.sync_generation
        with self.writer:
            with self.lock:
                if after<=self.sync_after:return self.sync_generation
                if self.dead:raise EOFError("Android capture disconnected")
                self.sync_after=after
                self.sync_started=time.monotonic()
                self.sync_generation+=1
                generation=self.sync_generation
                self.sync_id=ident=uuid.uuid4().hex
            try:
                self.proc.stdin.write(f"sync {ident}\n".encode())
                self.proc.stdin.flush()
            except (ValueError,OSError) as exc:
                raise EOFError("Android capture synchronization failed") from exc
            return generation

    def verify_frame(self,after):
        """Non-consuming proof after a native stream marker and a real pair.

        The platform's accessibility query already owns a five-second
        progress window; a transient focus heartbeat cannot complete verification.
        Retain the existing cold-capture recovery horizon, without treating
        an empty transition packet or stale JPEG as a new focused observation.
        """
        generation=self.synchronize(after)
        with self.lock:
            deadline=time.monotonic()+15
            while not self.dead:
                now=time.monotonic()
                if self.editor_latest and self.editor_latest[0]>after:
                    packet=self.editor_latest[1]
                    if getattr(packet,"sync_generation",0)>=generation:
                        if packet[4] or getattr(packet,"state",None)=="locked":
                            return packet
                remaining=deadline-now
                # Native read progress/transition packets can span multiple
                # 5s accessibility queries. No packet for the ordinary warm
                # capture interval is a real transport failure.
                last=max(after,self.last_packet or after)
                if remaining<=0 or now-last>=3:break
                self.lock.wait(min(remaining,max(.01,3-(now-last))))
            raise EOFError("Fresh Android input proof unavailable")

    def take(self,after=0):
        # Only publication consumes this slot. A proof on another thread is
        # not a reason to stop publishing real, unmodified paired frames.
        generation=self.synchronize(after) if after else 0
        with self.lock:
            lower=max(after,time.monotonic()-.35)
            packet_at_start=getattr(self,"last_packet",None)
            ready=self.lock.wait_for(
                lambda:self.dead or (self.latest and self.latest[0]>lower and
                    (not after or getattr(self.latest[1],"sync_generation",0)>=generation)),timeout=3)
            now=time.monotonic()
            age=now-(self.started if self.last_frame is None else self.last_frame)
            # Invalidate the old view promptly. Allow a cold Android process to
            # finish connecting without launching a competing UIAutomator dump.
            # A verified focus transition can span Android's ANR timeout
            # and system UI launch. Preserve the functioning stream through
            # that period without extending the lifetime of any pixels.
            changing=ready and self.latest and getattr(self.latest[1],"state",None)=="transition"
            # A live native accessibility read emits a real transition
            # heartbeat until the documented interaction deadline or its
            # next measured tree progress. Replacing that live attempt at
            # the ordinary no-frame age would lose genuine work. Other
            # empty/stalled capture states retain existing recovery.
            native_at=getattr(self,"native_read_at",None)
            native_read=bool(native_at is not None and 0<=now-native_at<3 and not ready)
            limit=15 if self.last_frame is None or changing else 9
            if self.dead or (age>=limit and not native_read):
                reason=self.failure if self.dead else ("empty packets" if ready else "no packets")
                print(f"Play capture reset: {reason}, {age:.1f}s without a frame",flush=True)
                raise EOFError("Android capture unavailable")
            if not ready:
                if self.last_frame is not None and packet_at_start is not None and getattr(self,"last_packet",None)==packet_at_start:
                    print(f"Warm capture stalled: no packet in existing native read interval ({now-self.last_packet:.1f}s)",flush=True)
                    raise EOFError("Android capture packet stream stalled")
                if after and getattr(self,"sync_id",None) and now-self.sync_started>=limit:
                    raise EOFError("Android input synchronization interrupted")
                if native_read:return empty("transition","accessibility")
                return empty("unavailable","timeout")
            _,data=self.latest
            self.latest=None
            return data

    def editor_frame(self,after,deadline=None):
        with self.lock:
            ready=self.lock.wait_for(lambda:self.dead or
                (self.editor_latest is not None and self.editor_latest[0]>after),
                timeout=None if deadline is None else max(0,deadline-time.monotonic()))
            if not ready:raise EOFError("Editor observation timed out")
            if self.dead:raise EOFError("Editor capture disconnected")
            stamp,data=self.editor_latest
            return stamp,data

    def selection(self,component):
        data=self.verify_frame(time.monotonic()+.08)
        if data[0]!=component:raise handset.Declined("Editor changed")
        return data[3]

    @staticmethod
    def editor_details(data,component):
        if data[0]!=component or not data[4]:
            raise handset.Declined("Editor changed")
        rows,private=handset.hierarchy(data[3],data[1],data[2])
        fields=[n for n in rows if n["editable"] and n["focused"]]
        if private or len(fields)!=1 or fields[0].get("editorState")=="unknown":
            raise handset.Declined("Editor is private or unverified")
        raw=[n.attrib for n in ET.fromstring(data[3]).iter("node")
             if n.get("editable")=="true" and n.get("focused")=="true"
             and n.get("enabled")!="false" and n.get("visible-to-user")!="false"]
        if len(raw)!=1 or raw[0].get("showing-hint") not in ("true","false"):
            raise handset.Declined("Editor raw value unavailable")
        value="" if raw[0]["showing-hint"]=="true" else raw[0].get("text","")
        identity=tuple(raw[0].get(key,"") for key in ("package","class","resource-id"))
        return fields[0],value,identity

    @staticmethod
    def editor(data,component):
        field,value,_=Capture.editor_details(data,component)
        return field,value

    @staticmethod
    def same_editor(original,identity,new,new_identity):
        if identity!=new_identity:return False
        if original.get("editorId"):
            return original["editorId"]==new.get("editorId")
        # The field can grow or move as text wraps. Overlapping physical
        # regions plus the native resource/class identify the same editor.
        a,b,c,d=original["bounds"]
        e,f,g,h=new["bounds"]
        return max(a,e)<min(c,g) and max(b,f)<min(d,h)

    def edit_text(self,component,field,text,replace,*,operation_id=None):
        deadline=time.monotonic()+5 if operation_id is not None else None
        stamp,data=self.editor_frame(time.monotonic(),deadline)
        actual,before,identity=self.editor_details(data,component)
        if operation_id is not None:
            keys=("editorId","inputType","multiline","maxTextLength","editorState","showingHint","textUnits","label","hint")
            if any(actual.get(k)!=field.get(k) for k in keys):
                raise handset.Declined("Editor changed before text entry")
            field=actual
        elif actual!=field:
            raise handset.Declined("Editor changed before text entry")
        expected=text if replace else before+text
        if operation_id is not None and (not field.get("editorId") or expected==before):
            raise handset.Declined("Bound editor identity or original value changed")
        if expected==before:return
        ident=uuid.uuid4().hex
        encode=lambda x:base64.b64encode(x.encode()).decode()
        x,y=handset.position(field,"",dict(width=data[1],height=data[2]))
        parts=["edit",ident,"0",encode(component),x,y,encode(before),encode(expected)]
        if operation_id is not None:
            parts.extend((field["editorId"],hashlib.sha256(operation_id.encode()).hexdigest()))
        line=" ".join(parts)+"\n"
        with getattr(self,"writer",self.lock):
            try:
                self.proc.stdin.write(line.encode());self.proc.stdin.flush()
            except (OSError,ValueError) as error:
                raise handset.Uncertain("Editor transport disconnected during write; outcome unknown") from error
        # Ordinary bridge polling continues. A receipt clock does not decide
        # the effect: compare successive actual editor observations.
        try:
            while True:
                if deadline is not None and time.monotonic()>=deadline:
                    raise handset.Uncertain("Bound field readback was not confirmed")
                stamp,fresh=self.editor_frame(stamp,deadline)
                if getattr(fresh,"state",None)=="locked":
                    raise handset.Uncertain("Android locked before editor outcome was observed")
                if not fresh[4]:continue # No observation; capture liveness handles an actual transport failure.
                try:new,value,new_identity=self.editor_details(fresh,component)
                except handset.Declined as error:
                    raise handset.Uncertain("Editor changed before write outcome was observed") from error
                if not self.same_editor(actual,identity,new,new_identity):
                    raise handset.Uncertain("Different editor observed; original write outcome unknown")
                with self.lock:
                    receipt=self.receipts.get(ident)
                # Native capture emits a receipt before its next observation.
                # A frame received before that receipt cannot prove no effect.
                completed=receipt if receipt and stamp>receipt[1] else None
                if value==expected:
                    if operation_id is None:return
                    if not completed or completed[0]!="ok":
                        raise handset.Uncertain("Exact value observed without a matching accepted native edit")
                    return dict(editorVerified=True,editorId=new["editorId"],editorOperationId=operation_id,
                                editorTextDigest=hashlib.sha256(value.encode()).hexdigest())
                if completed:
                    if value==before:
                        if completed[0]=="rejected":
                            raise handset.Declined("Android rejected the write; observed original text unchanged")
                        if operation_id is not None:
                            # Android 35 can return a cached accessibility tree after
                            # acknowledging SET_TEXT. Only observe subsequent frames.
                            # No second write, even if the final outcome is unknown.
                            continue
                        raise handset.Declined("Android completed the write; observed original text unchanged")
                    raise handset.Declined("Android editor changed but did not contain the exact requested text")
                if value!=before:
                    raise handset.Uncertain("Editor changed before the write result was established")
        except EOFError as error:
            raise handset.Uncertain("Editor capture disconnected; write outcome unknown") from error
        finally:
            with self.lock:self.receipts.pop(ident,None)

    def close(self):
        self.proc.kill()
        self.proc.wait(timeout=4)
        self.thread.join(2)
        self.proc.stdout.close()
        if self.proc.stdin:self.proc.stdin.close()


@contextlib.contextmanager
def session(phone,a):
    phone.capture_stream=None
    phone.capture_retry_at=0.0
    phone.capture_fallback_pending=False

    def ensure_stream():
        if phone.capture_stream is not None or time.monotonic()<phone.capture_retry_at:
            return
        try:
            jar=build(a.sdk,a.root/"capture")
            phone.capture_stream=Capture(phone,jar)
            print("Persistent Play capture started",flush=True)
        except (ValueError,RuntimeError,subprocess.SubprocessError,OSError) as error:
            print("Play capture fallback",type(error).__name__,flush=True)
        finally:
            # Failed starts must leave time for the checked snapshot path.
            # A warm stream failure sets a fresh deadline in Handset.poll,
            # rather than reusing this timestamp from an earlier launch.
            phone.capture_retry_at=time.monotonic()+15

    try:
        ensure_stream()
        yield ensure_stream
    finally:
        if phone.capture_stream:phone.capture_stream.close()
        phone.capture_stream=None
