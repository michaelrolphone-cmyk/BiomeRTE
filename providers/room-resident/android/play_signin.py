#!/usr/bin/env python3
"""Open the enrolled Play phone for private owner sign-in, then restore it."""
import fcntl
import http.client
import json
import os
from pathlib import Path
import plistlib
import signal
import subprocess
import sys
import time

import play_avd as play


def profile():
    if not play.PLIST.is_file() or play.PLIST.is_symlink():
        raise RuntimeError("No managed Google Play phone is installed.")
    raw = play.PLIST.read_bytes()
    cfg = plistlib.loads(raw)
    args = cfg.get("ProgramArguments", [])
    if (cfg.get("Label") != play.LABEL or not cfg.get("KeepAlive")
            or cfg.get("EnvironmentVariables", {}).get("ROOM_PLAY_MANAGED") != "1"
            or not isinstance(args, list) or not all(isinstance(x, str) for x in args)
            or args[1:4] != ["-Bu", str(play.HERE/"play_avd.py"), "run"]
            or Path(args[0]).resolve() != Path(sys.executable).resolve()):
        raise RuntimeError("Use the managed Google Play supervisor and its Python interpreter.")
    a = play.parse(args[3:])
    if args[1:] != play.agent(a)["ProgramArguments"][1:]:
        raise RuntimeError("The registered Play profile does not match its launch configuration.")
    play.check_avd(a)
    return a, raw


def loaded():
    return play.launch("print", play.SERVICE, check=False).returncode == 0


def pause(a, value):
    status, _, _ = play.bridge.call(play.physical.secret(a.data, "owner"), "POST", "/api/pause",
                                    json.dumps({"paused":value}).encode(), "application/json")
    if status != 200 or play.state(a).get("paused") is not value:
        raise RuntimeError("Could not confirm the room pause state.")


def await_idle(a):
    # Pausing an outstanding gesture would cancel its receipt. Verify the
    # handset identity and wait for dispatch to finish before taking it away.
    for _ in range(90):
        state = play.state(a)
        ui = state.get("handset") or {}
        if ui and (ui.get("device") != "play" or ui.get("physical")):
            raise RuntimeError("Another phone is connected. Its service was left untouched.")
        if type(state.get("paused")) is not bool:
            raise RuntimeError("Cannot determine whether the room is paused.")
        if not ui.get("busy") and state.get("action") not in ("read", "text", "photo", "video", "phone"):
            return state["paused"]
        time.sleep(1)
    raise RuntimeError("Android has a pending operation. Check the Android tab before signing in.")


def restore(a, original):
    # Preserve the enrolled plist byte-for-byte. Never load an unexpected
    # replacement or take over somebody else's phone during a long session.
    if not play.PLIST.is_file() or play.PLIST.read_bytes() != original:
        raise RuntimeError("The phone registration changed during setup. Check the supervisor.")
    if not loaded():
        for _ in range(45):
            try:
                state = play.state(a)
                if not (state.get("online") or state.get("handset") or state.get("screen")):
                    break
            except play.TRANSPORT:
                pass
            time.sleep(1)
        for delay in (0, 1, 2, 4, 8):
            time.sleep(delay)
            if loaded():
                break
            if play.PLIST.read_bytes() != original:
                raise RuntimeError("Play supervisor configuration changed.")
            if play.launch("bootstrap", play.SERVICE.rsplit("/", 1)[0],
                           str(play.PLIST), check=False).returncode == 0:
                break
        else:
            raise RuntimeError("The Play supervisor could not restart. The registration is still saved.")
    for _ in range(240):
        try:
            state = play.state(a)
            ui = state.get("handset") or {}
            if (state.get("appOnline") and state.get("screen") and ui.get("device") == "play" and not ui.get("physical")
                    and play.handset.PLAY in ui.get("apps", []) and play.bridge.APP in ui.get("apps", [])):
                return
        except play.TRANSPORT:
            pass
        time.sleep(1)
    raise RuntimeError("The supervisor is enrolled but the Play phone has not reconnected. Check Android.")


def session(a, original):
    if not loaded() or play.PLIST.read_bytes() != original:
        raise RuntimeError("The installed Play supervisor is not running.")
    before = await_idle(a)
    resume = restore_agent = False
    handlers = {sig:signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        if not before:
            # If the pause reply gets lost the previous state still matters.
            resume = True
            pause(a, True)
        if play.PLIST.read_bytes() != original:
            raise RuntimeError("Play phone registration changed. Stopping before handoff.")
        restore_agent = True
        play.unload()
        a.action = "owner"
        with play.exclusive(a):
            # The existing owner path starts no relay and sends no screenshots.
            # It terminates its own emulator on window close, Ctrl-C or error.
            play.start(a)
    finally:
        # Closing Terminal may send SIGHUP after the emulator has already
        # handled Ctrl-C. Let cleanup of the registered service complete.
        for sig in handlers:
            signal.signal(sig, signal.SIG_IGN)
        try:
            try:
                if restore_agent:
                    restore(a, original)
            finally:
                if resume:
                    pause(a, False)
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)


def main():
    if sys.platform != "darwin" or len(sys.argv) != 1:
        raise RuntimeError("Run play_signin.py without arguments on the Mac running the Play phone.")
    os.umask(0o077)
    a, original = profile()
    play.configure(a)
    with (a.root/"owner.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("A sign-in window is already opening or active.") from exc

        def close(*_):
            raise KeyboardInterrupt

        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, close)
        print("Opening a private Android window. Sign in inside Google Play, then close the emulator window.", flush=True)
        session(a, original)
        print("Play phone reconnected. The previous room pause setting was restored.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Sign-in window closed.")
    except (RuntimeError, ValueError, plistlib.InvalidFileException, OSError,
            subprocess.SubprocessError, http.client.HTTPException) as exc:
        sys.exit(str(exc) if isinstance(exc, RuntimeError) else
                 "Could not complete the Play handoff. Check the local phone and room status.")
