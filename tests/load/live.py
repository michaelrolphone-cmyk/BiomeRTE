"""Measure a production site's managed MCP path from an enrolled host."""
import argparse
import asyncio
import json
import math
import pathlib
import subprocess
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from tests.run_live_provider_recovery import Site


# Run inside the selected container. Only its bounded numeric metrics leave it.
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
request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token})
with urllib.request.urlopen(request, timeout=3, context=ctx) as response:
    print(json.dumps(json.load(response)))
"""


async def metrics_snapshot(args):
    if not args.metrics_containers:
        return None
    def read(role, name):
        try:
            result = subprocess.run([args.docker, 'exec', name, 'python', '-c', METRICS, role],
                                    capture_output=True, text=True, timeout=7, check=True)
            return role, json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return role, {'unavailable':type(exc).__name__}
    calls = (asyncio.to_thread(read, role, name) for role,name in
             zip(('authority', 'helper'), args.metrics_containers))
    return dict(await asyncio.gather(*calls))

def latency(rows, field):
    # Authentication can fail before the first HTTP request. Keep its outcome in
    # the counts without reporting local credential lookup as controller latency.
    values = sorted(row[field] for row in rows if 'http_ms' in row and field in row)
    return {name: values[math.ceil(len(values) * q) - 1] if values else None
            for name, q in [('p50', .5), ('p95', .95)]}


async def run(args, site):
    run_id = 's0-' + uuid.uuid4().hex
    samples, setup = [], []
    targets = ['robot.vision.status', 'robot.ahrs.status']
    async def call(label, op, inputs, identity, rows):
        start = time.monotonic()
        status, result, timing = await site.call_measured(op, inputs, identity)
        row = dict(label=label, operation=op, request_id=identity, status=status,
                   elapsed_ms=round((time.monotonic()-start)*1000, 3))
        if 'http_started_at' in timing and 'http_finished_at' in timing:
            row['http_ms'] = round((timing['http_finished_at']-timing['http_started_at'])*1000, 3)
        for key in ('error_category', 'retry_same_id'):
            if isinstance(result, dict) and key in result:
                row[key] = result[key]
        rows.append(row)
        return status, result
    preflight, info = await call('release', 'system.info', {}, run_id+'-release', setup)
    report = dict(format='managed-runtime-load/1', environment='live managed MCP from enrolled host',
                  observed_at=time.time(), controller_app_commit=(info.get('release') or {}).get('commit'),
                  setup=setup, samples=samples)
    if preflight != 200 and 'http_ms' not in setup[0]:
        return dict(report, blocked='client_preflight', bands={}, read_clients=0, reads_dispatched=0, statuses={},
                    all_ms=latency([], 'elapsed_ms'), http_ms=latency([], 'http_ms'), lease_pair_attempts=0)
    actions = [run_id+'-vision', run_id+'-ahrs']
    await asyncio.gather(*(call(label, 'cap.submit', dict(contract=label+':1', resource=resource,
                                      inputs={}, operation=actions[i]), run_id+'-setup-'+str(i), setup)
                           for i, (label, resource) in enumerate(zip(targets, args.telemetry_resources))))
    mix = [('system.info','system.info',{}),
           ('cap.resource.status','cap.resource.status',{'resource':args.telemetry_resources[1]}),
           ('system.discovery','system.discovery',{'section':'operations','limit':1}),
           (targets[0],'cap.status',{'operation': actions[0]}),
           (targets[1],'cap.status',{'operation': actions[1]})]
    async def read(i):
        label, op, inputs = mix[i % len(mix)]
        status, result = await call(label, op, inputs, run_id+'-read-'+str(i), samples)
        if op == 'cap.status':
            row = next(row for row in samples if row['request_id'] == run_id+'-read-'+str(i))
            row.update(provider_action_state=result.get('state'), provider_result_returned=bool(result.get('result')))
    async def leases(i, resource):
        key = run_id+'-lease-'+str(i)
        status, lease = await call('reservation','cap.acquire',dict(task=key, resource=resource,
                                            contract='core.echo:1', enqueue=False),key+'-acquire',samples)
        if status in (200, 202) and lease.get('id'):
            await call('reservation','cap.release',{'lease':lease['id']},key+'-release',samples)
    before = await metrics_snapshot(args)
    await asyncio.gather(*(read(i) for i in range(20)),
                         *(leases(i,r) for i,r in enumerate(args.echo_resources or [])))
    after = await metrics_snapshot(args)
    bands = {}
    for label in sorted({r['label'] for r in samples}):
        rows = [r for r in samples if r['label']==label]
        elapsed = latency(rows, 'elapsed_ms')
        bands[label] = dict(statuses=dict(Counter(str(r['status']) for r in rows)),
                            p50_ms=elapsed['p50'], p95_ms=elapsed['p95'])
    reads = [r for r in samples if r['label'] != 'reservation']
    return dict(report, bands=bands, read_clients=len(reads),
                reads_dispatched=sum('http_ms' in row for row in reads),
                statuses=dict(Counter(str(r['status']) for r in reads)),
                all_ms=latency(reads, 'elapsed_ms'), http_ms=latency(reads, 'http_ms'),
                daemon_metrics_before=before, daemon_metrics_after=after,
                lease_pair_attempts=len(args.echo_resources or []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway-home', type=pathlib.Path, default=pathlib.Path.home()/'.local/share/biome-mac-terminal')
    parser.add_argument('--telemetry-resources', nargs=2, metavar=('VISION', 'AHRS'), required=True)
    parser.add_argument('--echo-resources', nargs=4, help='Four distinct disposable core.echo:1 resources')
    parser.add_argument('--metrics-containers', nargs=2, metavar=('AUTHORITY','HELPER'),
                        help='Read /metrics inside these local managed Docker containers before/after the burst')
    parser.add_argument('--docker', default='docker')
    parser.add_argument('--out', type=pathlib.Path, required=True)
    args = parser.parse_args()
    if args.echo_resources and len(set(args.echo_resources))!=4:
        parser.error('--echo-resources requires four distinct fixture resources')
    with ThreadPoolExecutor(max_workers=24) as workers:
        result = asyncio.run(run(args, Site(args.gateway_home, executor=workers)))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2)+'\n')
    if result.get('blocked'):
        parser.exit(2, f"Load test blocked during client preflight ({result['setup'][0]['status']}). See {args.out}\n")


if __name__=='__main__':
    main()
