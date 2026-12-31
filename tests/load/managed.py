"""Replay one workload at the managed-controller boundary; see docs/perf/README.md."""
import argparse
import asyncio
import contextvars
import json
import hashlib
import math
import os
import pathlib
import subprocess
import time
import uuid
from collections import Counter, defaultdict
from contextlib import ExitStack
from unittest.mock import patch

from aiohttp import WSMsgType
from biomerte import controller_checkpoint, service_daemon
from biomerte.api import OPERATIONS
from replica import Replica

MODES = ('pi-online', 'pi-slow', 'pi-offline', 'heroku-stall')


def percentiles(values):
    ordered = sorted(values)
    return {key: round(ordered[math.ceil(p*len(ordered))-1], 3) if ordered else None
            for key, p in [('p50', .5), ('p95', .95), ('max', 1)]}


def summary(rows):
    result = {}
    for label in sorted({row['band'] for row in rows}):
        group = [r for r in rows if r['band'] == label]
        result[label] = dict(count=len(group), statuses=dict(Counter(str(r['status']) for r in group)),
                             elapsed_ms=percentiles(r['elapsed_ms'] for r in group),
                             successful_ms=percentiles(r['elapsed_ms'] for r in group if r['status'] == 200))
    return result


class SocketTimes:
    """Tap real socket receipt and reply even when the running build has no metrics."""
    def __init__(self, ws, observer):
        self.ws, self.observer = ws, observer

    def __getattr__(self, attr):
        return getattr(self.ws, attr)

    async def __aiter__(self):
        async for event in self.ws:
            if event.type == WSMsgType.TEXT:
                msg = json.loads(event.data)
                if self.observer.enabled and msg.get('type') == 'call':
                    self.observer.receive(msg)
            yield event

    async def send_json(self, value, *args, **kwargs):
        await self.ws.send_json(value, *args, **kwargs)
        self.observer.reply(value)


class Observe:
    def __init__(self):
        self.enabled = False
        self.active = {}
        self.socket = []
        self.socket_span = None
        self.wait = defaultdict(list)
        self.peak = 0
        self.active_count = 0
        self.read_context = contextvars.ContextVar('load_read', default=None)
        self.publications = Counter()
        self.stages = defaultdict(list)

    def receive(self, msg):
        now = time.monotonic()
        if self.socket_span is None:
            self.socket_span = [now, now]
        self.active[msg['id']] = (now, service_daemon.AuthorityDaemon.authority_request_band(msg))

    def reply(self, result):
        item = self.active.pop(result.get('id'), None)
        if item:
            start, band = item
            end = time.monotonic()
            self.socket_span[1] = end
            self.socket.append(dict(band=band, status=result['status'], elapsed_ms=(end-start)*1000))

    def instrument(self, stack):
        if hasattr(service_daemon, 'StageTimes'):
            report = service_daemon.StageTimes.report
            def capture(stages, activity, count=1):
                if self.enabled:
                    for name, seconds in stages.seconds.items():
                        self.stages[(activity, name)].append(seconds * 1000)
                return report(stages, activity, count)
            stack.enter_context(patch.object(service_daemon.StageTimes, 'report', capture))
        cls = service_daemon.AuthorityDaemon
        serve = cls.serve_controller_socket
        async def serve_timed(obj, ws):
            return await serve(obj, SocketTimes(ws, self))
        stack.enter_context(patch.object(cls, 'serve_controller_socket', serve_timed))
        for method in ('dispatch', 'dispatch_managed_reads'):
            if not hasattr(cls, method):
                continue
            original = getattr(cls, method)
            async def dispatch(obj, arg, *args, original=original, **kwargs):
                messages = arg if isinstance(arg, list) else [arg]
                records = [self.active[m['id']] for m in messages if m['id'] in self.active]
                for start, band in records:
                    self.wait[band].append((time.monotonic()-start)*1000)
                ops = [(m.get('envelope') or {}).get('operation') for m in messages]
                writes = {OPERATIONS[op][2] for op in ops if op in OPERATIONS}
                label = 'read' if writes == {False} else ('write' if writes == {True} else 'mixed')
                token = self.read_context.set(label)
                self.active_count += len(records)
                self.peak = max(self.peak, self.active_count)
                try:
                    return await original(obj, arg, *args, **kwargs)
                finally:
                    self.active_count -= len(records)
                    self.read_context.reset(token)
            stack.enter_context(patch.object(cls, method, dispatch))
        publish = controller_checkpoint.publish_controller
        async def counted(*args, **kwargs):
            if self.enabled:
                self.publications[self.read_context.get() or 'background'] += 1
            return await publish(*args, **kwargs)
        stack.enter_context(patch.object(controller_checkpoint, 'publish_controller', counted))


