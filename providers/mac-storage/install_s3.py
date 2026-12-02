"""Install S3 on the existing mounted Mac workspace without provisioning a disk."""

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time
from urllib.parse import urlsplit

import volumes
from workspace_s3_config import install_credentials, PORT

HERE = Path(__file__).resolve().parent


def agent(label, argv, env=None):
    domain = "gui/" + str(os.getuid())
    name = "org.biomerte.mac-" + label
    path = Path.home() / "Library/LaunchAgents" / (name + ".plist")
    path.parent.mkdir(parents=True, exist_ok=True)
    config = dict(
        Label=name,
        ProgramArguments=list(map(str, argv)),
        WorkingDirectory=str(HERE),
        RunAtLoad=True,
        KeepAlive=True,
        ThrottleInterval=5,
        Umask=0o077,
        EnvironmentVariables=dict(
            HOME=str(Path.home()), PATH="/usr/bin:/bin:/usr/sbin:/sbin", **(env or {})
        ),
        StandardErrorPath=str(volumes.BASE / (label + "-error.log")),
    )
    job = domain + "/" + name
    running = subprocess.run(["/bin/launchctl", "print", job], capture_output=True, text=True)
    active = running.returncode == 0
    same_release = str(HERE) in running.stdout
    if active and same_release and path.is_file() and plistlib.loads(path.read_bytes()) == config:
        return
    staged = path.with_suffix(".new")
    staged.write_bytes(plistlib.dumps(config))
    os.replace(staged, path)
    if active:
        subprocess.run(["/bin/launchctl", "bootout", job], check=True)
    subprocess.run(["/bin/launchctl", "enable", job], check=True)
    # launchctl can acknowledge bootout before the previous registration retires.
    for attempt in range(31):
        boot = subprocess.run(
            ["/bin/launchctl", "bootstrap", domain, str(path)], capture_output=True
        )
        if not boot.returncode:
            return
        if boot.returncode != 5 or attempt == 30:
            raise RuntimeError("launchctl bootstrap failed: " + boot.stderr.decode().strip())
        time.sleep(1)


def install(args):
    if not volumes.mounted():
        raise SystemExit("Existing enrolled workspace must be mounted")
    router = json.loads(args.controller_config.read_text())
    parsed = urlsplit(args.gateway or router.get("stream_gateway_url", ""))
    if (
        parsed.scheme not in ("wss", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise SystemExit("An HTTPS Heroku gateway origin is required")
    origin = "https://" + parsed.netloc
    key = hmac.new(
        router["stream_router_secret"].encode(), b"workspace-s3-link-v1", hashlib.sha256
    ).hexdigest()
    hostname = (
        args.lan_host
        or subprocess.check_output(
            ["/usr/sbin/scutil", "--get", "LocalHostName"], text=True
        ).strip()
        + ".local"
    )
    hostname = hostname.lower()
    install_credentials()
    volumes.write_json(
        volumes.BASE / "s3.json",
        dict(
            port=args.port,
            origin=origin,
            bridge_key=key,
            lan=f"http://{hostname}:{args.port}/s3",
            gateway=origin + "/s3",
        ),
    )
    python = volumes.BASE / "s3-venv/bin/python"
    if not python.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(python.parents[1])], check=True)
    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "--disable-pip-version-check",
            "install",
            "-q",
            "-r",
            str(HERE / "s3-requirements.txt"),
        ],
        check=True,
    )
    agent(
        "workspace-s3",
        [
            python,
            "-m",
            "gunicorn",
            "--bind",
            f"{args.bind}:{args.port}",
            "--worker-class",
            "gthread",
            "--threads",
            "16",
            "--workers",
            "1",
            "--timeout",
            "60",
            "--forwarded-allow-ips",
            "",
            "--no-control-socket",
            "workspace_s3:application",
        ],
    )
    agent("workspace-s3-link", [python, HERE / "s3_uplink.py"])
    if args.storage_worker:
        agent("storage", [args.storage_worker, HERE / "provider.py", "serve"])
    print("S3 endpoints:", f"http://{hostname}:{args.port}/s3", origin + "/s3")


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--controller-config", type=Path, required=True)
    p.add_argument("--gateway")
    p.add_argument("--lan-host")
    p.add_argument("--bind", default="0.0.0.0")
    p.add_argument("--port", type=int, default=PORT)
    p.add_argument(
        "--storage-worker",
        type=Path,
        help="Existing provider Python, when installing its two S3 contracts",
    )
    install(p.parse_args())
