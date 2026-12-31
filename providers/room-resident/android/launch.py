"""Linux guest supervisor. The room API uses a private socket even in Internet mode."""
from contextlib import contextmanager
import fcntl
import json
import os
import pathlib
import platform
import re
import selectors
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent
NETWORK = "biome-room-web"
BRIDGE = "br-room-web"
LABEL = "org.biomerte.room.phone=1"
GUARD = "biome_room_web"
OWNER = "biome-room-netns"

# Hook before Docker's filter rules. Only packets on our own bridge are
# affected. Docker still decides whether to accept and NAT forwarded traffic.
FIREWALL = f"""
add table inet {GUARD}
flush table inet {GUARD}
table inet {GUARD} {{
  chain guest_input {{
    type filter hook input priority -5; policy accept;
    iifname "{BRIDGE}" counter drop
  }}
  chain guest_output {{
    type filter hook output priority -5; policy accept;
    oifname "{BRIDGE}" counter drop
  }}
  chain public_only {{
    type filter hook forward priority -5; policy accept;
    iifname "{BRIDGE}" meta nfproto != ipv4 counter drop
    oifname "{BRIDGE}" meta nfproto != ipv4 counter drop
    iifname "{BRIDGE}" ip daddr {{ 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10,
       127.0.0.0/8, 168.63.129.16, 169.254.0.0/16, 172.16.0.0/12,
       192.0.0.0/24, 192.0.2.0/24, 192.88.99.0/24, 192.168.0.0/16,
       198.18.0.0/15, 198.51.100.0/24, 203.0.113.0/24, 224.0.0.0/4,
       240.0.0.0/4 }} counter drop
    oifname "{BRIDGE}" ct state established,related return
    oifname "{BRIDGE}" counter drop
  }}
}}
"""

# Configure this inside the isolated network namespace before Android boots.
# The native Room client still uses its authenticated reverse port 8765.
# Keep ADB, the ADB server and its underlying relay private from app UIDs.
APP_GUARD = """
table inet biome_room_local {
  chain app_output {
    type filter hook output priority -5; policy accept;
    oifname "lo" meta skuid >= 10000 tcp dport { 5037, 5555, 18765 } counter drop
  }
}
"""


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=45).strip()


def remove_stale_network():
    """Recover an interrupted startup without touching a foreign network."""
    if not docker("network", "ls", "--filter", f"name=^{NETWORK}$", "-q"):
        return
    net = json.loads(docker("network", "inspect", NETWORK))[0]
    if ((net.get("Labels") or {}).get(LABEL.split("=")[0]) != "1" or
            (net.get("Options") or {}).get("com.docker.network.bridge.name") != BRIDGE):
        raise RuntimeError("The room network name is already in use")
    # Only this VM's supervisor owns the lock. Remove stranded containers
    # after SIGKILL or a disconnected SSH session, preserving the data volume.
    for name in ("biome-room-android", "biome-room-redroid", OWNER):
        cid = docker("ps", "-aq", "--filter", f"name=^/{name}$", "--filter", "label=" + LABEL)
        if cid:
            docker("rm", "-f", cid)
    docker("network", "rm", net["Id"])


