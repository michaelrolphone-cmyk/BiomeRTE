"""Run a single approved front-camera Wi-Fi OTA from the paired Mac when that head returns."""
import argparse
import base64
import http.client
import fcntl
import hashlib
import importlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RECEIVER = "rover-gimbal-s3"
LABEL = "org.biomerte.rover-camera-wifi-ota"
TERMINAL = {"confirmed", "observed_release_unverified", "superseded"}
FILES = ("manifest.json", "firmware.bin", "install.py", "ota.py", "upload_ota.py",
         "check_ota_image.py", "rear_udp_ota.py", "bootloader.bin", "partitions.bin", "boot_app0.bin")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic(path, contents):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        os.fchmod(tmp.fileno(), 0o600)
        tmp.write(contents)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def save(path, value):
    atomic(path, (json.dumps(value, sort_keys=True, indent=2) + "\n").encode())


def load(path):
    return json.loads(path.read_bytes())


def launch_path():
    return Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")


def prepare(args):
    directory = Path.home() / ".local/share/biomerte-releases"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / ".stage-camera-wifi-ota.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return stage_job(args, directory)


def stage_job(args, directory):
    for name in (args.release, args.from_release):
        if not re.fullmatch(r"1\.0-front-gimbal\.[0-9]+", name):
            raise ValueError("Expected the commissioned front-camera release series")
    if args.release == args.from_release or not re.fullmatch(r"[0-9a-f]{64}", args.sha256):
        raise ValueError("Expected a new release and its verified image digest")
    root = directory / ("rover-camera-wifi-ota-" + args.sha256)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    hashes = {name: sha(args.package / name) for name in FILES}
    manifest = load(args.package / "manifest.json")
    if (manifest.get("chip") != "esp32s3" or manifest.get("release") != args.release or
            hashes["firmware.bin"] != args.sha256 or manifest["sha256"]["firmware.bin"] != args.sha256):
        raise ValueError("The release, supplied digest and S3 upload package must match")
    if set(manifest["sha256"]) != {"firmware.bin", "bootloader.bin", "partitions.bin", "boot_app0.bin"}:
        raise ValueError("Incomplete camera firmware manifest")
    for name, digest in manifest["sha256"].items():
        if hashes.get(name) != digest:
            raise ValueError("Unexpected firmware component " + name)
    job = dict(receiver_id=RECEIVER, release=args.release, from_release=args.from_release,
               sha256=args.sha256, files=hashes)
    jobfile = root / "approved-job.json"
    if jobfile.exists() and load(jobfile) != job:
        raise ValueError("An incompatible job already occupies this digest")
    plist = launch_path()
    if plist.exists() and plistlib.loads(plist.read_bytes()).get("WorkingDirectory") != str(root):
        raise RuntimeError("A different camera update is already registered")
    package = root / "package"
    package.mkdir(mode=0o700, exist_ok=True)
    for name, digest in hashes.items():
        file = package / name
        if not file.exists():
            shutil.copyfile(args.package / name, file)
        if sha(file) != digest:
            raise ValueError("Staged file mismatch " + name)
    helper = root / "run.py"
    atomic(helper, Path(__file__).read_bytes())
    save(jobfile, job)
    state = root / "status.json"
    if state.exists() and load(state)["state"] in TERMINAL:
        return root
    if not state.exists():
        save(state, {"state": "waiting_for_head", "release": args.release})
    settings = dict(Label=LABEL, WorkingDirectory=str(root),
                    ProgramArguments=[sys.executable, "-u", str(helper), "run", str(root)],
                    RunAtLoad=True, StartInterval=45, StandardOutPath=str(root/"worker.log"),
                    StandardErrorPath=str(root/"worker.log"))
    plist.parent.mkdir(parents=True, exist_ok=True)
    atomic(plist, plistlib.dumps(settings))
    domain = "gui/" + str(os.getuid())
    if subprocess.run(["launchctl", "print", domain + "/" + LABEL], capture_output=True).returncode:
        subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)
    return root


def finish(root, state):
    save(root / "status.json", state)
    plist = launch_path()
    if plist.exists() and plistlib.loads(plist.read_bytes()).get("WorkingDirectory") == str(root):
        plist.unlink()
        subprocess.run(["launchctl", "bootout", "gui/" + str(os.getuid()) + "/" + LABEL],
                       capture_output=True)


