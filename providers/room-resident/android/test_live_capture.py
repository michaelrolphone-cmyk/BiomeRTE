import io
import struct
import unittest
from unittest.mock import Mock, patch

import bridge
import live_capture as live


class CaptureTests(unittest.TestCase):
    def test_packet(self):
        meta=b"example/.Home\n720 1280\n<hierarchy/>"
        frame=b"\xff\xd8test\xff\xd9"
        raw=struct.pack(">II",len(meta),len(frame))+meta+frame
        self.assertEqual(live.packet(io.BytesIO(raw)),("example/.Home",720,1280,b"<hierarchy/>",frame))
        for bad in (raw[:-1],raw[:-1]+b"x",struct.pack(">II",10,4500001)):
            with self.assertRaises(ValueError):
                live.packet(io.BytesIO(bad))

    @patch("bridge.call",return_value=(200,None,b"{}"))
    def test_private_drops_pixels_and_uses_no_adb(self,call):
        phone=bridge.Handset("test","play","emulator-5580")
        phone.refresh_at=float("inf")
        phone.adb=Mock(side_effect=AssertionError)
        phone.capture_stream=Mock()
        for name in (bridge.handset.APP+"/.Activity","", "example/.Main"):
            phone.capture_stream.take.return_value=(name,720,1280,b"invalid",b"pixels")
            phone.poll()
            payload=call.call_args.args[3]
            self.assertEqual(payload[4+int.from_bytes(payload[:4],"big"):],b"pixels" if name.startswith(bridge.handset.APP) else b"")

    def test_window_focus_matches_stream_component(self):
        for activity in (".Home", "com.example.Home", "com.other.Home"):
            adb=Mock(return_value=f"mCurrentFocus=Window{{abc u0 com.example/{activity}}}".encode())
            expected=activity if activity.startswith("com.other.") else ".Home"
            self.assertEqual(bridge.handset.focus(adb),"com.example/"+expected)
