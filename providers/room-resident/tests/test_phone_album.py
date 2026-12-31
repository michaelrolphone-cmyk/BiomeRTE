"""Exercise camera roll handoff without a real phone, login or credentials."""
import hashlib
from pathlib import Path
import shlex
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import phone_album as album


class AlbumTests(unittest.TestCase):
    uid = "3e"*16

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.data = root/"data"
        self.jpg = self.data/"Gallery"/(self.uid+".jpg")
        self.jpg.parent.mkdir(parents=True)
        self.jpg.write_bytes(b"camera master")
        self.profile = SimpleNamespace(root=root, data=self.data, sdk=root/"sdk", serial="emulator-5580")
        adb = self.profile.sdk/"platform-tools/adb"
        adb.parent.mkdir(parents=True)
        adb.touch(mode=0o700)
        owner = self.owner = Mock()
        owner.profile.return_value = self.profile, b"enrolled"
        owner.loaded.return_value = True
        play = owner.play
        play.verified.return_value = True
        play.PLIST.read_bytes.return_value = b"enrolled"
        play.handset.PLAY, play.bridge.APP = "com.android.vending", "org.biomerte.room"
        self.ui = dict(device="play", physical=False, apps=[play.handset.PLAY, play.bridge.APP])
        play.state.return_value = dict(online=True, handset=self.ui)
        phone = self.phone = play.physical.USB.return_value
        phone.physical = False
        phone.reverse_ports.return_value = [[b"tcp:8765", b"tcp:31000"]]
        self.remote = {}
        self.indexed = True
        self.corrupt = False
        self.race = False
        self.puts = []
        self.queries = []
        phone.adb.side_effect = self.transfer

    def transfer(self, *args, stdin=b"", timeout=10):
        self.assertLessEqual(timeout, 45)
        if args == ("shell", "am", "get-current-user"):
            return b"0\n"
        if args == ("shell", "sh"):
            parts = shlex.split(stdin.decode())
            if parts[:3] == ["if", "test", "-e"]:
                dest = parts[3].rstrip(";")
                if dest not in self.remote:
                    return b"missing\n"
                return self.transfer("shell", "sha256sum", dest)
            self.assertEqual(parts[:2], ["content", "query"])
            self.assertEqual(parts[4:7], ["--projection", "_id", "--where"])
            self.queries.append(parts)
            return b"Row: 0 _id=21\n" if self.indexed else b"No result found.\n"
        if args == ("shell", "mkdir", "-p", album.ALBUM):
            return b""
        if args[0] == "push":
            _, local, dest = args
            self.assertRegex(dest, r"^/storage/emulated/0/DCIM/Room/\.room-[a-f0-9]{32}\.partial$")
            self.puts.append(local)
            self.remote[dest] = b"short" if self.corrupt else Path(local).read_bytes()
            return b""
        if args[:2] == ("shell", "sha256sum"):
            return (hashlib.sha256(self.remote[args[2]]).hexdigest()+"  "+args[2]+"\n").encode()
        if args[:3] == ("shell", "mv", "-n"):
            src, dest = args[3:]
            if self.race:
                self.remote[dest] = b"another master"
            if dest not in self.remote:
                self.remote[dest] = self.remote.pop(src)
            return b""
        if args[:3] == ("shell", "rm", "-f"):
            self.assertTrue(args[3].endswith(".partial"))
            self.remote.pop(args[3], None)
            return b""
        if args[:-1] == ("shell", "content", "call", "--uri", "content://media",
                         "--method", "scan_file", "--arg"):
            self.assertIn(args[-1], self.remote)
            return b""
        self.fail(args)

    def test_disabled_invalid_or_redirected_never_runs_adb(self):
        with patch.object(album.sys, "platform", "darwin"), patch.object(album.subprocess, "run") as run:
            with patch.dict(album.os.environ, {"ROOM_PHONE_ALBUM":"0"}):
                self.assertFalse(album.publish(self.data, self.uid, self.jpg))
            disabled = self.data/"disable-phone-album"
            disabled.touch()
            self.assertFalse(album.publish(self.data, self.uid, self.jpg))
            disabled.unlink()
            self.assertFalse(album.publish(self.data, "../invalid", self.jpg))
            self.assertFalse(album.publish(self.data, "f"*32, self.jpg))
            self.assertFalse(album.publish(self.data, self.uid, self.jpg.with_suffix(".pdf")))
            moved = self.jpg.rename(self.data/self.jpg.name)
            self.assertFalse(album.publish(self.data, self.uid, moved))
            self.jpg.symlink_to(moved)
            self.assertFalse(album.publish(self.data, self.uid, self.jpg))
            run.assert_not_called()

    def test_worker_has_a_deadline_and_never_exposes_its_output(self):
        with patch.object(album.sys, "platform", "darwin"), patch.object(album.subprocess, "run") as run, \
                patch.dict(album.os.environ, {"ROOM_PHONE_ALBUM":"1"}):
            run.side_effect = [subprocess.TimeoutExpired("upload", 120), SimpleNamespace(returncode=1),
                               SimpleNamespace(returncode=0)]
            self.assertFalse(album.publish(self.data, self.uid, self.jpg))
            self.assertFalse(album.publish(self.data, self.uid, self.jpg))
            self.assertTrue(album.publish(self.data, self.uid, self.jpg))
            self.assertEqual(run.call_args.kwargs["stdout"], subprocess.DEVNULL)
            self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)
            self.assertEqual(run.call_args.kwargs["timeout"], 120)

    def deliver(self, path=None):
        return album._deliver(self.owner, self.data, path or self.jpg)

    def test_ignores_unenrolled_or_foreign_handsets(self):
        self.owner.play.verified.return_value = False
        self.assertFalse(self.deliver())
        self.owner.play.verified.return_value = True
        self.owner.loaded.return_value = False
        self.assertFalse(self.deliver())
        self.owner.loaded.return_value = True
        for change in [dict(device="unknown"), dict(device="redroid"), dict(physical=True), dict(apps=[])]:
            self.owner.play.state.return_value = dict(online=True, handset=dict(self.ui, **change))
            self.assertFalse(self.deliver())
        self.owner.play.state.return_value = dict(online=False, handset=self.ui)
        self.assertFalse(self.deliver())
        self.phone.adb.assert_not_called()
        self.owner.play.state.return_value = dict(online=True, handset=self.ui)
        self.owner.play.selected.side_effect = RuntimeError("wrong AVD")
        with self.assertRaises(RuntimeError):
            self.deliver()
        self.assertFalse(self.puts)

    def test_owner_session_and_detached_tunnel(self):
        import fcntl
        with (self.profile.root/"owner.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.deliver()
            self.phone.adb.assert_not_called()
        self.phone.reverse_ports.return_value = []
        self.assertFalse(self.deliver())
        self.assertFalse(self.puts)

    def test_retry_recovers_index_without_recopying_photo_or_video(self):
        for ext, collection, mime in [(".jpg","images","image/jpeg"), (".mp4","video","video/mp4")]:
            path = self.jpg.with_suffix(ext)
            path.write_bytes(b"master")
            self.indexed = False
            with patch.object(album.time, "sleep"):
                self.assertFalse(self.deliver(path))
            self.indexed = True
            self.assertTrue(self.deliver(path))
            self.assertEqual(self.remote[album.ALBUM+"/"+path.name], b"master")
            self.assertEqual(self.puts.count(str(path)), 1)
            query = self.queries[-1]
            self.assertEqual(query[3], f"content://media/external/{collection}/media")
            self.assertIn(f"_display_name='{path.name}'", query[-1])
            self.assertIn("relative_path='DCIM/Room/'", query[-1])
            self.assertIn(f"_size=6 AND mime_type='{mime}' AND is_pending=0", query[-1])
            self.owner.play.physical.USB.assert_called_with("", "play", "emulator-5580")
            self.owner.play.selected.assert_called_with(self.phone, self.profile)

    def test_short_transfer_or_conflict_never_replaces_a_master(self):
        self.corrupt = True
        self.assertFalse(self.deliver())
        self.assertEqual(self.remote, {})
        self.corrupt, self.race = False, True
        self.assertFalse(self.deliver())
        self.assertFalse(self.deliver())
        self.assertEqual(self.remote, {album.ALBUM+"/"+self.jpg.name:b"another master"})
        self.assertEqual(len(self.puts), 2)
        self.assertFalse(self.queries)
