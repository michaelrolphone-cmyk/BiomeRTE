#!/usr/bin/env python3
"""Private Google Play Android phone for Apple Silicon. See PLAY.md."""
import argparse
from contextlib import contextmanager
import errno
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
import zipfile

import bridge
import handset
import live_capture
import raw_touch
import physical

HERE = Path(__file__).resolve().parent
BASE = Path.home()/".local/share/biome-room"
LABEL = "org.biomerte.room.phone"
SERVICE = f"gui/{os.getuid()}/{LABEL}"
PLIST = Path.home()/"Library/LaunchAgents"/(LABEL + ".plist")
TAG = "google_apis_playstore"
ABI = "arm64-v8a"
GMS = "com.google.android.gms"
JBR = Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home")
TRANSPORT = (OSError, RuntimeError, subprocess.TimeoutExpired, http.client.HTTPException)


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("doctor", "terms", "prepare", "verify", "owner", "run", "install", "stop"))
    p.add_argument("--sdk", type=Path, default=os.getenv("ANDROID_HOME") or
                   os.getenv("ANDROID_SDK_ROOT") or Path.home()/"Library/Android/sdk")
    p.add_argument("--data", type=Path, default=BASE/"data")
    p.add_argument("--apk", type=Path, help="Signed Room APK. Otherwise prepare builds one if missing.")
    p.add_argument("--api", type=int, choices=range(33, 38), default=35)
    p.add_argument("--console-port", type=int, default=5580)
    p.add_argument("--port", type=int, default=18765, help="Loopback resident API port")
    p.add_argument("--replace-docker", action="store_true", help="Explicitly replace the Docker supervisor")
    p.add_argument("--accept-sdk-terms", action="store_true", help="Only after reviewing and agreeing to both contracts displayed by terms")
    a = p.parse_args(argv)
    if a.accept_sdk_terms and a.action != "prepare":
        p.error("--accept-sdk-terms applies only to prepare")
    if a.console_port not in range(5554, 5585, 2) or not 1 <= a.port <= 65535:
        p.error("Use an even emulator console port from 5554 to 5584 and a valid room port")
    if a.replace_docker and a.action != "install":
        p.error("--replace-docker applies only to install")
    a.sdk, a.data = a.sdk.expanduser().resolve(), a.data.expanduser().resolve()
    a.root = a.data.parent/"play-phone"
    a.name = f"BiomeRoomPlay{a.api}"
    a.serial = f"emulator-{a.console_port}"
    a.image = f"system-images;android-{a.api};{TAG};{ABI}"
    a.avds = a.root/"avd"
    a.device = a.avds/(a.name + ".avd")
    a.receipt = a.root/(a.name + ".verified")
    a.build = a.apk is None
    a.apk = (a.apk or HERE/"app/build/room.apk").expanduser().resolve()
    return a


def configure(a):
    os.environ.update(ANDROID_HOME=str(a.sdk), ANDROID_SDK_ROOT=str(a.sdk),
                      ANDROID_AVD_HOME=str(a.avds), ANDROID_EMULATOR_HOME=str(a.root),
                      ANDROID_USER_HOME=str(a.root), ROOM_INTERNET="1")
    if not os.getenv("JAVA_HOME") and (JBR/"bin/java").is_file():
        os.environ["JAVA_HOME"] = str(JBR)
    paths = [str(a.sdk/"platform-tools")]
    if os.getenv("JAVA_HOME"):
        paths.append(str(Path(os.environ["JAVA_HOME"])/"bin"))
    os.environ["PATH"] = os.pathsep.join([*paths, os.environ.get("PATH", "")])
    # Never let a remote ADB server select a different phone.
    for k in ("ANDROID_SERIAL", "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT"):
        os.environ.pop(k, None)
    bridge.HOST_PORT = a.port


def tool(a, name):
    candidates = [a.sdk/"cmdline-tools/latest/bin"/name,
                  *sorted((a.sdk/"cmdline-tools").glob("*/bin/" + name), reverse=True)]
    return next((str(p) for p in candidates if os.access(p, os.X_OK)), shutil.which(name))


