"""Time fresh read-only AHRS operations on two real robots from an enrolled Mac."""
import argparse
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import time
import uuid

from tests.run_live_provider_recovery import Site


CONTRACT = 'robot.ahrs.status:1'
TERMINAL = {'succeeded', 'failed', 'abandoned', 'uncertain'}


async def run(site, resources, trials):
    scope = 'perf-ahrs-' + uuid.uuid4().hex
    tasks = {name: scope + '-' + name for name in resources}
    leases, attempts = {}, {}
    report = dict(format='live-two-robot-telemetry/1', started_at=time.time(), contract=CONTRACT,
                  resources=resources, trials=trials, acquisitions={}, runs=[], release={})
    _, info = await site.call('system.info', {}, scope + '-version')
    report['controller_commit'] = (info.get('release') or {}).get('commit')
    async def own(name):
        status, items = await site.call('cap.lease.list', {}, uuid.uuid4().hex)
        if status == 200 and isinstance(items, list):
            return status, next((l for l in items if l.get('task') == tasks[name] and
                         l.get('resource') == resources[name] and l.get('contract') == CONTRACT), None)
        return status, None

    async def acquire(name):
        rid = tasks[name] + '-acquire'
        attempts[name] = rid
        args = dict(task=tasks[name], contract=CONTRACT, resource=resources[name], enqueue=False)
        status, row = await site.call('cap.acquire', args, rid)
        detail = report['acquisitions'][name] = dict(status=status, request_id=rid, task=tasks[name])
        if status not in (200, 202):
            detail['error_category'] = row.get('error_category')
            if status in (403, 409, 429):
                return  # An unavailable slot is never queued or evicted.
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if (isinstance(row, dict) and row.get('task') == tasks[name] and row.get('contract') == CONTRACT
                    and row.get('resource') == resources[name] and row.get('id')):
                leases[name] = row
                detail.update(lease=row['id'], generation=row.get('generation'), state=row.get('state'))
                if row.get('state') in ('bound','released'):
                    return
            await asyncio.sleep(.5)
            _, row = await own(name)
        detail.setdefault('state', 'unconfirmed')

    async def read(name):
        lease = leases[name]
        op = scope + '-' + uuid.uuid4().hex
        start = time.monotonic()
        status, action, timing = await site.call_measured('cap.invoke', dict(lease=lease['id'],
            generation=lease['generation'], inputs={}, operation=op, release_after_result=False), op+'-invoke')
        record = dict(robot=name, operation=op, invoke_status=status, polls=0)
        if 'http_finished_at' in timing and 'http_started_at' in timing:
            record['invoke_http_ms'] = round(1000*(timing['http_finished_at']-timing['http_started_at']),3)
        deadline = time.monotonic() + 25
        if status in (200, 202, 503):
            while time.monotonic() < deadline:
                status, action = await site.call('cap.status', {'operation':op}, uuid.uuid4().hex)
                record['polls'] += 1
                if status == 200 and action.get('state') in TERMINAL:
                    break
                await asyncio.sleep(.4)
        record['status'] = status
        record['state'] = action.get('state') if isinstance(action, dict) else None
        payload = action.get('result') if isinstance(action, dict) else None
        sensor = payload.get('result', payload) if isinstance(payload, dict) else {}
        record['returned_status'] = record['state'] == 'succeeded' and bool(sensor)
        if isinstance(sensor, dict):
            record['sensor'] = {k:sensor[k] for k in ('state','available','connected','gyro_bias_valid')
                                if isinstance(sensor.get(k), (bool,str,int,float))}
        record['elapsed_ms'] = round(1000*(time.monotonic()-start), 3)
        return record

    async def wave(label, names):
        start = time.monotonic()
        samples = await asyncio.gather(*(read(name) for name in names))
        report['runs'].append(dict(label=label, elapsed_ms=round(1000*(time.monotonic()-start),3),
                                   samples=samples))
        return all(row['returned_status'] for row in samples)

    async def release(name):
        # The actor-scoped list and unique test task reconcile a lost acquire reply.
        lease = leases.get(name)
        if not lease:
            listed, lease = await own(name)
            if not lease:
                state = 'no_matching_lease_observed' if listed == 200 else 'lease_lookup_unavailable'
                report['release'][name] = {'state':state, 'lookup_status':listed}
                return
        rid = tasks[name] + '-release'
        args = dict(lease=lease['id'], generation=lease['generation'])
        for attempt in range(3):
            status, value = await site.call('cap.release', args, rid)
            if status in (200, 202) and value.get('id') == lease['id'] and value.get('state') == 'released':
                report['release'][name] = dict(lease=lease['id'],state='released',status=status,request_id=rid)
                return
            listed, outstanding = await own(name)
            if listed == 200 and outstanding is None:
                report['release'][name] = dict(lease=lease['id'],state='absent_from_actor_list_after_release',
                                                status=status,request_id=rid)
                return
            await asyncio.sleep(1 + attempt)
        report['release'][name] = dict(lease=lease['id'],state='release_unconfirmed',status=status,request_id=rid)

    try:
        await asyncio.gather(*(acquire(name) for name in resources))
        active = [name for name, lease in leases.items() if lease.get('state') == 'bound']
        healthy = []
        for name in active:
            for _ in range(trials):
                if not await wave('solo', [name]):
                    break
            else:
                healthy.append(name)
        if len(healthy) == 2:
            for _ in range(trials):
                if not await wave('two_robots', healthy):
                    break
        if healthy:
            await wave('four_one_lease', [healthy[0]] * 4)
    finally:
        await asyncio.gather(*(release(name) for name in attempts))
    report['bands'] = {}
    for name in resources:
        groups = {}
        for label in ('solo','two_robots','four_one_lease'):
            samples = [r for w in report['runs'] if w['label'] == label for r in w['samples'] if r['robot'] == name]
            times = sorted(r['elapsed_ms'] for r in samples if r['returned_status'])
            if samples:
                groups[label] = dict(statuses=dict(Counter(str(r['status']) for r in samples)),
                    returned_statuses=len(times), p95_ms=times[math.ceil(.95*len(times))-1] if times else None)
        if groups.get('solo',{}).get('p95_ms') and groups.get('two_robots',{}).get('p95_ms'):
            groups['parallel_vs_solo_p95'] = round(groups['two_robots']['p95_ms']/groups['solo']['p95_ms'],3)
        report['bands'][name] = groups
    return report


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--gateway-home', type=Path, default=Path.home()/'.local/share/biome-mac-terminal')
    p.add_argument('--resources', nargs=2, metavar=('ROVER','SPIDER'), required=True)
    p.add_argument('--trials', type=int, default=3, choices=range(1,6))
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    if len(set(args.resources)) != 2:
        p.error('Provide two distinct robot resources')
    with ThreadPoolExecutor(max_workers=8) as pool:
        data = asyncio.run(run(Site(args.gateway_home,executor=pool),dict(zip(('rover','spider'),args.resources)),args.trials))
    args.out.write_text(json.dumps(data,indent=2)+'\n')