def idle_head(host):
    # The native enrolled camera controller owns the Basic credentials.
    path = Path.home() / ".local/share/biome-robot-vision/gimbal-control-private.json"
    try:
        credentials = load(path)
        auth = (credentials["username"] + ":" + credentials["password"]).encode()
        conn = http.client.HTTPConnection(host, timeout=4)
        try:
            conn.request("GET", "/api/gimbal", headers={"Authorization": "Basic " + base64.b64encode(auth).decode()})
            response = conn.getresponse()
            if response.status != 200:
                return False
            gimbal = json.loads(response.read(4096))["gimbal"]
            return (isinstance(gimbal, dict) and gimbal.get("valid") is True
                    and gimbal.get("scanning") is False and gimbal.get("settled") is True
                    and all(type(gimbal.get(axis)) is int and gimbal[axis] == 0
                            for axis in ("pan_deg", "tilt_deg")))
        finally:
            conn.close()
    except (OSError, TypeError, ValueError, KeyError, http.client.HTTPException):
        return False


def run_once(root):
    job = load(root / "approved-job.json")
    package = root / "package"
    state = root / "status.json"
    if load(state)["state"] in TERMINAL:
        finish(root, load(state))
        return
    if (job["receiver_id"] != RECEIVER or set(job["files"]) != set(FILES) or
            job["sha256"] != job["files"]["firmware.bin"] or
            not all(sha(package / name) == digest for name, digest in job["files"].items())):
        raise ValueError("Staged artifact changed; no update was attempted")
    sys.path.insert(0, str(package))
    ota = importlib.import_module("ota")
    uploader = ota.upload_ota
    receipt = package / "ota-receipts" / (RECEIVER + "-" + job["sha256"] + ".json")
    if receipt.exists():
        recorded = load(receipt)
        if (recorded.get("receiver_id"), recorded.get("expected_release"), recorded.get("image_sha256")) != (
                RECEIVER, job["release"], job["sha256"]):
            raise ValueError("Existing receipt does not match the approved update")
        # An invitation could already have reached the board. Only collect its boot witness.
        if uploader.verify_receipt(receipt, timeout=20):
            finish(root, dict(state="confirmed", release=job["release"], receipt=str(receipt)))
        else:
            save(state, dict(state="awaiting_boot_confirmation", release=job["release"], receipt=str(receipt)))
        return
    try:
        host = ota.camera_host()
        current = uploader.board_state(host, RECEIVER, recovery=True)
    except (OSError, ValueError, RuntimeError, http.client.HTTPException):
        save(state, dict(state="waiting_for_head", release=job["release"]))
        return
    running = current["firmware"]
    if running != job["from_release"]:
        status = "observed_release_unverified" if running == job["release"] else "superseded"
        finish(root, dict(state=status, release=job["release"], observed_release=running,
                          observed_partition=current["running_partition"], observed_boot=current["boot_id"]))
        return
    if current["ota_mode"] != "recovery" and not (current["ota_mode"] == "normal" and idle_head(host)):
        save(state, dict(state="waiting_for_idle_head", release=job["release"]))
        return
    save(state, dict(state="running_signed_ota", release=job["release"], host=host))
    result = subprocess.run([sys.executable, str(package/"ota.py"), "--host", host], cwd=package)
    if receipt.exists():
        recorded = load(receipt)
        if (result.returncode == 0 and recorded.get("boot_confirmation") == "confirmed"
                and recorded.get("image_sha256") == job["sha256"]):
            finish(root, dict(state="confirmed", release=job["release"], receipt=str(receipt)))
        else:
            save(state, dict(state="awaiting_boot_confirmation", release=job["release"], receipt=str(receipt)))
    else:
        save(state, dict(state="waiting_for_head", release=job["release"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("stage")
    stage.add_argument("package", type=Path)
    stage.add_argument("--release", required=True)
    stage.add_argument("--from-release", required=True)
    stage.add_argument("--sha256", required=True)
    run = commands.add_parser("run")
    run.add_argument("root", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.command == "stage":
        print(prepare(args))
    else:
        with (args.root / ".worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                sys.exit(0)
            run_once(args.root)