def missing(a):
    required = {
        "platform-tools": a.sdk/"platform-tools/adb",
        "emulator": a.sdk/"emulator/emulator",
        a.image: a.sdk.joinpath(*a.image.split(";"))/"system.img",
    }
    if a.build and not a.apk.is_file():
        required.update({"platforms;android-35": a.sdk/"platforms/android-35/android.jar",
                         "build-tools;35.0.0": a.sdk/"build-tools/35.0.0/apksigner"})
    return [name for name, path in required.items() if not path.is_file()]


REPOSITORY = "https://dl.google.com/android/repository/"
TOOLS_ZIP = "commandlinetools-mac_arm64-17093898_latest.zip"
TOOLS_SIZE = 148818148
TOOLS_SHA1 = "5b48dd166df0f8c1fd468a2420f1b763df069a9c"
# Match the actual agreements, including the image-specific ARM addendum.
# New terms require review. Never apply a previous answer to a revised text.
AGREEMENTS = {
    "android-sdk-license": "1268aeee833b3a62463b58bd6df146b7835a0a94d8905511223ac415fe733f57",
    "android-sdk-arm-dbt-license": "16ecd1d18e58484929779aa5ae6f7b831df7efead0acbf66098a9445ffd6e2f3",
}


def java_home():
    java = shutil.which("java")
    if not java:
        raise RuntimeError("Android command-line tools require a JDK")
    proc = subprocess.run([java, "-XshowSettings:properties", "-version"], capture_output=True,
                          text=True, timeout=20)
    info = dict(line.strip().split(" = ", 1) for line in proc.stderr.splitlines() if " = " in line.strip())
    home = Path(info.get("java.home", ""))
    if (proc.returncode or not home.is_absolute() or not os.access(home/"bin/javac", os.X_OK)
            or info.get("os.arch") not in ("arm64", "aarch64")
            or not re.fullmatch(r"[0-9]+", info.get("java.specification.version", ""))
            or int(info["java.specification.version"]) < 17):
        raise RuntimeError("Use an Apple Silicon JDK 17+ with java and javac. Set JAVA_HOME.")
    return home


def fetch(path, limit, dest=None):
    # The system curl uses the Mac's trust store even with a standalone Python.
    cmd = ["/usr/bin/curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
           "--max-filesize", str(limit), "--retry", "2", "--connect-timeout", "25"]
    if dest:
        cmd += ["--output", str(dest)]
    return subprocess.check_output([*cmd, REPOSITORY + path], timeout=600)


def metadata(path):
    content = fetch(path, 32*1024*1024)
    if b"<!DOCTYPE" in content:
        raise RuntimeError("Invalid SDK repository document")
    document = ET.fromstring(content)
    for e in document.iter():
        e.tag = e.tag.split("}")[-1]
    return document


def fingerprint(terms):
    return hashlib.sha256(" ".join(terms.split()).encode()).hexdigest()


def agreements(a):
    repo = metadata("repository2-3.xml")
    images = metadata("sys-img/google_apis_playstore/sys-img2-3.xml")
    packages = ["platform-tools", "emulator"]
    if a.build and not a.apk.exists():
        packages.extend(["build-tools;35.0.0", "platforms;android-35"])
    pinned = False
    for package in repo.findall("remotePackage"):
        if not package.get("path", "").startswith("cmdline-tools;"):
            continue
        for entry in package.findall(".//archive/complete"):
            if entry.findtext("url") == TOOLS_ZIP:
                pinned = (entry.findtext("size") == str(TOOLS_SIZE)
                          and entry.findtext("checksum") == TOOLS_SHA1
                          and package.find("uses-license") is not None
                          and package.find("uses-license").get("ref") == "android-sdk-license")
    if not pinned and not tool(a, "sdkmanager"):
        raise RuntimeError("Pinned Apple Silicon CLI no longer matches Google's repository. Review before upgrading.")
    result = {}
    for doc, names, key in ((repo, packages, "android-sdk-license"),
                            (images, [a.image], "android-sdk-arm-dbt-license")):
        for name in names:
            stable = [p for p in doc.findall("remotePackage") if p.get("path") == name
                      and p.find("channelRef") is not None and p.find("channelRef").get("ref") == "channel-0"]
            if not stable or any([x.get("ref") for x in p.findall("uses-license")] != [key] for p in stable):
                raise RuntimeError("SDK package missing or license changed for " + name)
        terms = doc.findtext("license[@id='" + key + "']", "")
        if fingerprint(terms) != AGREEMENTS[key]:
            raise RuntimeError("The SDK agreement changed. Review the current text in Android Studio.")
        result[key] = terms
    return result


