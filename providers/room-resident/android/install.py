"""Install or refresh just the macOS user LaunchAgent for the phone."""
import os
import pathlib
import plistlib
import subprocess
import sys

BASE = pathlib.Path.home() / ".local/share/biome-room"
LABEL = "org.biomerte.room.phone"


def install():
    if sys.platform != "darwin":
        sys.exit("This installer is for macOS. Use run.sh on Linux.")
    os.umask(0o077)
    if not (BASE / "data/phone.token").is_file():
        sys.exit("Start the room once to create data/phone.token")
    directory = pathlib.Path.home() / "Library/LaunchAgents"
    directory.mkdir(parents=True, exist_ok=True)
    log = BASE / "log"
    log.mkdir(parents=True, exist_ok=True)
    plist = directory / f"{LABEL}.plist"
    path = BASE / "current/providers/room-resident/android/mac.sh"
    fallback = pathlib.Path(__file__).absolute().parent / "mac.sh"
    program = ('script=$1; [[ -f "$script" ]] || script=$2; exec /bin/bash "$script"')
    config = {
        "Label": LABEL, "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 60,
        "ExitTimeOut": 45,
        "ProgramArguments": ["/bin/bash", "-c", program, LABEL, str(path), str(fallback)],
        "EnvironmentVariables": {"ROOM_PORT": os.getenv("ROOM_PORT", "18765")},
        "StandardOutPath": str(log / "phone.log"),
        "StandardErrorPath": str(log / "phone-errors.log"),
    }
    if plist.exists() and plistlib.loads(plist.read_bytes()).get("Label") != LABEL:
        sys.exit("Not replacing an unrelated LaunchAgent")
    pending = plist.with_suffix(".pending")
    pending.write_bytes(plistlib.dumps(config))
    pending.replace(plist)
    scope = f"gui/{os.getuid()}"
    loaded = subprocess.run(["launchctl", "print", f"{scope}/{LABEL}"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if loaded.returncode == 0:
        subprocess.run(["launchctl", "bootout", f"{scope}/{LABEL}"], check=True)
    subprocess.run(["launchctl", "bootstrap", scope, str(plist)], check=True)
    print("Phone supervisor enrolled. Check the app and screen separately.")


if __name__ == "__main__":
    install()
