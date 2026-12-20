"""No real handset or private conversation is required."""
import json
import shlex
import struct
import unittest
from unittest.mock import Mock, patch

import bridge
import handset

PNG = (b'\x89PNG\r\n\x1a\n' + bytes(8) + struct.pack('>II', 720, 1280) + bridge.PNG_END)
BROWSER = "com.example.browser"
ACTIVITY = BROWSER+"/.Browser"
UI = b'''<hierarchy rotation="0">
<node package="com.android.systemui" resource-id="android:id/clock" text="9:51" bounds="[0,0][144,32]" />
<node package="org.biomerte.room" text="private" bounds="[50,50][90,90]" />
<node package="com.example.browser" class="android.widget.EditText" focused="true" text="Search" bounds="[0,32][720,128]"/>
<node package="com.example.browser" content-desc="Reload" bounds="[500,200][580,440]"/>
<node package="com.example.browser" text="Hidden" bounds="[500,1400][580,1500]"/>
</hierarchy>'''


def adb(*args, stdin=None, **kw):
    if args[:3] == ("shell", "dumpsys", "window"):
        return b"  mCurrentFocus=Window{4ad0b5 u0 com.example.browser/.Browser}\n"
    if args[:4] == ("shell", "cmd", "package", "query-activities"):
        return b"org.biomerte.room/.MainActivity\ncom.example.browser/.Browser\ncom.example.browser/.Home\n"
    if args[:2] == ("exec-out", "screencap"):
        return PNG
    if args[:2] == ("exec-out", "uiautomator"):
        return b'<?xml version="1.0" encoding="utf-8"?>'+UI+b"UI hierarchy dumped to: /dev/tty"
    return b""


def state():
    return dict(handset.observation(adb, ACTIVITY, PNG), apps=handset.packages(adb), catalog=[])


def command(target, **args):
    return dict(action="phone", target=target, id="aa", view=state()["view"], input=args)


class AndroidInput(unittest.TestCase):
    def test_inventory_foreground_redaction_and_stale_state(self):
        self.assertEqual(handset.focus(adb), ACTIVITY)
        s = state()
        self.assertEqual(s["apps"], [handset.APP, BROWSER])
        self.assertEqual(s["nodes"], [dict(label="Search", x=500, y=62, editable=True, focused=True),
                                      dict(label="Reload", x=750, y=250, editable=False, focused=False)])
        changed_time = handset.observation(Mock(return_value=UI.replace(b"9:51", b"9:54")), ACTIVITY, PNG)
        self.assertEqual(changed_time["view"], s["view"])
        changed_label = handset.observation(Mock(return_value=UI.replace(b"Reload", b"Stop")), ACTIVITY, PNG)
        self.assertNotEqual(changed_label["view"], s["view"])
        device = Mock()
        with self.assertRaises(handset.Declined):
            handset.perform(device, command("tap", x=500, y=62), changed_label)
        device.assert_not_called()

    def test_sensitive_windows_and_room_messages(self):
        device = Mock(return_value=UI.replace(b'text="Search"', b'password="true" text="secret"'))
        for xml in [device.return_value, b"<bad", b"<!DOCTYPE foo><a/>"]:
            device.return_value = xml
            s = handset.observation(device, ACTIVITY, PNG)
            self.assertTrue(s["sensitive"])
            self.assertEqual(s["nodes"], [])
            with self.assertRaises(handset.Declined):
                handset.perform(device, dict(command("tap", x=200, y=200), view=s["view"]), s)
        device.reset_mock()
        self.assertEqual(handset.observation(device, handset.APP+"/.MainActivity", PNG)["nodes"], [])
        device.assert_not_called()

    def test_dispatch_in_screen_pixels_and_literal_text(self):
        def action(target, **args):
            device = Mock(return_value=b"priority=0 isDefault=false\ncom.example.browser/.Launcher.Green\n")
            s = state()
            s["apps"].append(handset.PLAY)
            handset.perform(device, command(target, **args), s)
            self.assertEqual(device.call_args.args, ("shell", "sh"))
            return shlex.split(device.call_args.kwargs["stdin"].decode())
        self.assertEqual(action("tap", x=1000, y=1000), ["input", "tap", "719", "1279"])
        self.assertEqual(action("hold", x=0, y=0), ["input", "swipe", "0", "0", "0", "0", "850"])
        self.assertEqual(action("swipe", x=0, y=0, x2=500, y2=500),
                         ["input", "swipe", "0", "0", "360", "640", "400"])
        for key, code in handset.KEYS.items():
            self.assertEqual(action(key), ["input", "keyevent", "KEYCODE_"+code])
        text = "O'Neil & $5; (three) #2"
        self.assertEqual(action("type", text=text), ["input", "text", text])
        url = "https://example.com/?q=red&lang=en"
        self.assertEqual(action("browse", url=url)[-1], url)
        self.assertEqual(action("open", package=BROWSER)[-2:], ["-n", BROWSER+"/.Launcher.Green"])
        self.assertEqual(action("store", package=BROWSER)[-3:],
                         ["market://details?id="+BROWSER, "-p", handset.PLAY])

    def test_launcher_result_must_belong_to_the_requested_app(self):
        for result in [b"No activity found", b"com.other/.Launcher", b"com.example.browser/.A; bad"]:
            device = Mock(return_value=result)
            with self.assertRaises(handset.Declined):
                handset.perform(device, command("open", package=BROWSER), state())
            self.assertEqual(device.call_count, 1)

    def test_bad_input_is_not_executed(self):
        device = Mock()
        for cmd in [
            command("tap", x=-1, y=0), command("tap", x=False, y=0), command("tap", x=1001, y=0),
            command("swipe", x=100, y=300), command("open", package="org.not.installed"),
            command("open", package="invalid;name"), command("store", package=BROWSER),
            command("type", text="line\nline"), command("type", text="abc%s"),
            command("type", text="x"*257), command("exec"), command("shell"),
        ] + [command("browse", url=u) for u in (
            "http://example.com", "https://localhost", "https://127.0.0.1", "https://host.local/",
            "intent:foo", "https://example.com:8000", "https://name@foo.example",
            "https://[::1]/", "https://test.example\nnext", "https://test.example\\@local")]:
            with self.subTest(cmd=cmd), self.assertRaises(handset.Declined):
                handset.perform(device, cmd, state())
        device.assert_not_called()


