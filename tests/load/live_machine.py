"""Time the installed provider's already-enrolled, read-only native cloud authentication RPC."""
import argparse
import base64
import collections
import concurrent.futures
import datetime
import importlib.util
import json
import math
import os
import pathlib
import ssl
import subprocess
import time
import urllib.error
import urllib.request
import uuid

# Executed only inside the named container. The adapter bearer stays inside it.
METRICS = """
import json,pathlib,ssl,sys,urllib.request
role=sys.argv[1]
args=pathlib.Path('/proc/1/cmdline').read_bytes().decode().split(chr(0))
cfg=json.loads(pathlib.Path(args[args.index('--config')+1]).read_text())
port=cfg.get(role+'_port',8870 if role=='helper' else 8871)
tls=role=='helper' and str(cfg.get('adapter_url','')).startswith('https:')
if role=='helper' and cfg.get('adapter_ca_file'):tls=True
context=None
if tls:
    context=ssl.create_default_context(cafile=cfg.get('adapter_ca_file') or cfg['helper_tls_cert_file'])
    context.check_hostname=False
token=pathlib.Path(cfg['helper_key_file']).read_text().strip()
url=('https' if tls else 'http')+'://127.0.0.1:'+str(port)+'/metrics'
req=urllib.request.Request(url,headers={'Authorization':'Bearer '+token})
with urllib.request.urlopen(req,timeout=4,context=context) as r:print(json.dumps(json.load(r)))
"""


def metrics(args):
    result = {}
    if args.metrics_containers:
        for role, container in zip(("authority", "helper"), args.metrics_containers):
            cmd = [args.docker, "exec", container, "python", "-c", METRICS, role]
            try:
                result[role] = json.loads(subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=8))
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                result[role] = {"unavailable": type(exc).__name__}
    return result


def percentiles(samples, field):
    values = sorted(s[field] for s in samples if field in s)
    return {k: values[math.ceil(q * len(values)) - 1] if values else None for k, q in (("p50", .5), ("p95", .95))}


def run(args):
    home = args.gateway_home
    os.environ["BIOME_MAC_GATEWAY_STATE"] = str(home)
    spec = importlib.util.spec_from_file_location("enrolled_machine_transport", home / "mac_provider.py")
    client = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(client)
    identity = client.machine_identity(args.provider)
    if not identity:
        raise ValueError("Provider is not enrolled on this host")
    site, actor, key = identity
    expected = dict(provider=args.provider, actor=actor, authentication="machine_key")

    def prepare():
        envelope = dict(site=site, realm="site", id="perf-machine-"+uuid.uuid4().hex, operation="provider.auth_status", arguments={})
        raw = json.dumps(envelope, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        t = time.monotonic()
        signer = subprocess.run(["/usr/bin/openssl", "dgst", "-sha256", "-sign", str(key)], input=raw, capture_output=True, check=True)
        signature_ms = round(1000*(time.monotonic()-t), 3)
        envelope["auth"] = dict(actor=actor, signature=base64.b64encode(signer.stdout).decode())
        return urllib.request.Request(client.ORIGIN + "/v1/call", data=json.dumps(envelope).encode(),
                                      headers={"Content-Type": "application/json"}), envelope["id"], signature_ms

    def fetch(prepared):
        req, rid, signature_ms = prepared
        t = time.monotonic()
        row = {"request_id": rid, "signature_ms": signature_ms}
        try:
            try:
                response = urllib.request.urlopen(req, timeout=25)
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                raw = response.read()
                row.update(status=response.status, response_bytes=len(raw),
                           scope_verified=json.loads(raw).get("result")==expected)
                epoch = response.headers.get("X-Biome-Boot-Epoch")
                generation = response.headers.get("X-Biome-Grant-Generation")
                if epoch and generation and generation.isdecimal():
                    row["controller_fence"] = {"boot_epoch": epoch, "grant_generation": int(generation)}
        except (OSError, ValueError) as exc:
            row["status"] = type(exc).__name__
        row["http_ms"] = round(1000*(time.monotonic()-t), 3)
        return row

    report = dict(format="native-enrolled-machine-perf/1", route="Mac → Cloudflare /v1/call → managed authority",
                  operation="provider.auth_status", principal="existing enrolled machine provider",
                  observed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(), samples={})
    report["samples"]["solo"] = [fetch(prepare()) for _ in range(3)]
    if not all(s.get("scope_verified") for s in report["samples"]["solo"]):
        report["state"] = "machine_preflight_failed"
        return report
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        requests = list(pool.map(lambda _: prepare(), range(20)))
        report["metrics_before"] = metrics(args)
        t = time.monotonic()
        wave = list(pool.map(fetch, requests))
        report["wall_ms"] = round(1000*(time.monotonic()-t), 3)
        report["metrics_after"] = metrics(args)
    report["samples"]["wave"] = wave
    report.update(state="complete", statuses=dict(collections.Counter(str(s["status"]) for s in wave)),
                  solo_http_ms=percentiles(report["samples"]["solo"],"http_ms"), wave_http_ms=percentiles(wave,"http_ms"))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway-home", type=pathlib.Path, default=pathlib.Path.home()/".local/share/biome-mac-terminal")
    parser.add_argument("--provider", required=True)
    parser.add_argument("--docker", default="docker")
    parser.add_argument("--metrics-containers", nargs=2, metavar=("AUTHORITY", "HELPER"))
    parser.add_argument("--out", type=pathlib.Path, required=True)
    args = parser.parse_args()
    args.out.write_text(json.dumps(run(args),indent=2)+"\n")
