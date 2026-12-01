"""Measure a production site's managed MCP path from an enrolled host."""
import argparse
import asyncio
import json
import math
import pathlib
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from tests.run_live_provider_recovery import Site


async def run(args, site):
    run_id = 's0-' + uuid.uuid4().hex
    samples, setup = [], []
    targets = ['robot.vision.status', 'robot.ahrs.status']
    async def call(label, op, inputs, identity, rows):
        start = time.monotonic()
        status, result = await site.call(op, inputs, identity)
        rows.append(dict(label=label, operation=op, request_id=identity, status=status,
                         elapsed_ms=round((time.monotonic()-start)*1000, 3)))
        return status, result
    _, info = await call('release', 'system.info', {}, run_id+'-release', setup)
    actions = [run_id+'-vision', run_id+'-ahrs']
    await asyncio.gather(*(call(label, 'cap.submit', dict(contract=label+':1', resource=resource,
                                      inputs={}, operation=actions[i]), run_id+'-setup-'+str(i), setup)
                           for i, (label, resource) in enumerate(zip(targets, args.telemetry_resources))))
    mix = [('system.info','system.info',{}),
           ('cap.resource.status','cap.resource.status',{'resource':args.telemetry_resources[0]}),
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
    await asyncio.gather(*(read(i) for i in range(20)),
                         *(leases(i,r) for i,r in enumerate(args.echo_resources or [])))
    bands = {}
    for label in sorted({r['label'] for r in samples}):
        rows = [r for r in samples if r['label']==label]
        elapsed = sorted(r['elapsed_ms'] for r in rows)
        bands[label] = dict(statuses=dict(Counter(str(r['status']) for r in rows)),
                            p50_ms=elapsed[math.ceil(len(rows)*.50)-1], p95_ms=elapsed[math.ceil(len(rows)*.95)-1])
    return dict(format='managed-runtime-load/1', environment='live managed MCP from enrolled host',
                observed_at=time.time(), controller_app_commit=(info.get('release') or {}).get('commit'),
                setup=setup, samples=samples, bands=bands, lease_pair_attempts=len(args.echo_resources or []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway-home', type=pathlib.Path, default=pathlib.Path.home()/'.local/share/biome-mac-terminal')
    parser.add_argument('--telemetry-resources', nargs=2, metavar=('VISION', 'AHRS'), required=True)
    parser.add_argument('--echo-resources', nargs=4, help='Four distinct disposable core.echo:1 resources')
    parser.add_argument('--out', type=pathlib.Path, required=True)
    args = parser.parse_args()
    if args.echo_resources and len(set(args.echo_resources))!=4:
        parser.error('--echo-resources requires four distinct fixture resources')
    with ThreadPoolExecutor(max_workers=24) as workers:
        result = asyncio.run(run(args, Site(args.gateway_home, executor=workers)))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2)+'\n')


if __name__=='__main__':
    main()
