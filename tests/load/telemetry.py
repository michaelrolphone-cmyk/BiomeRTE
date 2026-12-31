"""Measure fresh, individually authenticated telemetry operations with synthetic sensors."""
import argparse
import asyncio
from collections import Counter
import json
import os
import pathlib
import time
import uuid

import biomerte
from biomerte.identity import fingerprint, generate, sign

from managed import revision
from replica import Replica


def provider_envelope(site, actor, operation, arguments):
    body = dict(site=site.daemon.app.site, realm='site', controller=site.identity['node'],
                operation=operation, arguments=arguments, id=uuid.uuid4().hex)
    return dict(body, auth=dict(actor=actor, signature=sign(site.sensor_keys[actor], body)))


def prepare(site, lease):
    operation = uuid.uuid4().hex
    claim = dict(provider=lease['provider'], operation=operation, generation=lease['generation'])
    sample = dict(resource=lease['resource'], action=operation)
    operations = [
        ('cap.invoke', dict(lease=lease['id'], generation=lease['generation'], operation=operation,
                            release_after_result=False, inputs={})),
        ('provider.claim', claim),
        ('provider.result', dict(claim, state='succeeded', result={'result': sample})),
        ('cap.status', dict(operation=operation)),
    ]
    frames = []
    for op, args in operations:
        if op.startswith('provider.'):
            envelope = provider_envelope(site, lease['provider'], op, args)
        else:
            envelope = site.signed(op, args, consumer=True)
        frames.append((op, envelope))
    return sample, frames


async def wave(site, leases, count, delay_ms):
    # Exclude client signing cost; each distinct request still authenticates at the authority.
    inputs = [prepare(site, leases[i % len(leases)]) for i in range(count)]
    url = site.origin + '/api/controller-runtimes/' + site.identity['node'] + '/call'
    active, peaks, replies = Counter(), Counter(), Counter()
    total_active = total_peak = 0

    async def run(sample, frames):
        nonlocal total_active, total_peak
        start = time.monotonic()
        resource = sample['resource']
        for op, envelope in frames:
            status, body = await site.post(url, envelope)
            replies[f'{op} {status}'] += 1
            if status != 200:
                raise AssertionError((resource, op, status, body.get('error')))
            result = body['result']
            if op == 'provider.claim':
                if result['state'] != 'claimed' or result['id'] != sample['action']:
                    raise AssertionError('Sensor did not receive its distinct claimed operation')
                active[resource] += 1
                peaks[resource] = max(peaks[resource], active[resource])
                total_active += 1
                total_peak = max(total_peak, total_active)
                try:
                    await asyncio.sleep(delay_ms / 1000)
                finally:
                    active[resource] -= 1
                    total_active -= 1
            if op == 'cap.status' and result.get('result') != {'result': sample}:
                raise AssertionError('Unexpected telemetry sample')
        return round((time.monotonic() - start) * 1000, 3)

    start = time.monotonic()
    action_ms = await asyncio.gather(*(run(sample, frames) for sample, frames in inputs))
    return dict(elapsed_ms=round((time.monotonic() - start) * 1000, 3), individual_ms=action_ms,
                peak_sensor_calls=total_peak, per_resource_peak=dict(peaks), rpc_statuses=dict(replies))


async def run():
    site = Replica()
    try:
        await site.setup_cluster()
        def seed(op, args):
            return site.daemon.app.call(op, args, uuid.uuid4().hex)
        leases = []
        site.sensor_keys = {}
        for index in range(5):
            resource = f'isolated-sensor-{index}'
            key_path = str(site.root / (resource + '.key'))
            public = generate(key_path)
            provider = fingerprint(public)
            site.sensor_keys[provider] = key_path
            site.daemon.app.stores['site'].execute(lambda tx: tx.put('peers', provider, dict(
                id=provider, key=public, enabled=True, scopes=['cap.fenced', 'provider.claim', 'provider.result'])))
            contract = 'robot.vision.status:1' if index % 2 == 0 else 'robot.ahrs.status:1'
            seed('cap.offer', dict(contract=contract, provider=provider, resource=resource, capacity=1,
                 lease_class='persistent', configuration={'effect_class':'read','max_concurrent_reads':4}))
            lease = seed('cap.acquire', dict(task=resource, resource=resource, contract=contract))
            fence = dict(provider=provider, lease=lease['id'], generation=lease['generation'])
            site.daemon.authority.call(provider_envelope(site, provider, 'cap.fenced', fence), False)
            leases.append(lease)
        await site.daemon.publish()
        results = []
        for delay in (0, 100):
            for trial in range(3):
                solo = await wave(site, leases[:1], 1, delay)
                same = await wave(site, leases[:1], 4, delay)
                fleet = await wave(site, leases, 20, delay)
                results.append(dict(sensor_delay_ms=delay, trial=trial + 1, solo=solo,
                                    four_on_one_lease=same, twenty_across_five_leases=fleet,
                                    fleet_vs_solo=round(fleet['elapsed_ms'] / solo['elapsed_ms'], 3)))
        return dict(format='fresh-managed-telemetry/1', trials=results,
                    transport='Real signed gateway HTTPS, authority WS and WAL transactions on loopback',
                    sensor='Five scoped provider identities; 0 and 100 ms per independently claimed sample')
    finally:
        execution = getattr(getattr(site, 'daemon', None), 'execution', None)
        if execution is not None:
            try:
                async with asyncio.timeout(15), execution.acknowledged:
                    await execution.acknowledged.wait_for(lambda: execution.published >= execution.sequence)
            except TimeoutError:
                pass
        await site.cleanup()
        if execution is not None:
            await execution.close()
        site.directory.cleanup()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=pathlib.Path, required=True)
    args = parser.parse_args()
    Replica.setUpClass()
    try:
        data = asyncio.run(run())
        data['controller_source'] = revision(pathlib.Path(biomerte.__file__).resolve().parents[1])
        data['gateway_source'] = revision(os.environ['GATEWAY_SOURCE'])
        args.out.write_text(json.dumps(data, indent=2) + '\n')
    finally:
        Replica.tearDownClass()
