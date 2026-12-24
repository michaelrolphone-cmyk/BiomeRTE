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
    d8=Path(sdk)/"cmdline-tools/latest/bin/d8"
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


def packet(stream):
    head=stream.read(8)
    if len(head)!=8:raise EOFError
    m,n=struct.unpack(">II",head)
    if 0<m<=128 and n==0:
        receipt=stream.read(m).decode("ascii")
        if not re.fullmatch(r"@edit [a-f0-9]{32} (?:ok|rejected)",receipt):
            raise ValueError("Invalid edit receipt")
        return ("@edit",0,0,receipt.encode(),b"")
    if m>4000000 or n>4500000 or bool(m)!=bool(n):raise ValueError("Invalid capture lengths")
    if not m:return ("",0,0,b"",b"")
    meta,frame=stream.read(m),stream.read(n)
    if len(meta)!=m or len(frame)!=n or not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
        raise ValueError("Incomplete Android frame")
    component,size,tree=meta.split(b"\n",2)
    width,height=map(int,size.split())
    if not 0<width<=16384 or not 0<height<=16384:raise ValueError("Invalid dimensions")
    return component.decode(),width,height,tree,frame


class Capture:
    def __init__(self,phone,jar):
        if phone.physical or phone.mode!="play":raise ValueError("Play emulator required")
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
            command+" exec app_process /system/bin RoomCapture"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        self.lock=threading.Condition()
        self.latest=None
        self.editor_latest=None
        self.receipts={}
        self.dead=False
        self.started=time.monotonic()
        self.last_frame=None
        self.failure="worker exited"
        self.thread=threading.Thread(target=self.read,daemon=True)
        self.thread.start()

    def read(self):
        try:
            while True:
                data=packet(self.proc.stdout)
                with self.lock:
                    if data[0]=="@edit":
                        _,ident,status=data[3].decode().split()
                        self.receipts[ident]=(status,time.monotonic())
                        self.lock.notify_all()
                        continue
                    now=time.monotonic()
                    if data[4]:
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

    def take(self,after=0):
        with self.lock:
            lower=max(after,time.monotonic()-.35)
            ready=self.lock.wait_for(
                lambda:self.dead or self.latest and self.latest[0]>lower,timeout=3)
            now=time.monotonic()
            age=now-(self.started if self.last_frame is None else self.last_frame)
            # Invalidate the old view promptly. Allow a cold Android process to
            # finish connecting without launching a competing UIAutomator dump.
            limit=15 if self.last_frame is None else 9
            if self.dead or age>=limit:
                reason=self.failure if self.dead else ("empty packets" if ready else "no packets")
                print(f"Play capture reset: {reason}, {age:.1f}s without a frame",flush=True)
                raise EOFError("Android capture unavailable")
            if not ready:
                return ("",0,0,b"",b"")
            _,data=self.latest
            self.latest=None
            return data

    def editor_frame(self,after):
        with self.lock:
            self.lock.wait_for(lambda:self.dead or
                (self.editor_latest is not None and self.editor_latest[0]>after))
            if self.dead:raise EOFError("Editor capture disconnected")
            stamp,data=self.editor_latest
            return stamp,data

    def selection(self,component):
        data=self.take(time.monotonic()+.08)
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
        # The field can grow or move as text wraps. Overlapping physical
        # regions plus the native resource/class identify the same editor.
        a,b,c,d=original["bounds"]
        e,f,g,h=new["bounds"]
        return max(a,e)<min(c,g) and max(b,f)<min(d,h)

    def edit_text(self,component,field,text,replace):
        stamp,data=self.editor_frame(time.monotonic())
        actual,before,identity=self.editor_details(data,component)
        if actual!=field:
            raise handset.Declined("Editor changed before text entry")
        expected=text if replace else before+text
        if expected==before:return
        ident=uuid.uuid4().hex
        encode=lambda x:base64.b64encode(x.encode()).decode()
        x=round(field["x"]*data[1]/1000);y=round(field["y"]*data[2]/1000)
        line=" ".join(("edit",ident,"0",encode(component),str(x),str(y),encode(before),encode(expected)))+"\n"
        with self.lock:
            try:
                self.proc.stdin.write(line.encode());self.proc.stdin.flush()
            except OSError as error:
                raise handset.Uncertain("Editor transport disconnected during write; outcome unknown") from error
        # Ordinary bridge polling continues. A receipt clock does not decide
        # the effect: compare successive actual editor observations.
        try:
            while True:
                stamp,fresh=self.editor_frame(stamp)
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
                if value==expected:return
                if completed:
                    if value==before:
                        if completed[0]=="rejected":
                            raise handset.Declined("Android rejected the write; observed original text unchanged")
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