@contextmanager
def phone_network(enabled):
    """Bind the private ADB pair to a network already protected at both layers."""
    if not enabled:
        yield None
        return
    with open("/run/biome-room-web.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        remove_stale_network()
        network = docker("network", "create", "--driver", "bridge", "--label", LABEL,
                         "--opt", "com.docker.network.bridge.name=" + BRIDGE,
                         "--opt", "com.docker.network.bridge.enable_icc=false", NETWORK)
        holder = None
        guarded = False
        try:
            subprocess.run(["nft", "-f", "-"], input=FIREWALL, text=True, check=True)
            guarded = True
            # This container just holds the network namespace while both the
            # privileged Android VM guest and unprivileged ADB sidecar use it.
            holder = docker("run", "-d", "--rm", "--name", OWNER, "--label", LABEL,
                            "--network", NETWORK, "--dns", "1.1.1.1", "--dns", "8.8.8.8",
                            "--cap-drop=ALL", "--entrypoint", "sleep", "biome-room-android", "infinity")
            # Docker's embedded resolver on 127.0.0.11 can route replies via
            # the blocked guest. Use the same public DNS servers as Android.
            # Both joined containers use the holder's per-container file.
            docker("exec", holder, "sh", "-c",
                   "printf 'nameserver 1.1.1.1\\nnameserver 8.8.8.8\\n' > /etc/resolv.conf")
            pid = docker("inspect", "--format", "{{.State.Pid}}", holder)
            if not pid.isdigit() or int(pid) < 2:
                raise RuntimeError("Missing phone network namespace")
            subprocess.run(["nsenter", "--target", pid, "--net", "--", "nft", "-f", "-"],
                           input=APP_GUARD, text=True, check=True)
            yield holder
        finally:
            if holder:
                subprocess.run(["docker", "stop", "-t", "2", holder], timeout=15,
                               stdout=subprocess.DEVNULL)
            # Fail closed. If an endpoint is still present, leave protection
            # in place until the next supervised restart completes cleanup.
            docker("network", "rm", network)
            if guarded:
                subprocess.run(["nft", "delete", "table", "inet", GUARD], check=True)


class Relay(socketserver.BaseRequestHandler):
    def handle(self):
        # No TCP port is opened on the host. One connection per HTTP request.
        try:
            with socket.create_connection(("127.0.0.1", self.server.room_port), 8) as api:
                with selectors.DefaultSelector() as ready:
                    ready.register(self.request, selectors.EVENT_READ, api)
                    ready.register(api, selectors.EVENT_READ, self.request)
                    while events := ready.select(timeout=15):
                        for key, mask in events:
                            data = key.fileobj.recv(65536)
                            if not data:
                                return
                            key.data.sendall(data)
        except OSError:
            return


def check(mode, video, token):
    problems = []
    if not shutil.which("docker"):
        problems.append("Docker Engine is required on the Linux host")
    if platform.system() != "Linux":
        problems.append("Run the phone on Linux. Use mac.sh for the isolated Mac guest")
    if mode not in ("kvm", "tcg", "redroid"):
        problems.append("ROOM_ANDROID must be kvm, tcg or redroid")
    if os.getenv("ROOM_INTERNET", "0") not in ("0", "1"):
        problems.append("ROOM_INTERNET must be 0 or 1")
    if os.getenv("ROOM_INTERNET") == "1":
        if mode != "redroid" or os.geteuid() != 0:
            problems.append("Internet mode requires the dedicated ReDroid VM supervisor")
        if not shutil.which("nft") or not shutil.which("nsenter"):
            problems.append("Install nftables and util-linux in the Android VM")
    if mode == "redroid":
        if not (shutil.which("systemd-detect-virt") and subprocess.run(
                ["systemd-detect-virt", "--vm", "--quiet"]).returncode == 0):
            problems.append("Run privileged ReDroid inside a dedicated Linux VM only")
        if not all(pathlib.Path("/dev/room-binderfs", name).is_char_device()
                   for name in ("binder", "hwbinder", "vndbinder")):
            problems.append("Mount binderfs at /dev/room-binderfs in the dedicated guest first")
    elif platform.machine() != "x86_64":
        problems.append("The Android emulator image requires x86_64 Linux")
    if mode == "kvm" and not pathlib.Path("/dev/kvm").is_char_device():
        problems.append("Missing /dev/kvm. Enable Linux KVM or explicitly select slow TCG")
    node = pathlib.Path(video)
    label = pathlib.Path("/sys/class/video4linux") / node.name / "name"
    if mode != "redroid" and (not re.fullmatch(r"/dev/video[0-9]+", video) or not node.is_char_device()
            or not label.is_file() or label.read_text().strip() != "RoomCamera"):
        problems.append(f"{video} must be a dedicated v4l2loopback device named RoomCamera")
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,512}", token):
        problems.append("Export PHONE_TOKEN from the room service (at least 16 base64url characters)")
    return problems


