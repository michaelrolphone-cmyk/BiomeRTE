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
import subprocess
import time
import uuid

# Executed only inside the named container. The adapter bearer stays inside it.
METRICS = """
import json, pathlib, ssl, sys, urllib.request
from urllib.parse import urlsplit, urlunsplit
role = sys.argv[1]
argv = pathlib.Path('/proc/1/cmdline').read_bytes().decode().split(chr(0))
path = argv[argv.index('--config')+1] if '--config' in argv else '/config/service.json'
cfg = json.loads(pathlib.Path(path).read_text())
port = cfg.get(role + '_port', 8870 if role == 'helper' else 8871)
adapter = urlsplit(cfg.get('adapter_url', ''))
secure = role == 'helper' and cfg.get('helper_tls_cert_file') and (
    not cfg.get('checkpoint_lan_url') or adapter.scheme == 'https')
ctx = None
url = 'http://127.0.0.1:' + str(port) + '/metrics'
if secure:
    if adapter.scheme == 'https' and adapter.hostname:
        # Use the same Docker DNS identity and service CA that the authority trusts.
        url = urlunsplit(('https', adapter.netloc, '/metrics', '', ''))
        ctx = ssl.create_default_context(cafile=cfg.get('adapter_ca_file'))
    else:
        url = 'https://127.0.0.1:' + str(port) + '/metrics'
        ctx = ssl.create_default_context(cafile=cfg['helper_tls_cert_file'])
        ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        ctx.check_hostname = False  # Trust the serving container's own certificate.
token = pathlib.Path(cfg['helper_key_file']).read_text().strip()
request = urllib.request.Request(url + '?witness=1', headers={'Authorization': 'Bearer ' + token})
with urllib.request.urlopen(request, timeout=3, context=ctx) as response:
    print(json.dumps(json.load(response)))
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
        return envelope, signature_ms

    def fetch(prepared):
        envelope, signature_ms = prepared
        t = time.monotonic()
        row = {"request_id": envelope["id"], "signature_ms": signature_ms, "started_ms": round(time.time()*1000)}
        try:
            # The installed native client uses macOS curl and its configured
            # gateway headers. Its transport has exactly one HTTP attempt.
            response = client.request(client.ORIGIN + "/v1/call", envelope,
                                      headers={"X-Biome-Perf-Request": envelope["id"]})
            row.update(status=200, serialized_response_bytes=len(json.dumps(response, separators=(",", ":")).encode()),
                       scope_verified=response.get("result")==expected)
        except Exception as exc:
            status = getattr(exc, "status", None)
            row["status"] = status if isinstance(status, int) else type(exc).__name__
        row["http_ms"] = round(1000*(time.monotonic()-t), 3)
        return row

    report = dict(format="native-enrolled-machine-perf/1", route="Mac → Cloudflare /v1/call → managed authority",
                  operation="provider.auth_status", principal="existing enrolled machine provider",
                  log_correlation_header="x-biome-perf-request",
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
