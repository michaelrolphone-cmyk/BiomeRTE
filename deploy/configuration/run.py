"""Start and supervise the configuration API and its BiomeRTE worker together."""
import argparse
import os
from pathlib import Path
import signal
import ssl
import subprocess
import sys
import urllib.request


def health():
    cafile = "/config/ca.pem"
    tls = ssl.create_default_context(cafile=cafile)
    with urllib.request.urlopen("https://localhost:8788/healthz", context=tls, timeout=3) as response:
        return int(response.status != 200)


def serve():
    os.umask(0o077)
    api = [sys.executable, "-m", "biomerte.configuration_service",
           "--host", "0.0.0.0", "--port", "8788", "--state", "/state",
           "--read-key-file", "/config/read.key", "--write-key-file", "/config/write.key",
           "--tls-cert", "/config/server.pem", "--tls-key", "/config/server.key"]
    if Path("/config/namespace-readers.json").is_file():
        api.extend(["--reader-keys-file", "/config/namespace-readers.json"])
    worker = [sys.executable, "-m", "biomerte.configuration_provider", "serve",
              "--config", "/config/provider.json"]
    children = []

    def stop(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        children.append(subprocess.Popen(api))
        children.append(subprocess.Popen(worker))
        _, status = os.wait()
        return os.waitstatus_to_exitcode(status) or 1
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("serve", "health", "check"))
    command = parser.parse_args().command
    if command == "check":
        from biomerte import configuration_service, configuration_provider
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        sys.exit(0)
    sys.exit(health() if command == "health" else serve())
