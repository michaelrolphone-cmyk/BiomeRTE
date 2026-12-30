"""USB safety checks with a simulated ADB transport."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import physical


class USBTests(unittest.TestCase):
    def setUp(self):
        self.phone = physical.USB("fake", "physical", "explicit-usb-01")
        self.addCleanup(self.phone.worker.shutdown)
        self.phone.adb = Mock()

    def test_reject_running_phone(self):
        with TemporaryDirectory() as root:
            data = Path(root)
            (data / "owner.token").write_text("a"*32)
            with patch.object(physical.sys, "platform", "linux"), patch.object(physical.bridge, "call") as api:
                for state in (b'{"online":true}', b'{"online":false,"screen":true}',
                              b'{"online":false,"handset":{"package":"browser"}}', b'{}'):
                    api.return_value = (200, "application/json", state)
                    with self.assertRaises(RuntimeError):
                        physical.idle(data)
                api.return_value = (200, "application/json", b'{"online":false}')
                physical.idle(data)
            with patch.object(physical.sys, "platform", "darwin"), patch.object(
                    physical.subprocess, "run", return_value=Mock(returncode=0)), self.assertRaises(RuntimeError):
                physical.idle(data)

    def test_requires_authorized_usb_and_respects_lock(self):
        self.phone.adb.return_value = b"unauthorized"
        with self.assertRaises(RuntimeError):
            self.phone.check_usb()
        with patch.object(physical.subprocess, "run",
                          return_value=Mock(returncode=0, stdout=b"other-serial")):
            self.phone.adb.side_effect = [b"device", b"unknown"]
            with self.assertRaises(RuntimeError):
                self.phone.check_usb()
        self.phone.adb.side_effect = [b"device", b"usb:123", b"1", b"showing=true", b"showing=false"]
        self.phone.check_usb()
        self.assertTrue(self.phone.locked())
        self.assertFalse(self.phone.locked())

    def test_tunnel_refuses_to_displace_an_existing_service(self):
        self.phone.adb.return_value = b"UsbFfs tcp:8765 tcp:18765\n"
        with self.assertRaises(RuntimeError):
            with self.phone.tunnel(41862):
                self.fail()
        self.phone.adb.assert_called_once_with("reverse", "--list")

    def test_tunnel_cleanup_is_scoped_even_on_failure(self):
        active = b"UsbFfs tcp:8765 tcp:41862\n"
        self.phone.adb.side_effect = [b"", b"", active, active, b""]
        with self.assertRaises(ValueError):
            with self.phone.tunnel(41862):
                raise ValueError("lost bridge")
        self.phone.adb.assert_any_call("reverse", "--no-rebind", "tcp:8765", "tcp:41862")
        self.phone.adb.assert_called_with("reverse", "--remove", "tcp:8765")
        self.phone.adb.reset_mock()
        self.phone.adb.side_effect = [b"", b"", active, b"UsbFfs tcp:8765 tcp:51235\n"]
        with self.phone.tunnel(41862):
            pass
        self.phone.adb.assert_called_with("reverse", "--list")


    def test_dedicated_physical_packet_preserves_actual_device_identity(self):
        import json
        from unittest.mock import patch
        self.phone.lifecycle=Mock(ident="usb-session")
        jpeg=b"\xff\xd8fixture\xff\xd9"
        with patch.object(physical.bridge,"call",return_value=(200,{},b"{}")) as send:
            self.phone.publish_play(dict(view="a"*64,sensitive=False,blocked="",capturedAt=1),jpeg)
            packet=send.call_args.args[3]
            size=int.from_bytes(packet[:4],"big")
            meta=json.loads(packet[4:4+size])
            self.assertEqual((meta["device"],meta["physical"]),("physical",True))
            self.assertEqual(meta["sessionId"],"usb-session")
            self.assertEqual(packet[4+size:],jpeg)
            self.phone.publish_play(dict(view="b"*64,sensitive=True,blocked="private"),jpeg)
            packet=send.call_args.args[3]
            self.assertEqual(len(packet),int.from_bytes(packet[:4],"big")+4)
