"""Create private, host-local bootstrap files for one configuration service."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from biomerte.identity import generate, fingerprint


def write(path, value):
    path.write_text(value + "\n", encoding="ascii")


def san_for(host):
    try:
        return "IP:" + str(ipaddress.ip_address(host))
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host or ""):
            raise ValueError("Invalid TLS hostname") from None
        return "DNS:" + host


def certificates(runtime, private, hosts):
    def openssl(*args):
        subprocess.run(["openssl", *map(str, args)], check=True, capture_output=True)

    ca_key = private / "ca.key"
    ca = runtime / "ca.pem"
    openssl("req", "-new", "-x509", "-newkey", "rsa:3072", "-nodes", "-sha256", "-days", 3650,
            "-subj", "/CN=BiomeRTE configuration CA", "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-keyout", ca_key, "-out", ca)
    csr = private / "server.csr"
    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-sha256", "-subj", "/CN=BiomeRTE configuration",
            "-keyout", runtime / "server.key", "-out", csr)
    ext = private / "tls-extensions"
    write(ext, "\n".join(("basicConstraints=critical,CA:FALSE", "keyUsage=critical,digitalSignature,keyEncipherment",
                          "extendedKeyUsage=serverAuth", "subjectKeyIdentifier=hash", "authorityKeyIdentifier=keyid",
                          "subjectAltName=" + ",".join(dict.fromkeys(san_for(host) for host in hosts)))))
    openssl("x509", "-req", "-in", csr, "-CA", ca, "-CAkey", ca_key, "-set_serial", str(secrets.randbits(128) or 1),
            "-days", 365, "-sha256", "-extfile", ext, "-out", runtime / "server.pem")


def prepare(args, folder):
    public = urlsplit(args.public_url)
    if (public.scheme != "https" or not public.hostname or public.username is not None
            or public.password is not None or public.path not in ("", "/") or public.query or public.fragment):
        raise ValueError("Expected a credential-free HTTPS service origin")
    runtime, readers, private = (folder / d for d in ("runtime", "readers", "private"))
    for path in (runtime, readers, private):
        path.mkdir(mode=0o700)
    certificates(runtime, private, ["localhost", "127.0.0.1", "::1", public.hostname, *args.tls_name])
    pub = generate(str(runtime / "provider.key"))
    write(runtime / "provider.pub", pub.strip())
    for name in ("read", "write"):
        write(runtime / (name + ".key"), secrets.token_urlsafe(48))
    keys = {}
    for namespace in args.reader_namespace:
        if (len(namespace) > 192 or namespace in keys or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_-]*(?:\.[A-Za-z0-9][A-Za-z0-9_-]*)*(?::[0-9]+)?", namespace
        )):
            raise ValueError("Expected a unique namespace for each reader")
        keys[namespace] = secrets.token_urlsafe(48)
        write(readers / (namespace + ".key"), keys[namespace])
    write(runtime / "namespace-readers.json", json.dumps(keys))
    config = dict(site=args.site, provider=fingerprint(pub), resource=args.resource, url=args.controller_url,
                  key_file="/config/provider.key", state_dir="/state/provider", public_url=args.public_url.rstrip("/"),
                  local_url="https://localhost:8788", local_ca_file="/config/ca.pem")
    if args.controller_ca:
        shutil.copyfile(args.controller_ca, runtime / "controller-ca.pem")
        config["ca_file"] = "/config/controller-ca.pem"
    write(runtime / "provider.json", json.dumps(config, indent=2))
    # Docker runs under its own unprivileged uid. The host parent is mode 0700.
    for path in runtime.iterdir():
        path.chmod(0o444)
    runtime.chmod(0o555)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--site", required=True)
    parser.add_argument("--controller-url", required=True)
    parser.add_argument("--controller-ca", type=Path)
    parser.add_argument("--public-url", required=True)
    parser.add_argument("--resource", default="configuration.site")
    parser.add_argument("--tls-name", action="append", default=[])
    parser.add_argument("--reader-namespace", action="append", default=[])
    args = parser.parse_args()
    os.umask(0o077)
    target = args.directory.resolve()
    if target.exists():
        parser.error("Bootstrap already exists; retain its identity, certificates and keys")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staging = Path(tmp) / "bootstrap"
        staging.mkdir(mode=0o700)
        prepare(args, staging)
        staging.rename(target)


if __name__ == "__main__":
    main()
