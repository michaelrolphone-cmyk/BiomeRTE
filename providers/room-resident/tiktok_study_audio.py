"""Private, app-scoped study speech transport. Never launches a phone app.

Caller must already hold the study's exact Android player identity and consent
session. Keep returned transcript transient; only semantic facts and receipt
metadata belong in the profile knowledge store.
"""
import json
import os
import socket
import struct
import stat
import re
import math
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

PACKAGES = {"com.zhiliaoapp.musically", "com.ss.android.ugc.trill"}

def _read(stream, count):
    buf = bytearray()
    while len(buf) < count:
        part = stream.recv(count - len(buf))
        if not part:
            raise EOFError("playback session closed")
        buf.extend(part)
    return bytes(buf)

def _header(stream, expected_uid):
    magic, uid, rate, channels, timestamp = struct.unpack(">IIIIq", _read(stream, 24))
    if (magic, uid, rate, channels) != (0x52534131, expected_uid, 48000, 1):
        raise ValueError("playback scope or format mismatch")
    return timestamp

class PlaybackCapture:
    """Capture only during caller-owned exact player lifetime, in private RAM."""
    def __init__(self, config, package, identity):
        import re
        if (package not in PACKAGES or config.get("package") != package
                or not identity or type(config.get("uid")) is not int
                or type(config.get("port")) is not int
                or not re.fullmatch(r"[0-9a-f]{64}",config.get("token",""))):
            raise ValueError("unverified playback scope")
        self.config, self.identity = config, identity
        self.started = time.time()
        self.closed = False
        self.error = None
        self.pcm = bytearray()
        self.blocks = []
        self.first_device_time = self.last_device_time = None
        self.sock = socket.create_connection(("127.0.0.1", config["port"]),timeout=4)
        self.sock.sendall(config["token"].encode("ascii"))
        self.worker = threading.Thread(target=self._record, daemon=True)
        self.worker.start()

    def _record(self):
        try:
            self.start_device_time = _header(self.sock,self.config["uid"])
            while not self.closed:
                count, frame, timestamp = struct.unpack(">Iqq",_read(self.sock,20))
                # Native helper emits at most 2048 samples per complete block.
                if not 0 < count <= 2048:
                    raise ValueError("invalid PCM block")
                chunk = _read(self.sock,count*2)
                if timestamp >= 0:
                    if self.last_device_time is not None and timestamp < self.last_device_time:
                        raise ValueError("device audio clock reversed")
                    if self.first_device_time is None: self.first_device_time=timestamp
                    self.last_device_time=timestamp
                received=time.time()
                self.blocks.append((len(self.pcm),len(chunk),received-count/48000,received,frame,timestamp))
                self.pcm.extend(chunk)
        except (OSError,EOFError,ValueError) as exc:
            if not self.closed: self.error = type(exc).__name__

    def stop(self, *, valid=False, clip_start=None, clip_end=None, wrap_at=None):
        self.closed=True
        try:self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:pass
        self.sock.close()
        self.worker.join(timeout=5)
        ended=time.time()
        if not valid or self.worker.is_alive() or self.error or not self.pcm:
            self.pcm.clear()
            return None
        # Keep whole received blocks within the retained visual clip. The
        # receiver clock estimate is explicit, not Android's media playhead.
        selected=[b for b in self.blocks if (clip_start is None or b[2]>=clip_start)
                  and (clip_end is None or b[3]<=clip_end)]
        if not selected:
            self.pcm.clear();return None
        first,last=selected[0],selected[-1]
        if sum(b[1] for b in selected)!=last[0]+last[1]-first[0]:
            self.pcm.clear();return None
        pcm=bytes(self.pcm[first[0]:last[0]+last[1]])
        if wrap_at is not None and first[2]<wrap_at<last[3]:
            # Rotate whole actual received PCM blocks at the nearest
            # measured visual wrap; no audio samples synthesized or lost.
            # Host reception remains an estimate, not a media timestamp.
            cut=min(selected,key=lambda block:abs(block[2]-wrap_at))[0]-first[0]
            pcm=pcm[cut:]+pcm[:cut]
        self.pcm.clear();self.blocks.clear()
        return dict(pcm=pcm,started=first[2],ended=last[3],
                    deviceAudioFirstNS=first[5] if first[5]>=0 else None,
                    deviceAudioLastNS=last[5] if last[5]>=0 else None,
                    identity=self.identity,timing="host-receive estimate; not exact media timestamps")

