"""One VideoToolbox encoder per authenticated, screen-free observer."""
import os
import re
import shutil
import subprocess
import sys
import threading


def _ffmpeg():
    homebrew='/opt/homebrew/bin/ffmpeg'
    return homebrew if os.access(homebrew,os.X_OK) else shutil.which('ffmpeg')


def available():
    return sys.platform=='darwin' and bool(_ffmpeg())


def _command(width,height):
    if not available():raise OSError('VideoToolbox requires FFmpeg on macOS')
    return [_ffmpeg(),'-nostdin','-hide_banner','-loglevel','error',
            '-f','rawvideo','-pixel_format','rgba','-video_size',f'{width}x{height}',
            '-framerate','30','-i','pipe:0','-an','-pix_fmt','nv12',
            '-c:v','h264_videotoolbox','-allow_sw','0','-realtime','1',
            '-profile:v','baseline','-bf','0','-g','15','-b:v','5M',
            '-bsf:v','h264_metadata=aud=insert','-flush_packets','1','-f','h264','pipe:1']


_START=b'\0\0\0\1'
_NAL=re.compile(rb'\x00\x00\x00?\x01')
_AUD=re.compile(rb'\x00\x00\x00?\x01\x09')


class _AccessUnits:
    """An AUD starts a picture, even when its start code spans pipe reads."""
    def __init__(self):
        self.buffer=bytearray()
        self.params={}

    def feed(self,data):
        self.buffer.extend(data)
        while True:
            first=_AUD.match(self.buffer)
            boundary=_AUD.search(self.buffer,first.end() if first else 0)
            if not boundary:
                if len(self.buffer)>1500000:raise ValueError('Oversized video frame')
                return
            end=boundary.start()
            units=[n for n in _NAL.split(bytes(self.buffer[:end])) if n]
            del self.buffer[:end]
            if not units:continue
            types=[n[0]&31 for n in units]
            for kind,unit in zip(types,units):
                if kind in (7,8):self.params[kind]=unit
            if not (1 in types or 5 in types):continue
            intra=5 in types
            if intra:
                # A reconnect or queue drop must be decodable at any IDR.
                if len(self.params)!=2:raise ValueError('Missing AVC parameter sets')
                units=[unit for kind,unit in zip(types,units) if kind not in (7,8)]
                at=int(types[0]==9)
                units[at:at]=[self.params[7],self.params[8]]
            yield intra,_START+_START.join(units)


class Encoder:
    def __init__(self,width,height,emit):
        if any(type(n)!=int or n%2 or not 2<=n<=1280 for n in (width,height)):
            raise ValueError('Expected even observer dimensions')
        self._size=4*width*height
        self._emit=emit
        self._condition=threading.Condition()
        self._closed=False
        self._pending=None
        self._proc=subprocess.Popen(_command(width,height),stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        self._reader=threading.Thread(target=self._read,daemon=True)
        self._writer=threading.Thread(target=self._write,daemon=True)
        self._reader.start()
        self._writer.start()

    def submit(self,rgba):
        if not isinstance(rgba,bytes) or len(rgba)!=self._size:return False
        with self._condition:
            if self._closed:return False
            self._pending=rgba
            self._condition.notify()
            return True

    def close(self):
        # The callback may itself close the encoder while holding the room
        # lock. Never join a thread, flush a pipe or wait for FFmpeg here.
        with self._condition:
            if self._closed:return
            self._closed=True
            self._pending=None
            self._condition.notify()
        self._proc.kill()

    def _write(self):
        try:
            with self._proc.stdin as pipe:
                while True:
                    with self._condition:
                        self._condition.wait_for(lambda:self._closed or self._pending is not None)
                        if self._closed:return
                        frame,self._pending=self._pending,None
                    pipe.write(frame)
                    pipe.flush()
                    del frame
        except OSError:pass
        finally:self.close()

    def _read(self):
        try:
            parser=_AccessUnits()
            seq=0
            with self._proc.stdout as pipe:
                while data:=pipe.read1(65536):
                    for intra,frame in parser.feed(data):
                        if self._closed:return
                        seq+=1
                        self._emit(seq,intra,frame)
        except (OSError,ValueError):pass
        finally:
            self.close()
            self._proc.wait()
