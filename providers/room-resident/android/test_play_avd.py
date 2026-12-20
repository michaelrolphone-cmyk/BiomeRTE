"""Hardware-independent checks on the Apple Silicon Android Play launcher."""
import json
import os
import plistlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import play_avd as play


class PlayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.apk = self.home / "Room local.apk"
        self.apk.write_bytes(b"signed APK")
        self.a = play.parse(["verify", "--data", str(self.home/"data"),
                             "--sdk", str(self.home/"Android sdk"), "--apk", str(self.apk)])
        self.a.avds.mkdir(parents=True)
        self.plist = self.home / "launch-agent.plist"
        quiet = patch.object(play, "print", create=True)
        quiet.start()
        self.addCleanup(quiet.stop)
        p = patch.object(play, "PLIST", self.plist)
        p.start()
        self.addCleanup(p.stop)

    def create_avd(self):
        a = self.a
        a.device.mkdir()
        (a.avds / (a.name + ".ini")).write_text("path=" + str(a.device) + "\n")
        (a.device / "config.ini").write_text(
            "tag.id=google_apis_playstore\nabi.type = arm64-v8a\nimage.sysdir.1=" +
            a.image.replace(";", "/") + "/\n")

    def test_official_image_and_no_headless_camera_hardware(self):
        a = self.a
        self.assertEqual(a.image, "system-images;android-35;google_apis_playstore;arm64-v8a")
        self.assertEqual(play.missing(a), ["platform-tools", "emulator", a.image])
        cmd = play.command(a)
        self.assertEqual(cmd[1:5], ["-avd", "BiomeRoomPlay35", "-port", "5580"])
        self.assertIn("-no-window", cmd)
        self.assertIn("-no-snapshot", cmd)
        for bad in ("-wipe-data", "-writable-system", "webcam0"):
            self.assertNotIn(bad, cmd)
        a.action = "owner"
        self.assertNotIn("-no-window", play.command(a))
        with patch.object(play.sys, "stderr"), self.assertRaises(SystemExit):
            play.parse(["run", "--console-port", "5579"])

    def test_waits_for_both_console_ports_and_never_displaces_a_listener(self):
        busy = OSError(play.errno.EADDRINUSE, "busy")
        with patch.object(play.socket, "socket") as sock, patch.object(play.time, "sleep") as sleep:
            bind = sock.return_value.__enter__.return_value.bind
            bind.side_effect = [None, busy, None, None]
            play.ensure_ports(self.a)
            self.assertEqual([c.args[0][1] for c in bind.call_args_list], [5580,5581,5580,5581])
            sleep.assert_called_once_with(1)
            bind.side_effect = busy
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                play.ensure_ports(self.a)
            self.assertEqual(sleep.call_count, 46)
            bind.side_effect = PermissionError()
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                play.ensure_ports(self.a)
            self.assertEqual(sleep.call_count, 46)

    def test_environment_never_uses_remote_adb(self):
        with patch.dict(os.environ, {"ADB_SERVER_SOCKET":"tcp:host:5037", "ANDROID_SERIAL":"foreign"}), \
                patch.object(play.bridge, "HOST_PORT", None):
            play.configure(self.a)
            self.assertNotIn("ADB_SERVER_SOCKET", os.environ)
            self.assertNotIn("ANDROID_SERIAL", os.environ)
            self.assertEqual(os.environ["ANDROID_AVD_HOME"], str(self.a.avds))
            self.assertEqual(os.environ["PATH"].split(os.pathsep)[0], str(self.a.sdk/"platform-tools"))

    def test_sdk_installs_do_not_accept_licenses_or_claim_skipped_package(self):
        with patch.dict(os.environ), patch.object(play,"java_home",return_value=self.home), \
                patch.object(play, "tool", return_value="sdkmanager"), patch.object(
                play.subprocess, "run", return_value=Mock(returncode=0)) as run:
            with self.assertRaisesRegex(RuntimeError, "SDK incomplete"):
                play.prepare(self.a)
            run.assert_called_once()
            self.assertIn(self.a.image, run.call_args.args[0])
            self.assertIs(run.call_args.kwargs["stdin"], play.subprocess.DEVNULL)
            self.assertNotIn("input", run.call_args.kwargs)
            self.assertFalse(self.a.device.exists())

    def test_jdk_detection_skips_blank_java_properties(self):
        (self.home/"bin").mkdir()
        (self.home/"bin/javac").touch(mode=0o700)
        raw = f"java.home = {self.home}\nempty = \njava.specification.version = 25\nos.arch = aarch64\n"
        with patch.object(play.shutil, "which", return_value="/usr/bin/java"), patch.object(
                play.subprocess, "run", return_value=Mock(returncode=0,stderr=raw)) as cmd:
            self.assertEqual(play.java_home(), self.home)
            cmd.return_value.stderr = raw.replace("aarch64", "x86_64")
            with self.assertRaises(RuntimeError):
                play.java_home()

    def test_explicit_license_scope_and_exact_sdk_prompt(self):
        with patch.object(play.sys, "stderr"), self.assertRaises(SystemExit):
            play.parse(["verify", "--accept-sdk-terms"])
        text = "Terms and Conditions\n\nApproved sample text."
        prompt = "License android-sdk-license:\n--------\n" + text + "\n-------\nAccept? (y/N): "
        with patch.dict(play.AGREEMENTS, {"android-sdk-license":play.fingerprint(text)},clear=True):
            selected = {"android-sdk-license"}
            child = [play.sys.executable, "-c",
                     f"import sys; print({prompt!r},end='',flush=True); sys.exit(0 if input()=='y' else 1)"]
            self.assertEqual(play.approved_install(child, selected), 0)
            self.assertEqual(selected,set())
            for changed in (prompt, prompt.replace("sample","additional"), prompt.replace("sdk-", "other-")):
                with self.assertRaises(RuntimeError):
                    play.prompt_id(changed.encode(), set() if changed==prompt else set(play.AGREEMENTS))

    def test_disallow_incorrect_archive(self):
        with patch.object(play, "fetch", side_effect=lambda path,limit,dest:dest.write_bytes(b"bad")):
            with self.assertRaisesRegex(RuntimeError,"pinned"):
                play.bootstrap(self.a)
        self.assertFalse((self.a.sdk/"cmdline-tools/latest").exists())

    def test_official_download_and_review_before_install(self):
        a=self.a
        def package(path, key):
            return (f'<remotePackage path="{path}"><channelRef ref="channel-0"/>'
                    f'<uses-license ref="{key}"/></remotePackage>')
        repo=play.ET.fromstring(
            '<r><license id="android-sdk-license">SDK</license>'
            +package("platform-tools","android-sdk-license")+package("emulator","android-sdk-license")+
            f'<remotePackage path="cmdline-tools;latest"><uses-license ref="android-sdk-license"/>'
            f'<archive><complete><url>{play.TOOLS_ZIP}</url><size>{play.TOOLS_SIZE}</size>'
            f'<checksum>{play.TOOLS_SHA1}</checksum></complete></archive></remotePackage></r>')
        images=play.ET.fromstring('<r><license id="android-sdk-arm-dbt-license">ARM</license>'
                                   + package(a.image,"android-sdk-arm-dbt-license") + '</r>')
        approved={"android-sdk-license":play.fingerprint("SDK"),
                  "android-sdk-arm-dbt-license":play.fingerprint("ARM")}
        with patch.dict(play.AGREEMENTS,approved,clear=True), patch.object(
                play, "metadata",side_effect=[repo,images,repo,images]), patch.object(
                play, "bootstrap") as boot, patch.object(play, "approved_install") as accept:
            play.show_terms(a)
            self.assertIn("ARM",(a.root/"sdk-terms.txt").read_text())
            boot.assert_not_called()
            accept.assert_not_called()
            images.find("license").text="changed"
            with self.assertRaisesRegex(RuntimeError,"agreement changed"):
                play.agreements(a)

    def test_license_flag_is_limited_to_required_packages(self):
        a=self.a
        a.accept_sdk_terms=True
        self.create_avd()
        with patch.dict(os.environ), patch.object(play,"java_home",return_value=self.home), \
                patch.object(play,"agreements",return_value=play.AGREEMENTS), \
                patch.object(play,"tool",side_effect=[None,"sdkmanager"]), \
                patch.object(play,"bootstrap") as boot, patch.object(play,"missing",side_effect=[[a.image],[]]), \
                patch.object(play,"approved_install",return_value=0) as install:
            play.prepare(a)
            boot.assert_called_once_with(a)
            cmd,allowed=install.call_args.args
            self.assertEqual(allowed,{"android-sdk-arm-dbt-license"})
            self.assertEqual(cmd,["sdkmanager","--sdk_root="+str(a.sdk),"--channel=0",a.image])

    def test_duplicate_prepare_preserves_existing_user_data_and_rejects_foreign_images(self):
        self.create_avd()
        user = self.a.device/"userdata-qemu.img"
        user.write_bytes(b"user-data")
        with patch.object(play, "missing", return_value=[]), patch.object(play.subprocess, "run") as run:
            play.prepare(self.a)
            config = self.a.device/"config.ini"
            config.write_text(config.read_text().replace("google_apis_playstore", "google_apis"))
            with self.assertRaisesRegex(RuntimeError,"Wrong AVD"):
                play.prepare(self.a)
            self.assertEqual(user.read_bytes(), b"user-data")
            run.assert_not_called()

    def test_private_profile_lock(self):
        with play.exclusive(self.a):
            with self.assertRaisesRegex(RuntimeError, "already in use"):
                with play.exclusive(self.a):
                    self.fail()

    def test_selected_identity_and_registration(self):
        phone = play.physical.USB("fake", "play", self.a.serial)
        self.addCleanup(phone.worker.shutdown)
        self.assertFalse(phone.physical)
        self.assertEqual(phone.serial, "emulator-5580")
        phone.adb = Mock(return_value=b"another_avd\nOK\n")
        with self.assertRaises(RuntimeError):
            play.selected(phone, self.a)
        phone.adb.return_value = b"BiomeRoomPlay35\nOK\n"
        play.selected(phone, self.a)
        with patch.object(play.handset, "packages", return_value=["com.google.android.gms"]):
            with self.assertRaisesRegex(RuntimeError, "Play Store"):
                play.check_play(phone)
        with patch.object(play.handset, "packages", return_value=[play.handset.PLAY]):
            phone.adb.side_effect = [b"package:/vendor/GMS.apk", b"com.android.vending/.Market",
                                     b"Success", b"package:/data/Room.apk", b"", b""]
            play.provision(phone, self.a)
            phone.adb.assert_any_call("install", "-r", str(self.apk), timeout=150)
            phone.adb.side_effect = [b"package:/vendor/GMS.apk", b"not.a.store/Fake"]
            with self.assertRaisesRegex(RuntimeError, "market listing"):
                play.check_play(phone)

    def test_cold_boot_waits_for_play_but_never_retries_wrong_device(self):
        proc = Mock()
        proc.poll.return_value = None
        stop = Mock()
        stop.is_set.return_value = False
        phone = Mock()
        with patch.object(play, "selected") as identity, patch.object(play, "check_play") as check:
            phone.locked.side_effect = [True,False]
            check.side_effect = [RuntimeError("starting"), None, None]
            play.await_play(phone, self.a, proc, stop)
            self.assertEqual(stop.wait.call_count, 2)
            self.assertEqual(identity.call_count, 3)
            identity.side_effect = RuntimeError("wrong device")
            with self.assertRaisesRegex(RuntimeError, "wrong device"):
                play.await_play(phone, self.a, proc, stop)
            self.assertEqual(check.call_count, 3)
            identity.side_effect = None
            check.side_effect = RuntimeError("missing store")
            with patch.object(play.time, "monotonic", side_effect=[0,80]), self.assertRaisesRegex(RuntimeError, "missing store"):
                play.await_play(phone, self.a, proc, stop)

    def test_verify_and_owner_never_pair_or_start_the_relay(self):
        self.create_avd()
        proc = Mock()
        with patch.object(play.signal, "signal"), patch.object(play, "booted"), patch.object(play, "await_play") as ready, \
                patch.object(play, "ensure_ports"), patch.object(play, "serve") as serve, \
                patch.object(play.physical, "secret") as token, patch.object(play, "provision") as install, \
                patch.object(play.subprocess, "Popen", return_value=proc):
            proc.poll.return_value = None
            play.start(self.a)
            self.assertTrue(play.verified(self.a))
            proc.terminate.assert_called_once()
            self.a.action = "owner"
            proc.poll.return_value = 0
            play.start(self.a)
            serve.assert_not_called()
            token.assert_not_called()
            install.assert_called_once()
            ready.assert_called_once()
            self.apk.write_bytes(b"different version")
            self.assertFalse(play.verified(self.a))

    def test_no_automatic_docker_takeover(self):
        with patch.object(play, "launch") as launch:
            with self.assertRaisesRegex(RuntimeError, "verify"):
                play.install(self.a)
            self.create_avd()
            self.a.receipt.write_text(json.dumps(play.manifest(self.a)))
            self.plist.write_bytes(plistlib.dumps(dict(Label=play.LABEL, ProgramArguments=["mac.sh"])))
            with patch.object(play, "state", return_value={}):
                with self.assertRaisesRegex(RuntimeError, "replace-docker"):
                    play.install(self.a)
            launch.assert_not_called()

    def test_failed_boot_restores_previous_agent(self):
        self.create_avd()
        a = self.a
        a.receipt.write_text(json.dumps(play.manifest(a)))
        a.replace_docker = True
        original = plistlib.dumps(dict(Label=play.LABEL, ProgramArguments=["mac.sh"]))
        self.plist.write_bytes(original)
        with patch.object(play, "state", return_value={"online":False}), \
                patch.object(play.time, "sleep"), patch.object(play, "launch") as launch, \
                patch.object(play, "unload") as unload:
            with self.assertRaisesRegex(RuntimeError, "Restoring"):
                play.install(a)
            self.assertEqual(self.plist.read_bytes(), original)
            self.assertEqual(unload.call_count, 2)
            self.assertEqual(launch.call_count, 2)
            with self.assertRaisesRegex(RuntimeError, "does not belong"):
                play.stop_agent()

    def test_play_boot_receipt_selects_matching_label_and_port(self):
        self.create_avd()
        a=self.a
        a.receipt.write_text(json.dumps(play.manifest(a)))
        with patch.object(play, "state", side_effect=[{},{"online":False},
                {"handset":{"device":"play","apps":[play.handset.PLAY, play.bridge.APP]}},
                {"appOnline":True,"screen":True,"handset":{"device":"play","apps":[play.handset.PLAY, play.bridge.APP]}}]) as observed, \
                patch.object(play,"launch",return_value=Mock(returncode=1)), patch.object(play, "unload"):
            play.install(a)
            self.assertEqual(observed.call_count,4)
            loaded = plistlib.loads(self.plist.read_bytes())
            self.assertEqual(loaded["Label"], play.LABEL)
            self.assertEqual(loaded["ProgramArguments"][-4:],
                             ["--console-port","5580","--port","18765"])
            self.assertNotIn("token", self.plist.read_text())
            with patch.dict(os.environ, loaded["EnvironmentVariables"]):
                self.assertTrue(play.managed(a))
            play.stop_agent()
            self.assertFalse(self.plist.exists())


if __name__ == "__main__":
    unittest.main()