async def workload(site, mode):
    rows = []
    async def call(label, op, args):
        rid = uuid.uuid4().hex
        status, value, timing = await site.call_measured(op, args, rid)
        rows.append(dict(band=label, op=op, status=status, **timing))
        return status, value

    async def read(index):
        i = index % 6
        if i < 4:
            op, args = [('system.info', {}), ('cap.status', {'operation': 'load-status'}),
                        ('cap.resource.status', {'resource':'load.0'}),
                        ('system.discovery', {'section':'operations', 'limit':5})][i]
            await call(op, op, args)
            return
        sensor = 'vision' if i == 4 else 'ahrs'
        label = 'robot.' + sensor + '.status'
        op_id = uuid.uuid4().hex
        start = time.monotonic()
        status, action = await call(label+'.invoke', 'cap.invoke', dict(
            lease=getattr(site, sensor+'_lease'), inputs={}, operation=op_id, release_after_result=False))
        if status == 200:
            claim = dict(provider='load-worker', operation=op_id, generation=action['generation'])
            status, _ = await call('provider.claim', 'provider.claim', claim)
        if status == 200:
            status, _ = await call('provider.result', 'provider.result', dict(
                claim, state='succeeded', result={'result':{'fixture_sensor':sensor}}))
        if status == 200:
            status, action = await call('cap.status', 'cap.status', {'operation':op_id})
            if action.get('result') != {'result':{'fixture_sensor':sensor}}:
                status = 'invalid_provider_result'
        rows.append(dict(band=label+'.roundtrip', op='provider_lifecycle', status=status,
                         elapsed_ms=(time.monotonic()-start)*1000))

    async def lease(index):
        resource = f'load.{index}'
        status, granted = await call('cap.acquire', 'cap.acquire', dict(
            task=uuid.uuid4().hex, contract='core.echo:1', resource=resource, enqueue=False))
        if status in (200, 202) and granted.get('state') in ('bound','fencing','held'):
            await call('cap.release', 'cap.release', {'lease': granted['id']})

    await site.set_fault(mode)
    started = time.monotonic()
    await asyncio.gather(*(read(i) for i in range(20)), *(lease(i) for i in range(4)))
    return time.monotonic()-started, rows


def revision(path):
    sha = subprocess.check_output(['git','-C',str(path),'rev-parse','HEAD'], text=True).strip()
    files = sorted((pathlib.Path(path) / 'biomerte').rglob('*.py'))
    digest = hashlib.sha256()
    for file in files:
        digest.update(str(file.relative_to(path)).encode() + b'\0' + hashlib.sha256(file.read_bytes()).digest())
    dirty = subprocess.run(['git','-C',str(path),'diff','--quiet','HEAD']).returncode != 0
    return dict(commit=sha, modified=dirty, python_tree_sha256=digest.hexdigest())


async def read_wave(site, obs):
    # Pre-sign envelopes to exclude client-side openssl processes from the
    # authority throughput comparison. Every read uses a distinct request ID.
    ops = [('system.info', {}), ('cap.resource.status', {'resource': 'load.0'}),
           ('system.discovery', {'section': 'operations', 'limit': 5}),
           ('cap.status', {'operation': 'load-saved-vision'}),
           ('cap.status', {'operation': 'load-saved-ahrs'})]
    envelopes = [site.signed(*ops[i % len(ops)], consumer=True) for i in range(20)]
    url = site.origin + '/api/controller-runtimes/' + site.identity['node'] + '/call'
    async def run(items):
        start = time.monotonic()
        values = await asyncio.gather(*(site.post(url, msg) for msg in items))
        return dict(elapsed_ms=round((time.monotonic()-start)*1000, 3),
                    statuses=dict(Counter(str(status) for status, _ in values)))
    solo = await run([envelopes[3]])
    obs.enabled = True
    burst = await run(envelopes)
    result = dict(solo=solo, burst=burst, authority_socket=summary(obs.socket),
                  publication_attempts=dict(obs.publications))
    obs.enabled = False
    obs.socket.clear()
    obs.wait.clear()
    obs.publications.clear()
    obs.peak = 0
    async def rpc(item):
        reply = await site.services.rpc('load-controller', {'type':'call', 'envelope':item})
        return reply['status'], reply

    async def direct(items):
        # Send each signed call individually through the registered production
        # authority WebSocket. This removes HTTP, TLS, ingress JSON and routing.
        start = time.monotonic()
        replies = await asyncio.gather(*(rpc(msg) for msg in items))
        return dict(elapsed_ms=round((time.monotonic()-start)*1000, 3),
                    statuses=dict(Counter(str(status) for status, _ in replies)))
    async def timed_comparison(fn, requests):
        obs.socket_span = None
        obs.socket.clear()
        obs.enabled = True
        try:
            timing = await fn(requests)
        finally:
            obs.enabled = False
        timing['authority_received'] = len(obs.socket)
        if obs.socket_span:
            first_received, last_sent = obs.socket_span
            timing['authority_socket_span_ms'] = round((last_sent - first_received) * 1000, 3)
            timing['authority_rpc_ms'] = percentiles(entry['elapsed_ms'] for entry in obs.socket)
        return timing

    for boundary, fn in [('gateway_https', run), ('authority_websocket', direct)]:
        comparisons = []
        for _ in range(3):
            same = [site.signed('cap.status', {'operation':'load-saved-vision'}, consumer=True) for _ in range(21)]
            one = await timed_comparison(fn, same[:1])
            many = await timed_comparison(fn, same[1:])
            comparisons.append(dict(solo=one, wave=many, ratio=round(many['elapsed_ms']/one['elapsed_ms'], 2)))
        result.setdefault('same_telemetry_result_20_vs_1', {})[boundary] = comparisons
    obs.socket.clear()
    obs.wait.clear()
    obs.publications.clear()
    obs.peak = 0
    obs.stages.clear()
    return result


