"""Copy finished camera masters into the enrolled Play emulator's local album.

Delivery is optional. The renderer keeps its own master and can retry this
operation after a disconnect. No Android package, account or USB device is
selected from an instruction or from the ambient ADB environment.
"""
import contextlib
import hashlib
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import time


ALBUM = "/storage/emulated/0/DCIM/Room"
MEDIA = {".jpg": ("images", "image/jpeg"), ".mp4": ("video", "video/mp4")}


def _eligible(data, uid, path):
    return (sys.platform == "darwin" and os.environ.get("ROOM_PHONE_ALBUM", "1") == "1"
            and not (data/"disable-phone-album").exists()
            and isinstance(uid, str) and re.fullmatch("[a-f0-9]{32}", uid)
            and path.suffix in MEDIA and path == data/"Gallery"/(uid+path.suffix)
            and not path.parent.is_symlink() and not path.is_symlink()
            and path.is_file() and path.stat().st_size > 0)


def publish(data, uid, path):
    """Return True only for an exact copy verified in the device's MediaStore."""
    try:
        data, path = Path(data).absolute(), Path(path).absolute()
        if not _eligible(data, uid, path):
            return False
        # The Play launcher configures process-global ADB paths and its local
        # relay. Isolate that configuration from the always-on room process.
        worker = [sys.executable, "-IB", str(Path(__file__).resolve()), str(data), uid, str(path)]
        result = subprocess.run(worker, timeout=120, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        return False


def _index(phone, path, destination):
    collection, mime = MEDIA[path.suffix]
    # Request a scan directly from MediaProvider. Confirm the one expected
    # row and byte count, including on recovery after a lost scan response.
    phone.adb("shell", "content", "call", "--uri", "content://media",
              "--method", "scan_file", "--arg", destination, timeout=15)
    where = (f"_display_name='{path.name}' AND relative_path='DCIM/Room/' "
             f"AND _size={path.stat().st_size} AND mime_type='{mime}' AND is_pending=0")
    query = shlex.join(["content", "query", "--uri", f"content://media/external/{collection}/media",
                        "--projection", "_id", "--where", where])
    for delay in (0, .5, 1, 2):
        if delay:
            time.sleep(delay)
        row = phone.adb("shell", "sh", stdin=(query+"\n").encode(), timeout=6)
        if re.search(rb"(?m)^Row:\s*\d+\s+_id=\d+\s*$", row):
            return True
    return False


def _copy(phone, path, connected):
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(1024*1024), b""):
            digest.update(block)
    expected = digest.hexdigest().encode()
    # Only validated hex IDs and fixed extensions reach the Android shell.
    destination = f"{ALBUM}/{path.name}"
    if not connected():
        return False
    probe = f"if test -e {destination}; then sha256sum {destination}; else echo missing; fi\n"
    current = phone.adb("shell", "sh", stdin=probe.encode()).split()
    if current == [b"missing"]:
        phone.adb("shell", "mkdir", "-p", ALBUM)
        temporary = f"{ALBUM}/.room-{secrets.token_hex(16)}.partial"
        try:
            phone.adb("push", str(path), temporary, timeout=45)
            if not connected() or phone.adb("shell", "sha256sum", temporary).split()[:1] != [expected]:
                return False
            # Never replace a master, even if another writer won the race.
            phone.adb("shell", "mv", "-n", temporary, destination)
        finally:
            with contextlib.suppress(RuntimeError, OSError, subprocess.SubprocessError):
                if connected():
                    phone.adb("shell", "rm", "-f", temporary)
    elif current[:1] != [expected]:
        return False
    return (connected() and phone.adb("shell", "sha256sum", destination).split()[:1] == [expected]
            and _index(phone, path, destination))


def _deliver(owner, data, path):
    import fcntl

    play = owner.play
    profile, original = owner.profile()
    if profile.data != data.resolve() or not play.verified(profile):
        return False
    if not os.access(profile.sdk/"platform-tools/adb", os.X_OK):
        return False
    play.configure(profile)
    # The sign-in helper holds this lock exclusively from before detaching
    # the supervisor until it has restored the paired phone.
    with (profile.root/"owner.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        phone = play.physical.USB("", "play", profile.serial)

        def connected():
            if phone.physical or not owner.loaded() or play.PLIST.read_bytes() != original:
                return False
            state = play.state(profile)
            ui = state.get("handset") or {}
            if not (state.get("online") and ui.get("device") == "play" and ui.get("physical") is False
                    and play.handset.PLAY in ui["apps"] and play.bridge.APP in ui["apps"]):
                return False
            play.selected(phone, profile)
            return (phone.adb("shell", "am", "get-current-user").strip() == b"0"
                    and any(local == b"tcp:8765" for local, _ in phone.reverse_ports()))

        try:
            return _copy(phone, path, connected)
        finally:
            phone.worker.shutdown()


if __name__ == "__main__":
    os.umask(0o077)
    data, uid, path = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    if not _eligible(data, uid, path):
        sys.exit(1)
    sys.path.insert(0, str(Path(__file__).resolve().parent/"android"))
    import play_signin
    sys.exit(0 if _deliver(play_signin, data, path) else 1)