def show_terms(a):
    sections = ["Google Android SDK and Play image agreements for " + a.image]
    for key, text in agreements(a).items():
        sections.extend([key, text])
    raw = "\n\n".join(sections)
    path = a.root/"sdk-terms.txt"
    path.write_text(raw, encoding="utf-8")
    print("Complete agreements saved to", path)
    print(raw)


def bootstrap(a):
    top = a.sdk/"cmdline-tools"
    target = top/"latest"
    if target.exists():
        raise RuntimeError("Repair the existing cmdline-tools/latest. Its contents were preserved.")
    top.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=top, prefix=".play-") as work:
        archive = Path(work)/TOOLS_ZIP
        fetch(TOOLS_ZIP, TOOLS_SIZE, archive)
        if archive.stat().st_size != TOOLS_SIZE or hashlib.sha1(archive.read_bytes()).hexdigest() != TOOLS_SHA1:
            raise RuntimeError("Android command-line tools did not match the pinned Google metadata")
        with zipfile.ZipFile(archive) as z:
            for member in z.namelist():
                if not member.startswith("cmdline-tools/") or ".." in Path(member).parts:
                    raise RuntimeError("Unexpected command-line archive layout")
            z.extractall(work)
        unpacked = Path(work)/"cmdline-tools"
        for path in (unpacked/"bin").iterdir():
            if path.is_file():
                path.chmod(0o700)
        if not all((unpacked/"bin"/x).is_file() for x in ("sdkmanager", "avdmanager")):
            raise RuntimeError("Incomplete command-line archive")
        unpacked.rename(target)


PROMPT = re.compile(rb"Accept\?\s*\(y/N\)\s*:?\s*$", re.I)


def prompt_id(buffer, permitted):
    text = buffer.decode("utf-8", errors="replace")
    found = list(re.finditer(r"License\s+([\w-]+):\s*-{3,}\s*", text))
    if found:
        key = found[-1][1]
        agreement = re.split(r"-{3,}\s*Accept\?", text[found[-1].end():], maxsplit=1)[0]
        if key in permitted and key in AGREEMENTS and fingerprint(agreement) == AGREEMENTS[key]:
            return key
    raise RuntimeError("Unrecognized or revised SDK license prompt. Run the SDK Manager interactively.")