async def measure(mode, use_lan):
    site = Replica()
    observer = Observe()
    with ExitStack() as stack:
        observer.instrument(stack)
        try:
            await site.setup_cluster(use_lan)
            online_read_wave = await read_wave(site, observer)
            observer.enabled = True
            seconds, rows = await workload(site, mode)
            runtime_metrics = getattr(service_daemon, 'metrics', None)
            return dict(mode=mode, pre_fault_read_wave=online_read_wave, duration_s=round(seconds,3), calls=summary(rows), samples=rows,
                        authority_socket=summary(observer.socket), admitted_without_reply=len(observer.active),
                        queue_wait_ms={k:percentiles(v) for k,v in observer.wait.items()},
                        stage_times_ms=[dict(activity=activity, stage=stage, count=len(samples), **percentiles(samples))
                                        for (activity, stage), samples in sorted(observer.stages.items())],
                        peak_dispatched_requests=observer.peak,
                        observed_http_requests=dict(site.paths), observed_lan_requests=dict(site.lan_paths),
                        observed_http_requests_per_s=round(sum(site.paths.values())/seconds,3),
                        observed_publication_attempts=dict(observer.publications),
                        delayed_pi_messages=site.delayed_messages, stalled_gateway_requests=site.stalled_requests,
                        daemon_metrics_process_snapshot=runtime_metrics.snapshot() if runtime_metrics else None)
        finally:
            # Return the injected transport to full speed before draining a
            # background publish or old connection already executing an RPC.
            site.slow_pi = False
            site.stall_until = 0
            if getattr(getattr(site, 'daemon', None), 'execution', None):
                exec_state = site.daemon.execution
                try:
                    async with asyncio.timeout(15):
                        async with exec_state.acknowledged:
                            await exec_state.acknowledged.wait_for(lambda: exec_state.published >= exec_state.sequence)
                except TimeoutError:
                    pass
            await site.cleanup()
            execution = getattr(getattr(site, 'daemon', None), 'execution', None)
            if execution is not None:
                await execution.close()
            site.directory.cleanup()


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode', choices=(*MODES, 'all'), default='all')
    p.add_argument('--lan', action='store_true', help='Advertise pinned HTTPS endpoints on the replica LAN')
    p.add_argument('--out', type=pathlib.Path, required=True)
    args = p.parse_args()
    report = dict(format='managed-runtime-load/1', environment='isolated loopback TLS, two SQLite helpers',
                  controller_source=revision(pathlib.Path(service_daemon.__file__).resolve().parents[1]),
                  gateway_source=revision(os.environ['GATEWAY_SOURCE']), lan_enabled=args.lan, results=[])
    Replica.setUpClass()
    try:
        for mode in MODES if args.mode=='all' else [args.mode]:
            report['results'].append(await measure(mode, args.lan))
            args.out.parent.mkdir(parents=True, exist_ok=True)
            temp = args.out.with_suffix('.tmp')
            temp.write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
            temp.replace(args.out)
    finally:
        Replica.tearDownClass()


if __name__=='__main__':
    asyncio.run(main())
