"""Owner-only physical display independent of accessibility and input.

Read only the pinned scrcpy video output; no control/audio or power commands.
The paired Android bridge remains the sole authority for model/owner targets.
"""
from __future__ import annotations
import contextlib,hashlib,json,os,platform,re,secrets,shlex,shutil,socket,struct,subprocess,tempfile,threading,time
from pathlib import Path
import bridge,handset

SCRCPY_VERSION="5.2"
SCRCPY_SHA256="24c077cb675b72adfa759e9d46a561585201a999fba172e196de85c71aae7e56"

FRAME_SECONDS=5.0  # same existing Android observation freshness horizon

def executable(name):
    found=shutil.which(name)
    if found:return found
    candidate=Path("/opt/homebrew/bin")/name
    if candidate.is_file():return str(candidate)
    raise OSError("Missing local "+name)

def build_decoder(data):
    source=Path(__file__).with_name("owner_display_decoder.c")
    pkg=executable("pkg-config");cc=executable("cc")
    libs=["libavcodec","libavutil","libswscale"]
    version=subprocess.check_output([pkg,"--modversion",*libs],timeout=10)
    flags=shlex.split(subprocess.check_output([pkg,"--cflags","--libs",*libs],text=True,timeout=10))
    digest=hashlib.sha256(source.read_bytes()+version+platform.machine().encode()).hexdigest()
    directory=Path(data)/"physical-owner-decoder";directory.mkdir(parents=True,exist_ok=True)
    out=directory/digest
    if out.is_file() and os.access(out,os.X_OK):return out
    fd,temporary=tempfile.mkstemp(prefix=".decoder-",dir=directory);os.close(fd)
    try:
        subprocess.run([cc,"-std=c11","-O2",str(source),"-o",temporary,*flags],check=True,timeout=45,capture_output=True)
        os.chmod(temporary,0o700);os.replace(temporary,out)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)
    return out

def read_exact(stream,size):
    out=bytearray()
    while len(out)<size:
        chunk=stream.read(size-len(out))
        if not chunk:raise EOFError("Owner video disconnected")
        out.extend(chunk)
    return bytes(out)

class Clock:
    """Map real MediaCodec PTS to host receipt time; never use display read time."""
    def __init__(self):self.session=None;self.offset=None;self.pts=None
    def capture(self,session,pts,received):
        seconds=pts/1_000_000
        if self.session!=session:
            self.session=session;self.offset=None;self.pts=None
        if self.pts is not None and pts<=self.pts:return None
        self.pts=pts
        delta=received-seconds
        self.offset=delta if self.offset is None else min(delta,self.offset)
        return min(received,seconds+self.offset)

