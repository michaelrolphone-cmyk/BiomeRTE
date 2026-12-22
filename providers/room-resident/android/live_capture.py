"""Local Play AVD only. Keep a single fresh image/hierarchy pair, never a FIFO."""
import contextlib
import hashlib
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
            command+" exec app_process /system/bin RoomCapture"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        self.lock=threading.Condition()
        self.latest=None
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
                    now=time.monotonic()
                    if data[4]:
                        self.last_frame=now
                    self.latest=(now,data)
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

    def selection(self,component):
        data=self.take(time.monotonic()+.08)
        if data[0]!=component:raise handset.Declined("Editor changed")
        return data[3]

    def close(self):
        self.proc.kill()
        self.proc.wait(timeout=4)
        self.thread.join(2)
        self.proc.stdout.close()


@contextlib.contextmanager
def session(phone,a):
    phone.capture_stream=None
    retry_at=0.0

    def ensure_stream():
        nonlocal retry_at
        if phone.capture_stream is not None or time.monotonic()<retry_at:
            return
        try:
            jar=build(a.sdk,a.root/"capture")
            phone.capture_stream=Capture(phone,jar)
            print("Persistent Play capture started",flush=True)
        except (ValueError,RuntimeError,subprocess.SubprocessError,OSError) as error:
            print("Play capture fallback",type(error).__name__,flush=True)
        finally:
            # A broken child may start successfully and exit on its first frame.
            retry_at=time.monotonic()+15

    try:
        ensure_stream()
        yield ensure_stream
    finally:
        if phone.capture_stream:phone.capture_stream.close()
        phone.capture_stream=None