# The 64-bit-only build is required on Apple Silicon. Dual-ABI builds attempt
# an AArch32 self-test in init, which fails before Android services can start.
def redroid_command(namespace=None):
    args = ["docker", "run", "-d", "--rm", "--privileged", "--name", "biome-room-redroid",
            "--label", LABEL, "--network", "container:" + namespace if namespace else "none",
            "-v", "biome-room-resident-android14:/data",
            "-v", "/dev/room-binderfs/binder:/dev/binder",
            "-v", "/dev/room-binderfs/hwbinder:/dev/hwbinder",
            "-v", "/dev/room-binderfs/vndbinder:/dev/vndbinder",
            "redroid/redroid@sha256:0a611199ba2e0b5d60af39b3327a517f6407231f4352114ed3bd3cbfe2be69aa", "androidboot.use_memfd=1",
            "androidboot.redroid_width=720", "androidboot.redroid_height=1280",
            "androidboot.redroid_dpi=320", "androidboot.redroid_gpu_mode=guest"]
    if namespace:
        args += ["androidboot.redroid_net_ndns=2", "androidboot.redroid_net_dns1=1.1.1.1",
                 "androidboot.redroid_net_dns2=8.8.8.8"]
    return args


def command(mode, video, bridge_dir, redroid=None, internet=False):
    args = ["docker", "run", "--rm", "--init", "--name", "biome-room-android",
            "--label", LABEL,
            "--network", "container:" + redroid if redroid else "none", "--shm-size", "768m",
            "-v", f"{bridge_dir}:/bridge:ro", "-v", f"{ROOT}/app/build/room.apk:/room.apk:ro",
            "-e", "ROOM_ANDROID=" + mode]
    if internet:
        args += ["-e", "ROOM_INTERNET=1"]
    if mode != "redroid":
        args += ["-v", "biome-room-avd:/data", "--device", f"{video}:/dev/video0"]
    if mode == "kvm":
        args += ["--device", "/dev/kvm"]
    return args + ["biome-room-android"]


def main():
    token = os.environ.pop("PHONE_TOKEN", "")
    mode = os.getenv("ROOM_ANDROID", "kvm")
    video = os.getenv("ROOM_VIDEO", "/dev/video42")
    problems = check(mode, video, token)
    if problems:
        sys.exit("\n".join(problems))
    subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], check=True)
    if sys.argv[1:] == ["--check"]:
        return
    if not (ROOT / "app/build/room.apk").is_file():
        sys.exit("Run bash run.sh to build the APK first")
    with tempfile.TemporaryDirectory(prefix="biome-phone-", dir="/tmp") as private:
        pathlib.Path(private, "token").write_text(token)
        with (socketserver.ThreadingUnixStreamServer(private + "/api.sock", Relay) as relay,
              phone_network(os.getenv("ROOM_INTERNET") == "1") as namespace):
            relay.daemon_threads = True
            relay.room_port = int(os.getenv("ROOM_PORT", "18765"))
            threading.Thread(target=relay.serve_forever, daemon=True).start()
            android = None
            try:
                if mode == "redroid":
                    android = subprocess.check_output(redroid_command(namespace), text=True).strip()
                proc = subprocess.Popen(command(mode, video, private, namespace or android,
                                                internet=bool(namespace)))
                for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                    signal.signal(signum, lambda *_: proc.terminate())
                while True:
                    try:
                        sys.exit(proc.wait(timeout=15))
                    except subprocess.TimeoutExpired:
                        if android and subprocess.run(["docker", "inspect", android],
                                                      stdout=subprocess.DEVNULL).returncode:
                            proc.terminate()
                            proc.wait(timeout=30)
                            sys.exit("ReDroid stopped")
            finally:
                if android:
                    subprocess.run(["docker", "stop", "-t", "15", android], timeout=30)


if __name__ == "__main__":
    main()