class Video:
    """A separate video-only scrcpy socket. It cannot inject any input."""
    def __init__(self,phone,jar,decoder):
        self.phone=phone;self.jar=Path(jar);self.decoder=Path(decoder)
        self.process=self.decode=self.conn=self.port=None
        self.remote=None;self.thread=None;self.error=None;self.closed=False
        self.latest=None;self.frame_count=0;self.lock=threading.Lock();self.clock=Clock()

    def __enter__(self):
        try:self.start()
        except BaseException:self.close();raise
        return self
    def __exit__(self,*args):self.close()

    def start(self):
        if not self.phone.physical or self.phone.mode!="physical":raise ValueError("Dedicated physical device required")
        self.phone.check_usb()
        if hashlib.sha256(self.jar.read_bytes()).hexdigest()!=SCRCPY_SHA256:
            raise RuntimeError("Unexpected pinned scrcpy artifact")
        scid=secrets.randbelow(0x7fffffff);name=f"scrcpy_{scid:08x}"
        self.remote=f"/data/local/tmp/BiomeRoomOwner-{scid:08x}.jar"
        self.phone.adb("push",str(self.jar),self.remote)
        self.phone.adb("shell","chmod","444",self.remote)
        self.port=int(self.phone.adb("forward","--no-rebind","tcp:0","localabstract:"+name).strip())
        argv=["adb","-s",self.phone.serial,"shell","CLASSPATH="+self.remote,"app_process","/",
            "com.genymobile.scrcpy.Server",SCRCPY_VERSION,f"scid={scid:08x}",
            "video=true","video_codec=h264","audio=false","control=false","tunnel_forward=true",
            "send_device_meta=false","send_dummy_byte=true","send_stream_meta=true","send_frame_meta=true",
            "clipboard_autosync=false","power_on=false","cleanup=false"]
        self.process=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=None)
        until=time.monotonic()+12
        while self.conn is None:
            if self.process.poll() is not None or time.monotonic()>until:raise RuntimeError("Owner video connection unavailable")
            candidate=None
            try:
                candidate=socket.create_connection(("127.0.0.1",self.port),timeout=2)
                if candidate.recv(1)==b"\x00":
                    self.conn=candidate;candidate=None
                else:time.sleep(.1)
            except OSError:time.sleep(.1)
            finally:
                if candidate is not None:candidate.close()
        self.conn.settimeout(None)
        self.decode=subprocess.Popen([str(self.decoder)],stdin=self.conn,stdout=subprocess.PIPE,stderr=None)
        self.thread=threading.Thread(target=self.read,daemon=True)
        self.thread.start()

    def read(self):
        try:
            while not self.closed:
                header=read_exact(self.decode.stdout,36)
                magic,session,pts,received_ns,width,height,size=struct.unpack(">4sIQQIII",header)
                if magic!=b"QOV1" or not (width>0 and height>0 and 0<size<=bridge.DISPLAY_LIMIT):
                    raise ValueError("Invalid decoded owner video frame")
                jpeg=read_exact(self.decode.stdout,size)
                if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
                    raise ValueError("Invalid decoded owner JPEG")
                received=received_ns/1_000_000_000
                captured=self.clock.capture(session,pts,received)
                if captured is None:continue
                frame=dict(source="physical-scrcpy",sourceSession=session,sourcePTS=pts,
                           sourceReceivedAt=received,capturedAt=captured,
                           clock="MediaCodec PTS mapped to earliest receiver clock",width=width,height=height,jpeg=jpeg)
                with self.lock:
                    self.frame_count+=1
                    frame["sourceSequence"]=self.frame_count
                    self.latest=frame
        except (EOFError,OSError,ValueError) as e:
            if not self.closed:self.error=type(e).__name__

    def frame(self):
        with self.lock:return self.latest
    @property
    def alive(self):
        return bool(not self.closed and self.error is None and self.decode and self.decode.poll() is None)

    def close(self):
        self.closed=True
        if self.conn:
            with contextlib.suppress(OSError):self.conn.shutdown(socket.SHUT_RDWR)
            self.conn.close()
        for proc in (self.decode,self.process):
            if proc:
                try:proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait()
        if self.thread:self.thread.join(timeout=2)
        if self.port:
            with contextlib.suppress(Exception):self.phone.adb("forward","--remove","tcp:"+str(self.port))
        if self.remote:
            with contextlib.suppress(Exception):self.phone.adb("shell","rm","-f",self.remote)
        self.conn=self.process=self.decode=None

def protection(phone):
    """Use real OS lock/focus facts. Never request an unlock or change focus."""
    raw=phone.adb("shell","dumpsys","window","policy",timeout=3)
    states=re.findall(rb"\b(?:mKeyguardShowing|isStatusBarKeyguard|mShowingLockscreen|showing)=(true|false)\b",raw)
    if not states:return "unavailable",""
    if b"true" in states:return "locked",""
    component=handset.focus(phone.adb)
    if component and handset.authentication(component):return "authentication",""
    return "",component.partition("/")[0] if component else ""

def screencap(phone):
    """Checked independent OS screenshot fallback if the video codec is unavailable."""
    started=time.time();png=phone.capture()
    width,height=struct.unpack(">II",png[16:24]);jpeg=bridge.snapshot_jpeg(png)
    if not jpeg:return None
    return dict(source="physical-screencap",capturedAt=started,sourceReceivedAt=time.time(),
                clock="OS screenshot start",width=width,height=height,jpeg=jpeg)