def start_for_study(service, ui, identity):
    """Verify the owner-only consent config against the actual sole USB and UID."""
    if (ui.get("device"),ui.get("physical"))!=("physical",True):
        return None
    data=getattr(service,"data",None)
    if data is None:return None
    path=Path(data)/"tiktok-study-audio.json"
    try:
        st=path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode & 0o077 or path.is_symlink():
            return None
        config=json.loads(path.read_text())
        if config.get("helper")!="org.biomerte.room.studyaudio" or config.get("package")!=ui.get("package"):
            return None
        adb=Path(config["adb"])
        if not adb.is_file():return None
        def run(*args):
            return subprocess.run([str(adb),*args],capture_output=True,text=True,check=True,timeout=4).stdout.strip()
        if run("-d","get-serialno")!=config["serial"]:
            return None
        package=config["package"]
        rows=run("-s",config["serial"],"shell","pm","list","packages","-U",package).splitlines()
        matches=[re.fullmatch(r"package:"+re.escape(package)+r" uid:(\d+)",line.strip()) for line in rows]
        uid=[int(x.group(1)) for x in matches if x]
        if uid!=[config["uid"]]:return None
        return PlaybackCapture(config,package,identity)
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):
        return None

class NativeSavedVideo:
    """Only new ordinary MediaStore video rows from the matched app.

    No TikTok private paths, caches, network URL, or broad storage scan.
    """
    URI="content://media/external/video/media"
    def __init__(self,service,ui,check=lambda:None):
        self.check=check
        self.attempt=None
        self.data=Path(service.data)
        if (ui.get("device"),ui.get("physical"))!=("physical",True) or ui.get("package") not in PACKAGES:
            raise ValueError("No paired TikTok device")
        path=Path(service.data)/"tiktok-study-audio.json"
        st=path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode & 0o077 or path.is_symlink():
            raise ValueError("Unverified physical device configuration")
        config=json.loads(path.read_text())
        if config.get("package")!=ui["package"]:raise ValueError("Wrong package")
        self.adb=config["adb"];self.serial=config["serial"];self.package=config["package"]
        serial=subprocess.run([self.adb,"-d","get-serialno"],capture_output=True,text=True,check=True,timeout=4).stdout.strip()
        if serial!=self.serial:raise ValueError("Wrong USB device")
        self.before=self.rows()
    def command(self,*args,**kwargs):
        import shlex
        cmd=[self.adb,"-s",self.serial,"shell",shlex.join(["content",*args])]
        # MediaStore indexing and USB reads can legitimately exceed four
        # seconds. Poll only for caller cancellation, not an elapsed-time
        # rejection of an otherwise progressing native acquisition.
        if kwargs.pop("capture_output",False):
            kwargs.update(stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        kwargs.pop("timeout",None)
        with subprocess.Popen(cmd,**kwargs) as proc:
            try:
                while True:
                    self.check()
                    try:
                        out,err=proc.communicate(timeout=.25)
                        break
                    except subprocess.TimeoutExpired:continue
            except BaseException:
                proc.kill();proc.communicate()
                raise
            result=subprocess.CompletedProcess(cmd,proc.returncode,out,err)
            result.check_returncode()
            return result
    def bind_attempt(self,key,identity):
        import hashlib
        token=hashlib.sha256(repr((key,identity,self.package)).encode()).hexdigest()
        folder=self.data/"tiktok-study-saved-acquisitions"
        folder.mkdir(mode=0o700,exist_ok=True)
        self.journal=folder/(token+".json")
        self.attempt=None
        if self.journal.exists():
            data=json.loads(self.journal.read_text())
            if data.get("token")==token and data.get("package")==self.package:
                self.attempt=data
        self.token=token
        return self.attempt
    def write_attempt(self,**fields):
        if self.attempt is None:
            self.attempt=dict(token=self.token,package=self.package,before=list(self.before),started=time.time())
        self.attempt.update(fields)
        fd,name=tempfile.mkstemp(dir=self.journal.parent,prefix=".save-")
        try:
            with os.fdopen(fd,"w") as f:
                json.dump(self.attempt,f);f.flush();os.fsync(f.fileno())
            os.replace(name,self.journal)
        finally:
            if os.path.exists(name):os.unlink(name)
    def recover_ready(self):
        # Reuse an exact row already observed and recorded for this item;
        # an unbound orphan from an interrupted old acquisition is never
        # guessed to belong to a different video.
        if not self.attempt or not self.attempt.get("row"):return None
        row=self.attempt["row"];before=set(self.attempt.get("before",()))
        current=self.rows().get(row)
        if row in before or not current or current[0] or current[1]!=self.attempt.get("size"):return None
        self.before={int(k):None for k in before}
        return row
    def record_ready(self,row):
        pending,size=self.rows()[row]
        if pending or not size:raise ValueError("Native saved row incomplete")
        self.write_attempt(row=row,size=size)
        return dict(token=self.token,row=row,size=size,package=self.package,before=list(self.before))
    def rows(self):
        # Quote SQL for the Android shell; package comes from the exact allowlisted app.
        q=self.command("query","--uri",self.URI,"--projection","_id:is_pending:_size",
                       "--where",f"owner_package_name='{self.package}'",
                       capture_output=True,text=True,timeout=4)
        if q.stderr.strip():raise ValueError("Native MediaStore query failed")
        rows={}
        for line in q.stdout.splitlines():
            m=re.search(r"_id=(\d+), is_pending=(\d+), _size=(\d+)",line)
            if m:rows[int(m[1])]=(int(m[2]),int(m[3]))
        return rows
    def new_ready(self):
        rows=self.rows()
        new={k:v for k,v in rows.items() if k not in self.before}
        if len(new)!=1:return None
        key,(pending,size)=next(iter(new.items()))
        return key if not pending and size>0 else None
    def read(self,key,path):
        if key in self.before or (getattr(self,"attempt",None) and self.attempt.get("row")!=key) or (not getattr(self,"attempt",None) and self.new_ready()!=key):raise ValueError("Unbound saved media")
        with open(path,"wb") as out:
            self.command("read","--uri",f"{self.URI}/{key}",stdout=out,stderr=subprocess.PIPE)
        size=self.rows().get(key,(1,0))[1]
        if not size or Path(path).stat().st_size!=size:raise ValueError("Incomplete saved media")
    def remove(self,key):
        if key not in self.before and (self.new_ready()==key or getattr(self,"attempt",None) and self.attempt.get("row")==key and self.rows().get(key)==(0,self.attempt.get("size"))):
            self.command("delete","--uri",f"{self.URI}/{key}",capture_output=True,timeout=4)
            if key in self.rows():raise ValueError("Native saved media still present")

def cleanup_native_saved_receipt(service,receipt,check=lambda:None):
    if not isinstance(receipt,dict) or not re.fullmatch(r"[0-9a-f]{64}",str(receipt.get("token",""))):return False
    path=Path(service.data)/"tiktok-study-saved-acquisitions"/(receipt["token"]+".json")
    if not path.exists():return False
    current=json.loads(path.read_text())
    for k in ("token","row","size","package","before"):
        if current.get(k)!=receipt.get(k):return False
    if receipt["row"] in receipt["before"]:return False
    device=NativeSavedVideo(service,dict(device="physical",physical=True,package=receipt["package"]),check)
    rows=device.rows()
    if receipt["row"] in rows:
        if rows[receipt["row"]]!=(0,receipt["size"]):return False
        device.before={int(k):None for k in receipt["before"]}
        device.attempt=current
        device.remove(receipt["row"])
        if receipt["row"] in device.rows():return False
    path.unlink()
    return True

def inspect_saved_video(path,check=lambda:None):
    """Read original video midpoint and audio from a creator-enabled local file."""
    import shutil
    ffmpeg=shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    ffprobe=shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
    check()
    probe=subprocess.run([ffprobe,"-v","error","-show_entries","format=duration:stream=codec_type","-of","json",str(path)],
                         capture_output=True,text=True,check=True)
    info=json.loads(probe.stdout);duration=float(info["format"]["duration"])
    if not math.isfinite(duration) or duration<=0:raise ValueError("Invalid saved video duration")
    midpoint=subprocess.run([ffmpeg,"-hide_banner","-loglevel","error","-ss",str(duration/2),"-i",str(path),
                             "-map","0:v:0","-frames:v","1","-f","image2pipe","-vcodec","mjpeg","pipe:1"],
                            capture_output=True,check=True).stdout
    if not midpoint.startswith(b"\xff\xd8"):raise ValueError("No saved video midpoint")
    audio=None
    if any(row.get("codec_type")=="audio" for row in info.get("streams",[])):
        audio=subprocess.run([ffmpeg,"-hide_banner","-loglevel","error","-i",str(path),"-map","0:a:0",
                              "-ac","1","-ar","48000","-f","s16le","pipe:1"],capture_output=True,check=True).stdout
    return duration,midpoint,audio


def _speech_spans(windows):
    """Use actual speech label evidence, preserving overlapping music/speech."""
    spans=[]
    for w in windows:
        start,end=float(w["start"]),float(w["start"])+float(w["duration"])
        if w["labels"] and w["labels"][0]["label"]=="speech":
            if spans and start<=spans[-1][1]:spans[-1]=(spans[-1][0],max(spans[-1][1],end))
            else:spans.append((start,end))
    return spans


def _normal_tempo(pcm, speed):
    """Return pitch-preserved PCM at normal media tempo before speech analysis."""
    if speed == 1:return pcm
    if speed != 2:raise ValueError("Unverified playback speed")
    import shutil
    ffmpeg=shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    run=subprocess.run([ffmpeg,"-hide_banner","-loglevel","error","-f","s16le","-ar","48000","-ac","1",
                        "-i","pipe:0","-af","atempo=0.5","-f","s16le","pipe:1"],
                       input=pcm,capture_output=True,check=True)
    if not run.stdout:raise ValueError("No normal-tempo audio")
    return run.stdout


def transcribe(capture, tools_dir, check=lambda:None):
    """Local-only transient speech; if classification or ASR fails, unavailable."""
    if capture is None:return dict(status="unavailable",reason="no consented paired playback audio")
    p=Path(tools_dir);check()
    with tempfile.TemporaryDirectory(prefix="room-study-speech-") as t:
        t=Path(t);wavepath=t/"playback.wav"
        pcm=capture.pop("pcm")
        try:pcm=_normal_tempo(pcm,capture.pop("playbackSpeed",1))
        except (OSError,ValueError,subprocess.SubprocessError):
            return dict(status="unavailable",reason="playback tempo restoration failed")
        capture["pcmDurationSeconds"]=len(pcm)/96000
        with wave.open(str(wavepath),"wb") as w:
            w.setparams((1,2,48000,0,"NONE",""));w.writeframes(pcm)
        del pcm
        try:
            result=subprocess.run([str(p/"sound-classifier"),str(wavepath)],capture_output=True,text=True,check=True)
            windows=json.loads(result.stdout)["windows"]
            sound_labels=list(dict.fromkeys(w["labels"][0]["label"] for w in windows if w["labels"]))
            spans=_speech_spans(windows)
            if not spans:return dict(status="sound",soundLabels=sound_labels)
            text=[]
            for a,b in spans:
                check()
                with wave.open(str(wavepath),"rb") as wav:
                    wav.setpos(min(wav.getnframes(),round(a*48000)))
                    samples=wav.readframes(max(0,round((b-a)*48000)))
                if not samples:continue
                segment=t/"segment48.wav";native=t/"segment.wav";out=t/"speech"
                with wave.open(str(segment),"wb") as w:
                    w.setparams((1,2,48000,0,"NONE",""));w.writeframes(samples)
                subprocess.run(["/usr/bin/afconvert","-f","WAVE","-d","LEI16@16000",str(segment),str(native)],capture_output=True,check=True)
                subprocess.run([str(p/"build/bin/whisper-cli"),"-m",str(p/"ggml-tiny.bin"),"-f",str(native),
                    "--no-gpu","-t","2","-l","auto","-oj","-of",str(out)],capture_output=True,check=True)
                for item in json.loads(out.with_suffix(".json").read_text()).get("transcription",[]):
                    offsets=item["offsets"];words=item["text"].strip()
                    start=a+offsets["from"]/1000;end=min(b,a+offsets["to"]/1000)
                    if words and math.isfinite(start) and math.isfinite(end) and a<=start<end:
                        text.append(dict(startSeconds=start,endSeconds=end,text=words))
                for file in (segment,native,out.with_suffix(".json")):file.unlink(missing_ok=True)
        except (OSError,ValueError,KeyError,subprocess.SubprocessError):
            return dict(status="unavailable",reason="local speech processing failed")
        return dict(status="speech" if text else "unavailable",source=capture.pop("source","app-uid-media-playback/local-asr"),
                    reason=None if text else "no recognized speech",segments=text,soundLabels=sound_labels,**capture)
