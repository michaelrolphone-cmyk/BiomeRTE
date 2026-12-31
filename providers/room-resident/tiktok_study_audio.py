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

    def stop(self, *, valid=False, clip_start=None, clip_end=None):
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

def _speech_spans(windows):
    # Use only positive, clearly dominant speech support. Do not transcribe
    # singing/music or a simultaneous clearly identified musical source.
    good=[];bad=[]
    for w in windows:
        start,end=float(w["start"]),float(w["start"])+float(w["duration"])
        labels=w["labels"]
        by_label={x["label"]:float(x["confidence"]) for x in labels}
        musical=max((v for k,v in by_label.items() if k=="music" or "singing" in k),default=0)
        if labels and labels[0]["label"]=="speech" and by_label.get("speech",0)>=.9 and musical<.5:
            if good and start<=good[-1][1]:good[-1]=(good[-1][0],max(good[-1][1],end))
            else:good.append((start,end))
        else:bad.append((start,end))
    for lo,hi in bad:
        good=[piece for a,b in good for piece in ((a,min(b,lo)),(max(a,hi),b)) if piece[1]>piece[0]]
    return good

def transcribe(capture, tools_dir, check=lambda:None):
    """Local-only transient speech; if classification or ASR fails, unavailable."""
    if capture is None:return dict(status="unavailable",reason="no consented paired playback audio")
    p=Path(tools_dir);check()
    with tempfile.TemporaryDirectory(prefix="room-study-speech-") as t:
        t=Path(t);wavepath=t/"playback.wav"
        pcm=capture.pop("pcm")
        capture["pcmDurationSeconds"]=len(pcm)/96000
        with wave.open(str(wavepath),"wb") as w:
            w.setparams((1,2,48000,0,"NONE",""));w.writeframes(pcm)
        del pcm
        try:
            result=subprocess.run([str(p/"sound-classifier"),str(wavepath)],capture_output=True,text=True,check=True,timeout=45)
            spans=_speech_spans(json.loads(result.stdout)["windows"])
            if not spans:return dict(status="unavailable",reason="no separable verified speech")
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
                subprocess.run(["/usr/bin/afconvert","-f","WAVE","-d","LEI16@16000",str(segment),str(native)],capture_output=True,check=True,timeout=20)
                subprocess.run([str(p/"build/bin/whisper-cli"),"-m",str(p/"ggml-tiny.bin"),"-f",str(native),
                    "--no-gpu","-t","2","-l","auto","-oj","-of",str(out)],capture_output=True,check=True,timeout=90)
                for item in json.loads(out.with_suffix(".json").read_text()).get("transcription",[]):
                    offsets=item["offsets"];words=item["text"].strip()
                    start=a+offsets["from"]/1000;end=min(b,a+offsets["to"]/1000)
                    if words and math.isfinite(start) and math.isfinite(end) and a<=start<end:
                        text.append(dict(startSeconds=start,endSeconds=end,text=words))
                for file in (segment,native,out.with_suffix(".json")):file.unlink(missing_ok=True)
        except (OSError,ValueError,KeyError,subprocess.SubprocessError):
            return dict(status="unavailable",reason="local speech processing failed")
        return dict(status="speech" if text else "unavailable",source="app-uid-media-playback/local-asr",
                    reason=None if text else "no recognized speech",segments=text,**capture)