class OwnerDisplay:
    def __init__(self,phone,args):
        self.phone=phone;self.args=args
        self.stop=threading.Event();self.video=None;self.sequence=0;self.last_source=None
        self.last_block=None;self.decoder=None;self.next_retry=0.;self.retry=1.
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()

    def call(self,path,body,mime="application/json"):
        if not isinstance(body,bytes):body=json.dumps(body,separators=(",",":")).encode()
        code,_,data=bridge.call(self.phone.token,"POST",path,body,mime)
        if code!=200:raise OSError("Owner display session changed")
        return json.loads(data)

    def demand(self,ident):
        return self.call("/api/handset/owner-display-demand",dict(sessionId=ident))

    def stop_video(self):
        video=self.video;self.video=None
        if video:video.close()
        self.last_source=None

    def ensure_video(self):
        if self.video and self.video.alive:return
        self.stop_video()
        if time.monotonic()<self.next_retry or not getattr(self.args,"headless_server",None):return
        try:
            if self.decoder is None:self.decoder=build_decoder(self.args.data)
            self.video=Video(self.phone,self.args.headless_server,self.decoder)
            self.video.start()
            self.retry=1.;self.next_retry=0.
            print("Independent physical owner video connected",flush=True)
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            self.stop_video();self.next_retry=time.monotonic()+self.retry;self.retry=min(30.,self.retry*2)
            print("Independent physical video unavailable; checked OS screenshot fallback",flush=True)

    def publish(self,ident,frame=None,blocked="",package=""):
        # Never include this observation in the native handset/control packet.
        # A single active enrolled physical session owns this read-only source.
        if getattr(self.phone.lifecycle,"ident",None)!=ident:return
        self.sequence+=1
        meta=dict(sessionId=ident,bridgeInstance=self.phone.bridge_instance,sequence=self.sequence,
                  device="physical",unpaired=True,protection=blocked,foregroundHint=package,
                  foregroundObservedAt=time.time())
        jpeg=b""
        if frame:
            # Both video and checked screenshot branches call protection()
            # first. This independently measured OS check does not invent
            # an accessibility-tree or native-control proof.
            jpeg=frame["jpeg"];meta.update({k:v for k,v in frame.items() if k!="jpeg"})
            meta["osProtectionChecked"]=True
        else:meta.update(capturedAt=time.time(),source="physical-display-status")
        encoded=json.dumps(meta,separators=(",",":")).encode()
        self.call("/api/handset/owner-display",len(encoded).to_bytes(4,"big")+encoded+jpeg,
                  "application/x-room-android-display")

    def run(self):
        while not self.stop.is_set():
            ident=getattr(getattr(self.phone,"lifecycle",None),"ident",None)
            if not ident:
                self.stop_video()
                self.stop.wait(.2);continue
            try:
                need=self.demand(ident)
                if not need.get("active") or need.get("protected"):
                    self.stop_video();self.last_block=None;self.stop.wait(.25);continue
                self.ensure_video()
                if not need.get("needed"):
                    self.stop.wait(.15);continue
                block,package=protection(self.phone)
                if block:
                    if self.last_block!=block:self.publish(ident,blocked=block)
                    self.last_block=block;self.stop.wait(.2);continue
                self.last_block=None
                frame=self.video.frame() if self.video and self.video.alive else None
                if frame and time.time()-frame["capturedAt"]<FRAME_SECONDS:
                    source=(frame.get("sourceSession"),frame.get("sourcePTS"),frame.get("sourceSequence"))
                    if source!=self.last_source:
                        self.publish(ident,frame,package=package);self.last_source=source
                else:
                    # Still an actual fresh OS image, never fabricated from
                    # accessibility or a retained last paired screenshot.
                    frame=screencap(self.phone)
                    if frame:
                        block,package=protection(self.phone)
                        if block:self.publish(ident,blocked=block)
                        else:self.publish(ident,frame,package=package)
                self.stop.wait(.05)
            except (OSError,ValueError,RuntimeError,EOFError,subprocess.SubprocessError):
                self.stop.wait(.3)
        self.stop_video()

    def close(self):
        self.stop.set();self.thread.join(timeout=18)

@contextlib.contextmanager
def session(phone,args):
    # The physical supervisor and native input stream must continue even
    # when the optional owner-display source has no viewer or decoder.
    display=OwnerDisplay(phone,args)
    try:yield display
    finally:display.close()
