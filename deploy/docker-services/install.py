#!/usr/bin/env python3
"""Install the Docker service supervisor without modifying native services."""
from __future__ import print_function
import argparse
import base64
import fcntl
import hashlib
import hmac
import json
import math
import os
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit, urlunsplit


def command(argv, capture=False):
    if capture:
        return subprocess.check_output(argv).decode("utf-8").strip()
    subprocess.check_call(argv)


def private_write(path, value):
    fd, tmp = tempfile.mkstemp(prefix=".supervisor-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(value)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        directory = os.open(os.path.dirname(path), os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


class ConfigurationUpdate:
    def __init__(self, files):
        self.files, self.original = files, {}

    def snapshot(self):
        self.original = {}
        for path, value in self.files.items():
            try:
                with open(path, "rb") as source:
                    old = source.read()
            except FileNotFoundError:
                old = None
            if old != value:
                self.original[path] = old

    def apply(self):
        self.snapshot()
        for path in self.original:
            private_write(path, self.files[path])

    def restore(self):
        for path, old in self.original.items():
            if old is None:
                if os.path.exists(path):
                    os.unlink(path)
            else:
                private_write(path, old)


class UpgradeJournal:
    def __init__(self, directory, name):
        self.directory = directory
        self.path = os.path.join(directory, ".supervisor-upgrade-" + hashlib.sha256(name.encode()).hexdigest()[:24] + ".json")

    def arm(self, name, worker, old, running, staging, update):
        update.snapshot()
        originals = {os.path.relpath(path, self.directory):
                     base64.b64encode(body).decode() if body is not None else None
                     for path, body in update.original.items()}
        self.record = dict(name=name, worker=worker, old=old, running=running, staging=staging, files=originals)
        private_write(self.path, json_bytes(self.record))

    def created(self, candidate):
        self.record["candidate"] = candidate
        private_write(self.path, json_bytes(self.record))

    def clear(self):
        os.unlink(self.path)

    def recover(self, engine, name, worker):
        with open(self.path) as source:
            record = json.load(source)
        if (name, worker) != (record.get("name"), record.get("worker")):
            raise RuntimeError("Recovery journal belongs to another supervisor")
        from supervisor_upgrade import recover
        update = ConfigurationUpdate({})
        for relative, data in record["files"].items():
            path = os.path.realpath(os.path.join(self.directory, relative))
            if not path.startswith(os.path.realpath(self.directory) + os.sep):
                raise ValueError("Invalid supervisor recovery path")
            update.original[path] = base64.b64decode(data, validate=True) if data is not None else None
        recover(engine, record, update)
        self.clear()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controller-home", required=True, help="Existing controller home containing node.json")
    parser.add_argument("--config-dir", required=True, help="Private persistent supervisor configuration directory")
    parser.add_argument("--state-dir", required=True, help="Local supervisor SQLite directory")
    parser.add_argument("--manifest", action="append", default=[], help="Initial full service manifest (may repeat)")
    parser.add_argument("--base-image", default="python:3.11-alpine")
    parser.add_argument("--docker", default=shutil.which("docker") or "/usr/local/bin/docker")
    parser.add_argument("--container-name", default="biomerte-service-runner")
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--docker-request-timeout-s", type=float)
    parser.add_argument("--host-settings", help="Private JSON containing bindings, adapters, and port_overrides")
    args = parser.parse_args()
    if args.docker_request_timeout_s is not None and (not math.isfinite(args.docker_request_timeout_s) or args.docker_request_timeout_s <= 0):
        raise ValueError("Docker request timeout must be positive and finite")
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    controller_home = os.path.abspath(os.path.expanduser(args.controller_home))
    config_dir = os.path.abspath(os.path.expanduser(args.config_dir))
    state_dir = os.path.abspath(os.path.expanduser(args.state_dir))
    with open(os.path.join(controller_home, "node.json")) as source:
        node = json.load(source)
    worker_id = node["node"]
    origin = urlsplit(node["stream_gateway_url"])
    if origin.scheme not in ("https", "wss") or not origin.hostname or origin.username or origin.password:
        raise ValueError("Existing controller must name its authenticated public stream gateway")
    coordinator_url = urlunsplit(("https", origin.netloc, "", "", ""))
    secret = node["stream_router_secret"]
    if not isinstance(secret, str) or len(secret) < 32:
        raise ValueError("Existing stream router secret is unavailable")
    command([args.docker, "version", "--format", "{{.Server.Version}}"])
    import sys
    sys.path.insert(0, root)
    from supervisor_upgrade import OWNER, inspect_named, replace, selected_engine
    from biomerte.docker_services import validate_manifest
    initial = inspect_named(args.docker, args.container_name)
    if initial and (initial["Config"].get("Labels") or {}).get(OWNER) != worker_id:
        raise RuntimeError("Container name belongs to another service; nothing changed")
    if not os.path.isdir(config_dir):
        os.makedirs(config_dir, mode=0o700, exist_ok=True)
    lockfd = os.open(os.path.join(config_dir, ".supervisor-install.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(lockfd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        journal = UpgradeJournal(config_dir, args.container_name)
        if os.path.exists(journal.path):
            if args.build_only:
                raise RuntimeError("A supervisor replacement was interrupted; rerun the installer to recover it")
            journal.recover(selected_engine(args.docker), args.container_name, worker_id)
        previous = inspect_named(args.docker, args.container_name)
        if previous:
            if (previous["Config"].get("Labels") or {}).get(OWNER) != worker_id:
                raise RuntimeError("Container name belongs to another service; nothing changed")
            mounts = {m["Destination"]:m for m in previous.get("Mounts", [])}
            for destination, given in (("/config", config_dir), ("/state", state_dir)):
                mount = mounts.get(destination)
                if not mount or mount.get("Type") != "bind" or os.path.realpath(mount["Source"]) != os.path.realpath(given):
                    raise ValueError("Existing supervisor mount does not match the requested " + destination)
        for path in (config_dir, state_dir, os.path.join(config_dir, "services")):
            if not os.path.isdir(path):
                os.makedirs(path)
            os.chmod(path, 0o700)
        key_path = os.path.join(config_dir, "coordinator.key")
        key = hmac.new(secret.encode(), b"biomerte/service-coordinator/v1", hashlib.sha256).hexdigest()
        files = {key_path: (key + "\n").encode()}
        manifest_paths = []
        for source_path in args.manifest:
            with open(source_path) as source:
                manifest = validate_manifest(json.load(source))
            target = os.path.join(config_dir, "services", manifest["id"] + ".json")
            files[target] = json_bytes(manifest)
            manifest_paths.append("/config/services/" + manifest["id"] + ".json")
        configuration = {"worker_id": worker_id, "coordinator_url": coordinator_url,
                         "coordinator_key_file": "/config/coordinator.key",
                         "docker_socket": "/var/run/docker.sock", "manifest_files": manifest_paths,
                         "state_file": "/state/current.sqlite", "heartbeat_interval_s": 1,
                         "request_timeout_s": 3, "docker_request_timeout_s": args.docker_request_timeout_s or 30}
        runner_path = os.path.join(config_dir, "runner.json")
        if previous:
            with open(runner_path) as source:
                installed = json.load(source)
            if installed.get("worker_id") != worker_id:
                raise ValueError("Installed supervisor configuration belongs to another worker")
            configuration = dict(installed)
            if manifest_paths:
                configuration["manifest_files"] = list(installed.get("manifest_files", []))
            for path in manifest_paths:
                if path not in configuration.setdefault("manifest_files", []):
                    configuration["manifest_files"].append(path)
            if args.docker_request_timeout_s is not None:
                configuration["docker_request_timeout_s"] = args.docker_request_timeout_s
        if args.host_settings:
            with open(args.host_settings) as source:
                host_settings = json.load(source)
            if not isinstance(host_settings, dict) or set(host_settings) - {"bindings", "adapters", "port_overrides"}:
                raise ValueError("Host settings may contain only bindings, adapters, and port_overrides")
            if any(not isinstance(value, dict) for value in host_settings.values()):
                raise ValueError("Each host settings section must be an object")
            for section, values in host_settings.items():
                merged = dict(configuration.get(section, {}))
                merged.update(values)
                configuration[section] = merged
        # A source-only upgrade leaves the operator's installed configuration and key untouched.
        if previous and os.path.exists(key_path):
            del files[key_path]
        if not previous or configuration != installed:
            files[runner_path] = json_bytes(configuration)
        update = ConfigurationUpdate(files)
        if not previous:
            update.apply()
        context = tempfile.mkdtemp(prefix="biomerte-runner-build-")
        try:
            os.makedirs(os.path.join(context, "biomerte"))
            for module in ("docker_services.py", "service_adapters.py"):
                shutil.copyfile(os.path.join(root, "biomerte", module),
                                os.path.join(context, "biomerte", module))
            shutil.copyfile(os.path.join(root, "deploy", "docker-services", "Dockerfile"),
                            os.path.join(context, "Dockerfile"))
            command([args.docker, "build", "--build-arg", "PYTHON_IMAGE=" + args.base_image,
                     "-t", "biomerte-service-runner:local", context])
        finally:
            shutil.rmtree(context)
        image_id = command([args.docker, "image", "inspect", "--format", "{{.Id}}",
                            "biomerte-service-runner:local"], capture=True)
        print(json.dumps({"worker_id": worker_id, "image_id": image_id,
                          "config_dir": config_dir, "state_dir": state_dir,
                          "coordinator_url": coordinator_url, "initial_services": len(manifest_paths)}))
        if args.build_only:
            return
        if previous:
            replace(selected_engine(args.docker), args.container_name, previous, image_id, update, journal)
            print("Upgraded the existing supervisor with its installed host configuration.")
            return
        command([args.docker, "run", "-d", "--name", args.container_name,
                 "--restart", "unless-stopped",
                 "--label", "org.biomerte.service.supervisor=" + worker_id,
                 "--log-driver", "json-file", "--log-opt", "max-size=8m", "--log-opt", "max-file=3",
                 "-v", "/var/run/docker.sock:/var/run/docker.sock",
                 "-v", config_dir + ":/config:ro",
                 "-v", state_dir + ":/state",
                 image_id])
        print("Supervisor started. Qualify readiness and each intended standby before declaring failover available.")


if __name__ == "__main__":
    main()