def approved_install(cmd, permitted):
    # Use sdkmanager's own installer. Never synthesize a license file, accept
    # an unrelated package, or feed a blanket affirmative to --licenses.
    deadline = time.monotonic()+3600
    pending = b""
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, bufsize=0) as child, selectors.DefaultSelector() as sel:
        try:
            sel.register(child.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline:
                if not sel.select(10):
                    continue
                part = child.stdout.read(16384)
                if not part:
                    return child.wait(timeout=15)
                pending = (pending + part)[-131072:]
                if PROMPT.search(pending):
                    key = prompt_id(pending, permitted)
                    permitted.remove(key)
                    child.stdin.write(b"y\n")
                    pending = b""
                    print("Accepted approved SDK agreement", key, flush=True)
            raise RuntimeError("Android SDK installation timed out")
        finally:
            if child.poll() is None:
                child.kill()


def doctor(a):
    return dict(host=platform.system() + "-" + platform.machine(), sdk=str(a.sdk),
                sdkmanager=tool(a, "sdkmanager"), avdmanager=tool(a, "avdmanager"),
                licenseFilesPresent=any(x.is_file() for x in (a.sdk/"licenses").glob("*")),
                java=os.getenv("JAVA_HOME") or shutil.which("java"), requiredPackages=missing(a),
                apk=a.apk.is_file(), avd=a.name, config=(a.device/"config.ini").is_file(),
                image=a.image, serial=a.serial, verified=verified(a))


def properties(file):
    result = {}
    for line in file.read_text().splitlines():
        key, eq, value = line.partition("=")
        if eq:
            result[key.strip()] = value.strip()
    return result


def check_avd(a):
    location, config = a.avds/(a.name + ".ini"), a.device/"config.ini"
    if not location.is_file() or not config.is_file():
        raise RuntimeError("The private Play AVD is missing or incomplete. Check prepare and its SDK.")
    path = Path(properties(location).get("path", ""))
    settings = properties(config)
    actual = Path(settings.get("image.sysdir.1", ""))
    if (path != a.device or a.device.is_symlink()
            or (a.sdk/actual).resolve() != a.sdk.joinpath(*a.image.split(";")).resolve()
            or settings.get("abi.type") != ABI or settings.get("tag.id") != TAG):
        raise RuntimeError("Wrong AVD, SDK image, ABI or Play tag. Existing data has been left intact.")


def prepare(a):
    if not a.build and not a.apk.is_file():
        raise RuntimeError("The supplied Room APK is missing")
    packages = missing(a)
    if packages or not a.device.exists():
        home = java_home()
        os.environ["JAVA_HOME"] = str(home)
        os.environ["PATH"] = str(home/"bin") + os.pathsep + os.environ["PATH"]
    if a.accept_sdk_terms:
        licenses = set(agreements(a))
        if not tool(a, "sdkmanager"):
            bootstrap(a)
    if packages:
        manager = tool(a, "sdkmanager")
        if not manager:
            raise RuntimeError("Install Android SDK Command-Line Tools and run doctor again")
        # Without consent, keep stdin closed. sdkmanager may skip a package
        # and exit successfully, so also verify each installed file.
        cmd = [manager, "--sdk_root=" + str(a.sdk), "--channel=0", *packages]
        if a.accept_sdk_terms:
            permitted = set()
            if a.image in packages:
                permitted.add("android-sdk-arm-dbt-license")
            if any(name != a.image for name in packages):
                permitted.add("android-sdk-license")
            status = approved_install(cmd, licenses & permitted)
        else:
            status = subprocess.run(cmd, stdin=subprocess.DEVNULL, timeout=3600).returncode
        if status or missing(a):
            raise RuntimeError("SDK incomplete. Check available images, SDK access, JDK and license prompts in the SDK Manager.")
    if not a.apk.is_file():
        subprocess.run(["/bin/bash", str(HERE/"app/build.sh")], check=True, timeout=240)
    if not a.device.exists() and not (a.avds/(a.name + ".ini")).exists():
        manager = tool(a, "avdmanager")
        if not manager:
            raise RuntimeError("Install Android SDK Command-Line Tools for avdmanager")
        # The answer is to the hardware-profile customization prompt.
        subprocess.run([manager, "create", "avd", "-n", a.name, "-k", a.image, "-d", "pixel_6",
                        "-p", str(a.device)], input=b"no\n", check=True, timeout=150)
    check_avd(a)
    print("Play profile prepared. Run verify to boot it and check the installed packages.")


def manifest(a):
    return {"name": a.name, "image": a.image, "sdk": str(a.sdk), "serial": a.serial,
            "apk": hashlib.sha256(a.apk.read_bytes()).hexdigest()}


def verified(a):
    try:
        check_avd(a)
        return json.loads(a.receipt.read_bytes()) == manifest(a)
    except (ValueError, OSError, RuntimeError):
        return False


def emulator_resources():
    # Keep host scheduling capacity for the Room and local inference. Avoid
    # adding wired guest memory on memory-constrained unified-memory hosts.
    cpus=os.cpu_count() or 2
    cores=int(os.getenv("ROOM_ANDROID_CORES",str(min(4,max(2,cpus//2)))))
    memory=int(os.getenv("ROOM_ANDROID_MEMORY_MB","3072"))
    if cores<1 or memory<1:
        raise ValueError("Invalid Android guest CPU or memory allocation")
    return str(cores),str(memory)


def command(a):
    cores,memory=emulator_resources()
    args = [str(a.sdk/"emulator/emulator"), "-avd", a.name, "-port", str(a.console_port),
            "-no-snapshot", "-no-audio", "-no-metrics", "-no-boot-anim", "-accel", "on",
            "-gpu", "auto", "-cores", cores, "-memory", memory,
            "-camera-front", "none", "-camera-back", "none"]
    if a.action != "owner":
        args.append("-no-window")
    return args


def ensure_ports(a):
    # macOS can retain the previous emulator's console socket after a clean
    # exit. Allow it to drain during verify -> install and private sign-in.
    # Never replace a listener or connect to the previous ADB endpoint.
    for attempt in range(46):
        try:
            for port in (a.console_port, a.console_port+1):
                with socket.socket() as s:
                    s.bind(("127.0.0.1", port))
            return
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE or attempt == 45:
                raise RuntimeError("Emulator port is unavailable. Check --console-port.") from exc
            time.sleep(1)


def selected(phone, a):
    # Binding to an emulator serial alone is insufficient after an ADB restart.
    name = phone.adb("emu", "avd", "name").strip().splitlines()
    if not name or name[0].strip() != a.name.encode():
        raise RuntimeError("Selected ADB endpoint does not own this Play AVD")


def booted(phone, a, proc, stop):
    deadline = time.monotonic()+240
    while time.monotonic() < deadline and not stop.is_set():
        if proc.poll() is not None:
            raise RuntimeError("Play emulator exited before Android booted. Check the SDK emulator logs.")
        try:
            ready = phone.ready()
        except TRANSPORT:
            ready = False
        if ready:
            selected(phone, a)
            return
        stop.wait(2)
    raise RuntimeError("No verified Play emulator finished booting on the selected port")


def check_play(phone):
    apps = handset.packages(phone.adb)
    if handset.PLAY not in apps or b"package:" not in phone.adb("shell", "pm", "path", GMS):
        raise RuntimeError("Android is missing the Play Store launcher or Google Play services")
    handler = phone.adb("shell", "cmd", "package", "resolve-activity", "--brief", "--user", "current",
                        "-a", "android.intent.action.VIEW", "-d", "market://details?id=" + bridge.APP,
                        "-p", handset.PLAY)
    if (handset.PLAY + "/").encode() not in handler:
        raise RuntimeError("Play Store cannot currently handle a market listing. Check owner setup.")


def await_play(phone, a, proc, stop):
    # On a real cold boot sys.boot_completed may precede PackageManager,
    # including the Play launcher and its market handler. Retry read-only
    # probes, never an install, and validate the emulator on each attempt.
    deadline = time.monotonic()+75
    while proc.poll() is None and not stop.is_set():
        selected(phone, a)
        try:
            check_play(phone)
            if phone.locked():
                raise RuntimeError("Android is still locked. Finish setup in the private owner window.")
            return
        except TRANSPORT:
            if time.monotonic() >= deadline:
                raise
            stop.wait(2)
    raise RuntimeError("Android stopped while waiting for Google Play")


def provision(phone, a):
    check_play(phone)
    # No downgrade, data clearing, permission overrides or automatic Google sign-in.
    result = phone.adb("install", "-r", str(a.apk), timeout=150)
    if b"Success" not in result or b"package:" not in phone.adb("shell", "pm", "path", bridge.APP):
        raise RuntimeError("Room APK install failed. Preserve the signing key and original app data.")
    # Bound screen payloads to the same pixel budget used by the Docker handset.
    phone.adb("shell", "wm", "size", "720x1280")
    phone.adb("shell", "wm", "density", "320")


def state(a):
    status, _, body = bridge.call(physical.secret(a.data, "owner"), "GET", "/api/state")
    if status != 200:
        raise RuntimeError("Resident API unavailable")
    return json.loads(body)


def managed(a):
    if os.environ.get("ROOM_PLAY_MANAGED") != "1" or not PLIST.exists():
        return False
    return plistlib.loads(PLIST.read_bytes()).get("ProgramArguments") == agent(a)["ProgramArguments"]


def serve_frames(phone, a, proc, stop, lifecycle, ensure_stream):
    """Re-pair a failed service without exiting the process owning the AVD."""
    check=failures=0
    while not stop.wait(.001 if phone.capture_stream else .5):
        if proc.poll() is not None:
            raise RuntimeError("Play emulator exited")
        try:
            if time.monotonic()>=check:
                # Verify the endpoint before reconnecting any Android service.
                selected(phone,a)
                if not phone.owns_tunnel():
                    phone.connect()
                check=time.monotonic()+5
            lifecycle.ensure()
            ensure_stream()
            if phone.capture_stream or not phone.locked():
                phone.poll()
            if failures:print("Android service contact restored",flush=True)
            failures=0
        except TRANSPORT+(ValueError,):
            # A failed observation/request socket need not invalidate the
            # presence socket. ensure() tests EOF on the next iteration.
            # Keep the receipt and session on retry, never replay the gesture.
            check=0
            failures+=1
            if failures==1 or failures%15==0:
                print("Recovering Android service; emulator retained",failures,flush=True)
            stop.wait(min(4,.25*2**min(failures-1,4)))


def serve(phone, a, proc, stop):
    if not managed(a):
        physical.idle(a.data)
    else:
        current = state(a)
        if current.get("online") is not False or current.get("handset") or current.get("screen"):
            raise RuntimeError("Another handset is active or draining")
    phone.token = physical.secret(a.data, "phone")
    with bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge.PhoneAPI) as relay:
        relay.token, relay.camera = phone.token, None
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        try:
            with phone.tunnel(relay.server_port), live_capture.session(phone,a) as ensure_stream, bridge.HandsetSession(phone.token,'play') as lifecycle, raw_touch.Worker(phone,lifecycle,raw_touch.build(a.sdk,a.root/'touch')) as touch_worker:
                selected(phone, a)
                phone.lifecycle=lifecycle
                phone.raw_worker=touch_worker
                lifecycle.ensure()
                phone.activate()
                print("Play handset paired. Check Android in the room.", flush=True)
                serve_frames(phone,a,proc,stop,lifecycle,ensure_stream)
        finally:
            relay.shutdown()


@contextmanager
def exclusive(a):
    a.avds.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (a.root/"run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("The private Play AVD is already in use") from exc
        yield


def start(a):
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    check_avd(a)
    if a.action == "verify":
        a.receipt.unlink(missing_ok=True)
    ensure_ports(a)
    phone = physical.USB("", "play", a.serial)
    if phone.serial != a.serial or phone.physical:
        raise RuntimeError("Update the Room handset bridge to enable Play emulator mode")
    proc = subprocess.Popen(command(a), stdin=subprocess.DEVNULL)
    try:
        booted(phone, a, proc, stop)
        if a.action == "owner":
            # No relay, Room key, screenshot or model input in this mode.
            print("Finish Android setup and open Play Store in this window. Close the emulator when done.", flush=True)
            while proc.poll() is None and not stop.wait(.5):
                pass
            return
        await_play(phone, a, proc, stop)
        provision(phone, a)
        if a.action == "verify":
            a.receipt.write_text(json.dumps(manifest(a)))
            print("Verified Play Store, Play services, market links and Room APK. Sign-in and downloads untested.")
        else:
            serve(phone, a, proc, stop)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=25)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        phone.app_identity_inventory.close()
        phone.worker.shutdown()


def agent(a):
    return dict(Label=LABEL, RunAtLoad=True, KeepAlive=True, ThrottleInterval=60, ExitTimeOut=60,
                ProgramArguments=[sys.executable, "-Bu", str(HERE/"play_avd.py"), "run",
                                  "--sdk", str(a.sdk), "--data", str(a.data), "--apk", str(a.apk),
                                  "--api", str(a.api), "--console-port", str(a.console_port),
                                  "--port", str(a.port)],
                EnvironmentVariables={"ROOM_PLAY_MANAGED": "1", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
                StandardOutPath=str(a.root/"supervisor.log"), StandardErrorPath=str(a.root/"errors.log"))


def launch(*args, check=True):
    return subprocess.run(["launchctl", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=80, check=check)


def unload():
    if not launch("print", SERVICE, check=False).returncode:
        launch("bootout", SERVICE)
        for _ in range(70):
            if launch("print", SERVICE, check=False).returncode:
                return
            time.sleep(1)
        raise RuntimeError("Previous handset did not stop")


def write_agent(raw):
    pending = PLIST.with_suffix(".pending")
    pending.write_bytes(raw)
    pending.replace(PLIST)
    launch("bootstrap", SERVICE.rsplit("/", 1)[0], str(PLIST))


def install(a):
    # Never drop Docker to discover whether a Play-capable image is available.
    if not verified(a):
        raise RuntimeError("Run verify with this APK and image before switching the live phone")
    if (state(a).get("handset") or {}).get("physical"):
        raise RuntimeError("Disconnect the USB handset first")
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    old = PLIST.read_bytes() if PLIST.exists() else None
    existing = plistlib.loads(old) if old else {}
    if old and (existing.get("Label") != LABEL or not a.replace_docker
                or not any(Path(v).name == "mac.sh" for v in existing.get("ProgramArguments", []))):
        raise RuntimeError("Expected the managed Docker phone and explicit --replace-docker")
    if not old and not launch("print", SERVICE, check=False).returncode:
        raise RuntimeError("Phone service is running without its managed plist")
    unload()
    try:
        # Wait out stale snapshots before enrolling the new supervisor.
        for _ in range(45):
            current = state(a)
            if current.get("online") is False and not current.get("handset") and not current.get("screen"):
                break
            time.sleep(1)
        else:
            raise RuntimeError("Previous phone still active")
        write_agent(plistlib.dumps(agent(a)))
        for _ in range(240):
            try:
                live = state(a)
                seen = live.get("handset") or {}
                if (live.get("appOnline") and live.get("screen")
                        and seen.get("device") == "play" and handset.PLAY in seen.get("apps", [])
                        and bridge.APP in seen.get("apps", []) and not seen.get("physical")):
                    print("Play phone is online with the live resident.")
                    return
            except TRANSPORT:
                pass
            time.sleep(1)
        raise RuntimeError("No Play phone heartbeat. Restoring the previous supervisor.")
    except BaseException:
        unload()
        if old:
            write_agent(old)
        else:
            PLIST.unlink(missing_ok=True)
        raise


def stop_agent():
    if not PLIST.exists():
        return
    cfg = plistlib.loads(PLIST.read_bytes())
    if cfg.get("Label") != LABEL or cfg.get("ProgramArguments", [])[2:4] != [str(HERE/"play_avd.py"), "run"]:
        raise RuntimeError("The active supervisor does not belong to the Play launcher")
    unload()
    PLIST.unlink()


def main():
    os.umask(0o077)
    a = parse()
    configure(a)
    if a.action == "doctor":
        print(json.dumps(doctor(a), indent=2))
        return
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise RuntimeError("Run the Play launcher on an Apple Silicon Mac")
    if a.action == "install":
        # An owner or development session on this AVD must finish first.
        with exclusive(a):
            pass
        install(a)
    elif a.action == "stop":
        stop_agent()
    else:
        with exclusive(a):
            if a.action == "terms":
                show_terms(a)
            elif a.action == "prepare":
                prepare(a)
            else:
                start(a)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, ET.ParseError, zipfile.BadZipFile, http.client.HTTPException, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if isinstance(exc, RuntimeError) else
                 "Play supervisor failed. Check SDK files, emulator logs, ADB and room access.")
