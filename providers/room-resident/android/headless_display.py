"""Dedicated USB panel power using the pinned upstream scrcpy 5.2 control-only server.

Protocol: Genymobile/scrcpy v5.2 DesktopConnection, Options, ControlMessageReader.
No video/audio, clipboard or third-party app input is handled here.
"""
import contextlib
import hashlib
import secrets
import socket
import subprocess
import time

VERSION="5.2"
SHA256="24c077cb675b72adfa759e9d46a561585201a999fba172e196de85c71aae7e56"

@contextlib.contextmanager
def panel(phone,jar=None):
    if jar is None:
        yield None
        return
    phone.check_usb()
    if hashlib.sha256(jar.read_bytes()).hexdigest()!=SHA256:
        raise RuntimeError("Unexpected scrcpy display server artifact")
    scid=secrets.randbelow(0x7fffffff)
    name=f"scrcpy_{scid:08x}"
    remote="/data/local/tmp/BiomeRoomPanel-"+f"{scid:08x}"+".jar"
    proc=None;conn=None;port=None
    try:
        phone.adb("push",str(jar),remote)
        phone.adb("shell","chmod","444",remote)
        port=int(phone.adb("forward","--no-rebind","tcp:0","localabstract:"+name).strip())
        cmd=["adb","-s",phone.serial,"shell","CLASSPATH="+remote,"app_process","/","com.genymobile.scrcpy.Server",VERSION,
             f"scid={scid:08x}","video=false","audio=false","control=true","tunnel_forward=true",
             "send_device_meta=false","send_dummy_byte=true","clipboard_autosync=false",
             "stay_awake=true","power_on=false","cleanup=true"]
        proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=None)
        deadline=time.monotonic()+12
        while conn is None:
            if proc.poll() is not None or time.monotonic()>deadline:
                raise RuntimeError("USB panel control did not connect")
            try:
                candidate=socket.create_connection(("127.0.0.1",port),timeout=2)
                # ADB forward can accept TCP before Android has opened its
                # abstract socket. Only the server's dummy byte proves readiness.
                if candidate.recv(1)==b"\x00":conn=candidate
                else:candidate.close()
            except OSError:
                if "candidate" in locals():candidate.close()
            if conn is None:time.sleep(.15)
        def off():
            if proc.poll() is not None:raise RuntimeError("USB panel control exited")
            conn.sendall(bytes((10,0)))
        off()
        yield off
    finally:
        if conn:
            with contextlib.suppress(OSError):conn.sendall(bytes((10,1)))
            conn.close()
        if proc:
            try:proc.wait(timeout=3)
            except subprocess.TimeoutExpired:proc.terminate()
        if port:
            with contextlib.suppress(Exception):phone.adb("forward","--remove","tcp:"+str(port))
        with contextlib.suppress(Exception):phone.adb("shell","rm","-f",remote)

def mute(phone):
    # Android itself enforces unavoidable stream minima and emergency policies.
    for stream in (1,2,3,5):
        phone.adb("shell","cmd","media_session","volume","--stream",str(stream),"--set","0")
    # Total silence uses Android's normal DND policy; emergency alerts stay under OS control.
    if phone.adb("shell","settings","get","global","zen_mode").strip()!=b"2":
        phone.adb("shell","cmd","notification","set_dnd","none")
