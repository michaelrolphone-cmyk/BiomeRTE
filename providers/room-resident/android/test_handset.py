"""No real handset or private conversation is required."""
import json
import shlex
import shutil
import struct
import subprocess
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
<node package="com.example.browser" class="android.widget.EditText" focused="true" text="Search" showing-hint="false" bounds="[0,32][720,128]"/>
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
        self.assertEqual(s["nodes"], [dict(label="Search", x=500, y=62, editable=True, focused=True,
                                           bounds=[0,25,1000,100], showingHint=False, editorState="text", textUnits=6),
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

    def test_incidental_system_status_changes_do_not_change_the_ui(self):
        status = b'<node package="com.android.systemui" resource-id="android:id/battery" text="66%" bounds="[0,0][50,90]"/>'
        xml = UI.replace(b'</hierarchy>', status+b'</hierarchy>')
        frame=handset.observation(Mock(return_value=xml),ACTIVITY,PNG)
        update=handset.observation(Mock(return_value=xml.replace(b"66%",b"65%")),ACTIVITY,
                                   PNG[:24]+b"animated pixels"+bridge.PNG_END)
        self.assertEqual(frame["view"], update["view"])
        self.assertEqual(frame["surface"], update["surface"])
        changed=handset.observation(Mock(return_value=xml),BROWSER+"/.Other",PNG)
        self.assertNotEqual(frame["surface"], changed["surface"])
        moved=handset.observation(Mock(return_value=xml.replace(b"[580,440]",b"[580,640]")),ACTIVITY,PNG)
        self.assertNotEqual(frame["view"], moved["view"])

    def test_private_authentication_and_transient_ui_failure_are_distinct(self):
        device=Mock(return_value=UI)
        for component in ("com.google.android.gms/.auth.login.LoginActivity",
                          "com.android.settings/.accounts.AddAccountSettings"):
            state=handset.observation(device,component,None)
            self.assertTrue(state['sensitive'])
            self.assertEqual(state['blocked'],'authentication')
            self.assertFalse(state['nodes'])
        device.assert_not_called()
        # The original fixture had an explicit false hint bit: that is an
        # ordinary typed string, not evidence of an authentication prompt.
        device.return_value=UI.replace(b"Search",b"Email or phone")
        self.assertFalse(handset.observation(device,ACTIVITY,PNG)["sensitive"])
        device.return_value=device.return_value.replace(b'showing-hint="false"',b'showing-hint="true"')
        self.assertEqual(handset.observation(device,ACTIVITY,PNG)['blocked'],'private')
        device.return_value=b"ERROR: could not get idle state"
        self.assertEqual(handset.observation(device,ACTIVITY,PNG)['blocked'],'unavailable')

    def test_long_app_hierarchies_keep_late_controls_and_redact_hidden_secrets(self):
        boxes=b"".join(b'<node resource-id="layout%d" bounds="[0,0][50,20]"/>' % n for n in range(60))
        node=b'<node clickable="true" text="Install" bounds="[100,20][600,120]"/>'
        xml=b'<hierarchy>'+boxes+node+b'</hierarchy>'
        rows,private=handset.hierarchy(xml,720,1280)
        self.assertFalse(private)
        self.assertEqual(len(rows),48)
        self.assertEqual(rows[0]['label'],'Install')
        secret=xml.replace(b'</hierarchy>',b'<node password="true"/></hierarchy>')
        self.assertEqual(handset.hierarchy(secret,720,1280),([],True))

    def test_controls_keep_focus_accessible_names_and_state(self):
        boxes = b"".join(b'<node clickable="true" resource-id="x%d" bounds="[0,0][34,20]"/>'
                         % n for n in range(60))
        xml = b'<hierarchy>'+boxes+b"""
            <node text="   " content-desc="Profile" selected="true" clickable="true"
                bounds="[100,1150][200,1200]"/>
            <node text="Visible" checkable="true" checked="false" bounds="[60,60][160,90]"/>
            <node text="Other" checked="true" bounds="[10,300][90,400]"/>
            <node text="Alice" bounds="[40,400][650,550]"/>
            <node class="android.widget.EditText" text="Alice" content-desc="Name"
                focused="true" bounds="[40,400][650,550]"/>
            <node editable="true" resource-id="example:id/x47c" bounds="[0,60][80,90]"/>
            </hierarchy>"""
        rows, private = handset.hierarchy(xml, 720, 1280)
        self.assertFalse(private)
        self.assertTrue(rows[0]["focused"])
        named = {r["label"]:r for r in rows}
        self.assertEqual(named["Alice"]["hint"], "Name")
        self.assertEqual(named["Alice"]["bounds"], [56,312,903,430])
        self.assertEqual(named["Profile"]["bounds"], [139,898,278,938])
        self.assertEqual(sum(r["label"]=="Alice" for r in rows), 1)
        self.assertTrue(named["Profile"]["clickable"])
        self.assertTrue(named["Profile"]["selected"])
        self.assertFalse(named["Visible"]["checked"])
        self.assertNotIn("checked", named["Other"])
        self.assertIn("Text field", named)
        for secret in (b'hint="Password"', b'hint-text="Passcode"', b'content-desc="Verification code"'):
            self.assertEqual(handset.hierarchy(xml.replace(b'content-desc="Name"', secret),
                                               720, 1280), ([], True))

    def test_replace_capability_tracks_actual_enrolled_native_transport(self):
        class Phone:
            mode = 'play'
            physical = False
            capture_stream = Mock()
            def adb(self, *args, **kw):
                if args == ('shell','getprop','ro.build.version.sdk'):
                    raise AssertionError("No unsupported SDK guess")
                return adb(*args, **kw)
        p=Phone()
        self.assertTrue(handset.observation(p.adb,ACTIVITY,PNG)["canReplace"])
        p.mode,p.physical='physical',True
        self.assertTrue(handset.observation(p.adb,ACTIVITY,PNG)["canReplace"])
        p.physical=False
        self.assertFalse(handset.observation(p.adb,ACTIVITY,PNG)["canReplace"])
        p.physical=True
        p.capture_stream=None
        self.assertFalse(handset.observation(p.adb,ACTIVITY,PNG)["canReplace"])
        self.assertNotIn("canReplace",handset.observation(p.adb,"com.google.android.gms/.Login",None))
        self.assertFalse(state()["canReplace"])


    def test_tiktok_button_count_keeps_accessible_action_and_checked_state(self):
        xml = b'''<hierarchy>
            <node package="com.zhiliaoapp.musically" clickable="true" checkable="true"
                  checked="false" text="3.1K" content-desc="Like video" bounds="[620,600][712,690]"/>
            <node package="com.zhiliaoapp.musically" editable="true" clickable="true"
                  text="33" content-desc="Caption" bounds="[120,600][420,690]"/>
            </hierarchy>'''
        rows, private = handset.hierarchy(xml, 720, 1280)
        self.assertFalse(private)
        self.assertEqual([n["label"] for n in rows], ["33", "Like video"])
        self.assertFalse(rows[1]["checked"])

    def test_native_hint_bit_distinguishes_identical_editor_labels(self):
        def row(flag):
            xml=b'<hierarchy><node package="com.example.browser" class="android.widget.EditText" focused="true" text="Message..." hint="Message..." '+flag+b' bounds="[0,32][720,128]"/></hierarchy>'
            return handset.hierarchy(xml,720,1280)[0][0]
        blank=row(b'showing-hint="true"')
        typed=row(b'showing-hint="false"')
        ambiguous=row(b'')
        self.assertEqual(blank["label"],typed["label"])
        self.assertEqual(blank["hint"],typed["hint"])
        self.assertEqual((blank["editorState"],blank["textUnits"],blank["showingHint"]),("empty",0,True))
        self.assertEqual((typed["editorState"],typed["textUnits"],typed["showingHint"]),("text",10,False))
        self.assertEqual(ambiguous["editorState"],"unknown")
        self.assertNotIn("textUnits",ambiguous)
        self.assertNotIn("showingHint",ambiguous)
        # Neither a blank hint nor an unknown fallback may authorize Ctrl+A.
        s=dict(state(),device="play",physical=False,canReplace=True)
        device=Mock()
        for field in (blank,ambiguous):
            with self.assertRaises(handset.Declined):
                handset.select_field(device,s,field)
        device.assert_not_called()

    def test_replace_verifies_selected_span_and_never_deletes_or_appends(self):
        s = dict(state(), device="play", physical=False, canReplace=True)
        text = "O'Neil & Co. $3"
        cmd = command("replace", text=text)
        xml = UI
        select = b""
        offsets = b"0 6\n"
        writes = []

        def device(*args, stdin=None, **kw):
            if args[:3] == ("shell", "input", "keycombination"):
                self.assertEqual(args[3:], ("KEYCODE_CTRL_LEFT", "KEYCODE_A"))
                return select
            if args[:2] == ("exec-out", "uiautomator"):
                return xml
            if args == ("shell", "sh"):
                if stdin.startswith(b"dumpsys input_method | sed "):
                    return offsets
                writes.append(shlex.split(stdin.decode()))
                return b""
            return adb(*args, **kw)

        handset.perform(device, cmd, s)
        self.assertEqual(writes, [["input", "text", text]])
        writes.clear()
        for offsets in (b"", b"0 5", b"3 6", b"6 6", b"0 6\n0 6\n"):
            with self.subTest(offsets=offsets), self.assertRaises(handset.Declined):
                handset.perform(device, cmd, s)
        offsets = b"0 6\n"
        for xml in (UI.replace(b"Search", b"Change"), UI.replace(b"Search", b"Password"),
                    UI.replace(b'focused="true"', b'focused="false"')):
            with self.assertRaises(handset.Declined):
                handset.perform(device, cmd, s)
        xml = UI
        select = b"Unknown command: keycombination"
        with self.assertRaises(handset.Declined):
            handset.perform(device, cmd, s)
        self.assertEqual(writes, [])

    def test_invalid_replacement_does_not_even_select(self):
        device = Mock()
        cmd = command("replace", text="New name")
        s = dict(state(), device="play", physical=False, canReplace=True)
        for invalid in (dict(s,device='physical'), dict(s,physical=True), dict(s,sensitive=True),
                        dict(s,canReplace=False), dict(s,nodes=s["nodes"]*2), dict(s,nodes=[]),
                        dict(s,view="b"*64), dict(s,nodes=[dict(s["nodes"][0], textUnits=0)])):
            with self.assertRaises(handset.Declined):
                handset.perform(device, cmd, invalid)
        for value in ("", "foo\nbar", "%s", 23):
            with self.assertRaises(handset.Declined):
                handset.perform(device, command("replace", text=value), s)
        device.assert_not_called()

    def test_literal_play_editor_preserves_unicode_without_shell(self):
        class Phone:
            mode = "play"
            physical = False
            capture_stream = Mock()
            def adb(self, *args, **kwargs):
                raise AssertionError("literal input must not reach shell")
        phone = Phone()
        s = dict(state(), device="play", physical=False, canReplace=True)
        s["nodes"] = [dict(n, editorState="text") if n.get("editable") else n for n in s["nodes"]]
        field = next(n for n in s["nodes"] if n["editable"] and n["focused"])
        text = "It’s café ✨ 🧑‍🎨 100%s\n\t"+ "長✨"*700
        with patch.object(handset, "same_foreground", return_value=ACTIVITY):
            handset.perform(phone.adb, command("type", text=text), s)
            handset.perform(phone.adb, command("replace", text=text), s)
        self.assertEqual(phone.capture_stream.edit_text.call_args_list[0].args,
                         (ACTIVITY, field, text, False))
        self.assertEqual(phone.capture_stream.edit_text.call_args_list[1].args,
                         (ACTIVITY, field, text, True))

    def test_editor_worker_keeps_polling_and_acknowledges_only_observed_result(self):
        phone=bridge.Handset("test","play","emulator-5580")
        phone.capture_stream=Mock()
        phone.adb=Mock()
        phone.acknowledge=Mock()
        phone.refresh_at=float("inf")
        phone.worker.shutdown(wait=False)
        job=Mock()
        job.done.return_value=False
        phone.worker=Mock()
        phone.worker.submit.return_value=job
        s=dict(state(),device="play",physical=False)
        cmd=command("type",text="Neutral ✨")
        with patch.object(handset,"focus",return_value=ACTIVITY):
            phone.dispatch(cmd,s,ACTIVITY)
        self.assertEqual(phone.editing[0],cmd['id'])
        phone.acknowledge.assert_not_called()
        phone.capture_stream=None
        phone.poll_snapshot=Mock()
        phone.poll()
        phone.poll_snapshot.assert_called_once()
        phone.acknowledge.assert_not_called()
        job.done.return_value=True
        job.result.return_value=None
        phone.poll()
        self.assertIsNone(phone.editing)
        self.assertEqual(phone.receipt,dict(id=cmd["id"],ok=True))
        phone.acknowledge.assert_called_once()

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
        self.assertEqual(action("store", text="Music & News")[-3:],
                         ["https://play.google.com/store/search?q=Music+%26+News&c=apps", "-p", handset.PLAY])
        for bad in [dict(text=""),
                    dict(text="abc",package=BROWSER)]:
            s=state()
            s['apps'].append(handset.PLAY)
            device=Mock()
            with self.assertRaises(handset.Declined):
                handset.perform(device,command("store",**bad),s)
            device.assert_not_called()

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
            command("type", text="\x00"), command("exec"), command("shell"),
        ] + [command("browse", url=u) for u in (
            "http://example.com", "https://localhost", "https://127.0.0.1", "https://host.local/",
            "intent:foo", "https://example.com:8000", "https://name@foo.example",
            "https://[::1]/", "https://test.example\nnext", "https://test.example\\@local")]:
            with self.subTest(cmd=cmd), self.assertRaises(handset.Declined):
                handset.perform(device, cmd, state())
        device.assert_not_called()


class TikTokComposer(unittest.TestCase):
    def setUp(self):
        self.name = handset.TIKTOK[0]
        self.media = "ab"*16 + ".jpg"
        self.state = dict(state(), device="play", physical=False, canCompose=True,
                          apps=[handset.APP, handset.PLAY, self.name])
        self.cmd = command("compose", package=self.name, media=self.media)
        self.row = b"Row: 0 _id=456\n"
        self.user = b"0\n"
        self.status = b"Status: ok\n"
        self.commands = []

    def device(self, *args, stdin=None, **kw):
        if args == ("shell", "am", "get-current-user"):
            return self.user
        if args == ("shell", "sh"):
            argv = shlex.split(stdin.decode())
            self.commands.append(argv)
            return self.row if argv[0] == "content" else self.status
        return adb(*args, **kw)

    def test_only_one_room_uri_scoped_to_installed_tiktok_for_both_types(self):
        for name, suffix, collection, mime in [(self.name, ".jpg", "images", "image/jpeg"),
                                               (handset.TIKTOK[1], ".mp4", "video", "video/mp4")]:
            self.commands.clear()
            filename = "ba"*16 + suffix
            result = handset.perform(self.device, command("compose", package=name, media=filename),
                                     dict(self.state, apps=[name]))
            self.assertEqual(result, name)
            query, launch = self.commands
            base = f"content://media/external_primary/{collection}/media"
            self.assertEqual(query[:-1], ["content", "query", "--user", "0", "--uri", base,
                                          "--projection", "_id", "--where"])
            for constraint in (f"_display_name='{filename}'", "relative_path='DCIM/Room/'",
                               f"mime_type='{mime}'", "_size>0", "is_pending=0", "is_trashed=0"):
                self.assertIn(constraint, query[-1])
            self.assertEqual(launch, ["am", "start", "-W", "--user", "0", "-a",
                                      "android.intent.action.SEND", "-p", name, "-t", mime,
                                      "-d", base+"/456", "--eu", "android.intent.extra.STREAM",
                                      base+"/456", "--grant-read-uri-permission"])

    def test_rejects_wrong_device_package_view_and_filename_before_adb(self):
        device = Mock()
        for fields in (dict(device="redroid"), dict(physical=True), dict(canCompose=False),
                       dict(sensitive=True), dict(view="f"*64), dict(apps=[handset.PLAY])):
            with self.assertRaises(handset.Declined):
                handset.perform(device, self.cmd, dict(self.state, **fields))
        for patch in [dict(media=x) for x in (
                None, "abc.jpg", "../"+self.media, self.media+"\n", self.media+"';",
                self.media.upper(), "content://media/external/images/media/5", "a"*32+".png")
                ] + [dict(package=handset.PLAY), dict(caption="post"), dict(uri="file:///private")]:
            with self.assertRaises(handset.Declined):
                handset.perform(device, dict(self.cmd, input=dict(self.cmd["input"], **patch)), self.state)
        device.assert_not_called()

    def test_missing_duplicate_or_untrusted_media_never_starts_an_activity(self):
        for self.row in (b"", b"No result found.", b"Row: 0 _id=7\nRow: 1 _id=8",
                         b"Row: 0 _id=0", b"Row: 0 _id=5; echo bad"):
            with self.assertRaises(handset.Declined):
                handset.perform(self.device, self.cmd, self.state)
        self.row = b"Row: 0 _id=5"
        self.user = b"10"
        with self.assertRaises(handset.Declined):
            handset.perform(self.device, self.cmd, self.state)
        self.user = b"0"
        with patch.object(handset, "focus", return_value="other.app/.Main"), self.assertRaises(handset.Declined):
            handset.perform(self.device, self.cmd, self.state)
        self.assertTrue(all(cmd[0] == "content" for cmd in self.commands))

    def test_receipt_requires_success_and_foreground_and_never_repeats_share(self):
        phone = bridge.Handset("fake", "play", "emulator-5558")
        self.addCleanup(phone.worker.shutdown)
        phone.adb = self.device
        phone.post = Mock(side_effect=[OSError("lost receipt"), {}, {}, {}])
        with patch.object(handset, "focus", side_effect=[ACTIVITY, ACTIVITY, self.name+"/.Editor"]):
            with self.assertRaises(OSError):
                phone.dispatch(self.cmd, self.state, ACTIVITY)
            phone.dispatch(self.cmd, self.state, ACTIVITY)
        self.assertTrue(phone.receipt["ok"])
        self.assertEqual(len(self.commands), 2)
        with patch.object(bridge.time, "sleep"):
            phone.dispatch(dict(self.cmd, id="bb"), self.state, ACTIVITY)
        self.assertFalse(phone.receipt["ok"])
        self.status = b"Permission Denial"
        phone.dispatch(dict(self.cmd, id="cc"), self.state, ACTIVITY)
        self.assertFalse(phone.receipt["ok"])

    def test_capability_is_derived_from_local_bridge_and_installed_inventory(self):
        for mode, serial, installed, private, expected in [
                ("play", "emulator-5558", True, False, True),
                ("play", "emulator-5558", False, False, False),
                ("play", "emulator-5558", True, True, False),
                ("physical", "usb", True, False, False), ("redroid", None, True, False, False)]:
            phone = bridge.Handset("fake", mode, serial)
            self.addCleanup(phone.worker.shutdown)
            phone.adb = self.device
            phone.post = Mock(return_value={})
            phone.publish_play = Mock(return_value={})
            phone.screen = Mock()
            apps = [self.name] if installed else []
            component = "com.google.android.gms/.Login" if private else ACTIVITY
            with patch.object(handset, "packages", return_value=apps), patch.object(
                    handset, "focus", return_value=component):
                phone.poll()
            actual=phone.publish_play.call_args.args[0] if mode=="play" else phone.post.call_args.args[1]
            self.assertIs(actual["canCompose"],expected)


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
        with patch.object(bridge, "call", side_effect=receive), patch.object(self.device, "open_room") as activate:
            self.device.poll()
            self.assertEqual([x[0] for x in replies], ["/api/screen.png", "/api/handset"])
            snapshot = json.loads(replies[1][1])
            self.assertEqual(snapshot["package"], BROWSER)
            self.assertEqual(snapshot["view"], replies[0][2]["view"])
            activate.assert_not_called()
            self.device.dispatch({"action":"return"}, snapshot, ACTIVITY)
            activate.assert_not_called()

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

    def test_play_search_requires_real_foreground_and_retries_only_receipt(self):
        self.device.post = Mock()
        s=state()
        s['apps'].append(handset.PLAY)
        cmd=command('store',text='Notes')
        with patch.object(bridge.time,'sleep'), patch.object(handset,'focus',
                side_effect=[ACTIVITY,ACTIVITY,handset.PLAY+'/.Main']):
            self.device.dispatch(cmd,s,ACTIVITY)
        self.assertTrue(self.device.receipt['ok'])
        self.assertEqual(self.device.refresh_at,0)
        self.device.post.side_effect=[OSError('lost receipt'),{}]
        with patch.object(bridge.time,'sleep'), patch.object(handset,'focus',return_value=ACTIVITY):
            with self.assertRaises(OSError):
                self.device.dispatch(dict(cmd,id="bb"),s,ACTIVITY)
            self.assertTrue(self.device.pending)
            self.device.dispatch(dict(cmd,id="bb"),s,ACTIVITY)
        self.assertFalse(self.device.receipt['ok'])
        self.assertIn('foreground',self.device.receipt['error'])
        inputs=[c.kwargs.get("stdin") for c in self.device.adb.call_args_list if c.args==('shell','sh')]
        self.assertEqual(len(inputs),2)

    def test_play_serial_guard_and_account_screen_are_private(self):
        for serial in (None, "emulator-5553", "emulator-5586", "emulator-5557", "127.0.0.1:5555", "physical"):
            with self.assertRaises(ValueError):
                bridge.Handset("fake","play",serial)
        phone=bridge.Handset("fake","play","emulator-5558")
        self.addCleanup(phone.worker.shutdown)
        self.assertFalse(phone.physical)
        self.assertEqual(phone.serial,'emulator-5558')
        phone.adb=Mock(side_effect=adb)
        phone.open_room()
        actions=[c.args for c in phone.adb.call_args_list]
        self.assertFalse(any('dismiss-keyguard' in args or 'grant' in args for args in actions))
        self.assertIn(b'--es camera room',phone.adb.call_args.kwargs['stdin'])
        phone.capture=Mock()
        phone.screen=Mock()
        phone.publish_play=Mock(return_value={'command':None})
        with patch.object(handset,'focus',return_value='com.google.android.gms/.auth.LoginActivity'):
            phone.poll()
        phone.capture.assert_not_called()
        phone.screen.assert_not_called()
        snapshot,frame=phone.publish_play.call_args.args
        self.assertIsNone(frame)
        self.assertEqual(snapshot["device"],"play")
        self.assertEqual(snapshot["blocked"],"authentication")
        self.assertEqual(snapshot["nodes"],[])

    def test_large_phone_frame_without_encoder_still_publishes_accessible_controls(self):
        frame=PNG[:-len(bridge.PNG_END)]+bytes(bridge.DISPLAY_LIMIT)+bridge.PNG_END
        self.device.post=Mock(return_value={'command':None})
        self.device.screen=Mock()
        with patch.object(self.device,'capture',return_value=frame),patch.object(
                bridge.subprocess,'run',side_effect=FileNotFoundError):
            self.device.poll()
        self.device.screen.assert_not_called()
        snapshot=self.device.post.call_args.args[1]
        self.assertNotEqual(snapshot['view'],state()['view'])
        self.assertEqual(snapshot['nodes'],state()['nodes'])
        self.assertEqual(snapshot['width'],720)

    @unittest.skipUnless(shutil.which('ffmpeg'),'FFmpeg is optional')
    def test_large_phone_frame_is_scaled_for_preview_only(self):
        png=subprocess.check_output(['ffmpeg','-nostdin','-loglevel','error','-f','lavfi','-i',
              'color=red:s=1440x2880','-frames:v','1','-c:v','png','-threads','1','-f','image2pipe','-'])
        # Force the oversized branch with a low threshold on this simple solid frame.
        with patch.object(bridge,'DISPLAY_LIMIT',len(png)-1):
            preview=bridge.display_frame(png)
        self.assertEqual(struct.unpack('>II',preview[16:24]), (640,1280))
        s=handset.observation(adb,ACTIVITY,png)
        self.assertEqual(handset.position(dict(x=1000,y=1000),'',s),['1439','2879'])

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
        phone.open_room()
        self.assertEqual([c.args[:3] for c in phone.adb.call_args_list], [("shell","sh")])
        phone.post = Mock()
        with patch.object(bridge, "catalog") as catalog, patch.object(handset, "focus", return_value=ACTIVITY):
            phone.dispatch(command("install", package=BROWSER), dict(state(), catalog=[BROWSER]), ACTIVITY)
            self.assertFalse(phone.receipt["ok"])
            catalog.install.assert_not_called()
