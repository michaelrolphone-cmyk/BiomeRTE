"""Exercise Annex B framing and subprocess lifecycle without a live room."""
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import observer_encoder as video


class NativeEncoder(unittest.TestCase):
    def test_fragmented_annex_b_and_repeat_parameter_sets(self):
        aud=b'\0\0\0\1\x09\xf0'
        params=b'\0\0\1\x67abc\0\0\1\x68def'
        delta=b'\0\0\1\x41ghi'
        idr=b'\0\0\1\x65jkl'
        data=aud+params+idr+aud+delta+aud+idr+aud
        for size in (1,4,15,len(data)):
            parser=video._AccessUnits()
            frames=[]
            for offset in range(0,len(data),size):frames.extend(parser.feed(data[offset:offset+size]))
            self.assertEqual([key for key,_ in frames],[True,False,True])
            self.assertEqual(frames[0],frames[2])
            self.assertEqual(frames[0][1],aud+b'\0\0\0\1\x67abc\0\0\0\1\x68def\0\0\0\1\x65jkl')

    def test_bounded_slot_and_close_while_pipe_blocked(self):
        # No reader. The writer must never hold up submit or shutdown.
        with patch.object(video,'_command',return_value=[sys.executable,'-c','import time;time.sleep(30)']):
            enc=video.Encoder(720,1280,lambda *_:None)
        try:
            self.assertFalse(enc.submit(b'wrong size'))
            frame=bytes(720*1280*4)
            for _ in range(30):self.assertTrue(enc.submit(frame))
        finally:
            enc.close()
            enc.close()
        self.assertFalse(enc.submit(frame))
        enc._reader.join(3)
        enc._writer.join(3)
        self.assertFalse(enc._writer.is_alive())
        self.assertIsNotNone(enc._proc.returncode)

    def test_encoder_failure_closes_slot(self):
        with patch.object(video,'_command',return_value=[sys.executable,'-c','raise SystemExit(2)']):
            enc=video.Encoder(64,64,lambda *_:None)
        enc._reader.join(3)
        self.assertFalse(enc.submit(bytes(64*64*4)))
        self.assertIsNotNone(enc._proc.returncode)

    def test_real_ffmpeg_pipe(self):
        ffmpeg=video._ffmpeg()
        if not ffmpeg:self.skipTest('No FFmpeg')
        with patch.object(video,'available',return_value=True):
            args=video._command(128,72)
        if sys.platform!='darwin':
            # The non-Mac test exercises the pipes and parser only.
            if b'libx264 ' not in subprocess.check_output([ffmpeg,'-hide_banner','-encoders']):
                self.skipTest('No test encoder')
            args[args.index('-pix_fmt'):args.index('-profile:v')]=[
                '-pix_fmt','yuv420p','-c:v','libx264','-preset','ultrafast','-tune','zerolatency']
        got=threading.Event()
        frames=[]
        def emit(seq,key,data):
            frames.append((seq,key,data))
            if seq>=16:got.set()
        with patch.object(video,'_command',return_value=args):
            enc=video.Encoder(128,72,emit)
        try:
            for i in range(100):
                self.assertTrue(enc.submit(bytes([i,22,31,255])*(128*72)))
                if got.wait(.03):break
            self.assertTrue(got.is_set())
            self.assertEqual([seq for seq,_,_ in frames],list(range(1,len(frames)+1)))
            self.assertTrue(frames[0][1])
            self.assertTrue(any(key for _,key,_ in frames[1:16]))
        finally:
            enc.close()
            enc._reader.join(3)