class Controller(unittest.TestCase):
    def setUp(self):
        self.device = bridge.Handset("fake", "redroid")
        self.device.adb = Mock(side_effect=adb)
        self.addCleanup(self.device.worker.shutdown)

    def test_no_unrequested_return_and_screenshot_correlation(self):
        replies = []
        def receive(token, verb, path, body, mime, **kw):
            replies.append((path, body, kw))
            return 200, "application/json", b'{"command":null}'
        with patch.object(bridge, "call", side_effect=receive), patch.object(self.device, "activate") as activate:
            self.device.poll()
            self.assertEqual([x[0] for x in replies], ["/api/screen.png", "/api/handset"])
            snapshot = json.loads(replies[1][1])
            self.assertEqual(snapshot["package"], BROWSER)
            self.assertEqual(snapshot["view"], replies[0][2]["view"])
            activate.assert_not_called()
            self.device.dispatch({"action":"return"}, snapshot, ACTIVITY)
            activate.assert_called_once()

    def test_receipts_do_not_repeat_and_changed_package_rejected(self):
        self.device.post = Mock()
        cmd = command("tap", x=500, y=62)
        self.device.dispatch(cmd, state(), ACTIVITY)
        self.device.dispatch(cmd, state(), ACTIVITY)
        self.assertEqual(self.device.post.call_count, 2)
        self.assertEqual(self.device.receipt, dict(id="aa", ok=True))
        self.assertEqual(sum(b"input tap" in (c.kwargs.get("stdin") or b"")
                             for c in self.device.adb.call_args_list), 1)
        self.device.dispatch(dict(cmd, id="bb"), state(), "org.changed/.Other")
        self.assertFalse(self.device.receipt["ok"])

    def test_install_refreshes_inventory_and_acks_only_after_success(self):
        with patch.object(bridge, "catalog") as catalog:
            catalog.apps.return_value = ["org.example.test"]
            self.device.post = Mock(return_value={"command":None})
            self.device.screen = Mock()
            cmd = command("install", package="org.example.test")
            self.device.dispatch(cmd, dict(state(), catalog=catalog.apps()), ACTIVITY)
            self.device.post.assert_not_called()
            self.device.installing[1].result(timeout=3)
            self.device.poll()
            catalog.install.assert_called_once_with("org.example.test", self.device.adb)
            self.device.post.assert_any_call("/api/ack", {"id":"aa", "ok":True})
            self.assertEqual(self.device.inventory, [handset.APP, BROWSER])

    def test_physical_never_defaults_or_reconfigures_device(self):
        with self.assertRaises(ValueError):
            bridge.Handset("fake", "physical")
        phone = bridge.Handset("fake", "physical", "test-serial")
        self.addCleanup(phone.worker.shutdown)
        self.assertEqual(phone.serial, "test-serial")
        phone.adb = Mock(return_value=b"package:/data/app/test/base.apk")
        with self.assertRaises(RuntimeError):
            phone.provision()
        phone.activate()
        self.assertEqual([c.args[:3] for c in phone.adb.call_args_list], [("shell","sh")])
        phone.post = Mock()
        with patch.object(bridge, "catalog") as catalog, patch.object(handset, "focus", return_value=ACTIVITY):
            phone.dispatch(command("install", package=BROWSER), dict(state(), catalog=[BROWSER]), ACTIVITY)
            self.assertFalse(phone.receipt["ok"])
            catalog.install.assert_not_called()
