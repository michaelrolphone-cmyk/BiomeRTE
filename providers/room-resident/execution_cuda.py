"""Bind the existing variational worker to a single supervised Room tree.

The outer execution guard owns the lease, user, process group, cgroup budget
and preemption receipt for *all* descendants. A second auxiliary lease would
conflict with that receipt. Keep the existing CUDA release, primary-idle and
memory checks, inherited helper pipes and JS endpoint acceptance protocol.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import resource
import signal
import subprocess
import sys
import tempfile
import time

import textile_session_guard as guard
from textile_session_install import NODE_BINARY

ROOT = Path(__file__).resolve().parent


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def configuration(root, catalog, candidate):
    """Mac-side. A staged page and the numerical release must share one source."""
    from browser_page import owner_page
    root, catalog = Path(root), Path(catalog)
    release = json.loads((catalog/'release.json').read_bytes())
    raw = (catalog/'manifest.json').read_bytes()
    check(hashlib.sha256(raw).hexdigest() == release['bundle'], 'Solver manifest changed')
    manifest = json.loads(raw)
    spec = manifest.get('cuda') or {}
    check(spec.get('protocol') == guard.SOLVER_PROTOCOL
          and manifest['kernel'] == release['kernel'] == spec['kernel']
          and manifest['node_sha256'] == NODE_BINARY, 'Missing exact variational CUDA runtime')
    check(spec['gpu_uuid'] == candidate.device['uuid']
          and spec['driver_version'] == candidate.device['driver'], 'CUDA adapter changed')
    check({'textile_session_worker.mjs', 'textile_gpu.mjs', 'textile_session_guard.py',
           'rental_cpu_sandbox.py', 'web/textile_physics.js'} <= manifest['files'].keys(),
          'Incomplete solver source closure')
    for name, expected in manifest['files'].items():
        path = ROOT/name
        check(path.resolve() == path and path.is_relative_to(ROOT) and guard.sha(path) == expected,
              'Solver source changed: ' + name)
        if (root/name).exists():
            check(guard.sha(root/name) == expected, 'Staged solver source changed: ' + name)
    if (root/'host_bundle.html').exists():
        check((root/'host_bundle.html').read_bytes() == owner_page(), 'Staged renderer changed')
    for field in ('memory_bytes', 'pids', 'checkpoint_frames'):
        check(type(release[field]) is int and release[field] > 0, 'Invalid solver ' + field)
    timeout = release.get('transport_timeout_s')
    check(timeout is None or (type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0),
          'Invalid solver timeout')
    demand = candidate.demand
    check(release['memory_bytes'] < demand['memory_bytes'] and release['pids'] < demand['pids']
          and spec['vram_bytes'] < demand['gpu_bytes']
          and spec['reserve_bytes'] <= demand['primary_reserve_gpu_bytes'],
          'Combined Room budget cannot protect the primary and the solver')
    return dict(bundle=release['bundle'], kernel=release['kernel'], node=NODE_BINARY,
                binary=spec['sha256'], lease=candidate.host.key,
                deadline=float(candidate.host.row['deadline']), memory_bytes=release['memory_bytes'],
                pids=release['pids'], checkpoint_frames=release['checkpoint_frames'], timeout=timeout)


def admitted(config):
    """Recheck the actual lease, driver, binary and measured primary binding."""
    check(sys.platform == 'linux' and config['lease'] == os.getenv('ROOM_EXECUTION_LEASE')
          and time.time() < config['deadline'] == float(os.environ['ROOM_EXECUTION_DEADLINE']),
          'Colocated numerical lease expired or superseded')
    folder = ROOT/'solver'
    path = folder/'manifest.json'
    check(guard.sha(path) == config['bundle'], 'Installed numerical manifest differs')
    manifest = json.loads(path.read_bytes())
    spec = guard.cuda_release(manifest, config['memory_bytes'], config['lease'])
    check(spec and spec.get('protocol') == guard.SOLVER_PROTOCOL
          and spec['gpu_uuid'] == os.getenv('ROOM_EXECUTION_UUID')
          and spec['driver_version'] == os.getenv('ROOM_EXECUTION_DRIVER')
          and spec['kernel'] == config['kernel'] and spec['sha256'] == config['binary']
          and manifest['node_sha256'] == config['node'] == NODE_BINARY,
          'No exact qualified CUDA solver on the selected Room adapter')
    return spec


def opener(config, active):
    """Only a local Coordinator can consume dependent physical proposals."""
    from textile_session import Channel, Coordinator, SessionUnavailable, digest, wire
    admitted(config)
    class OwnedChannel(Channel):
        def current(self):
            return active() and time.time() < config['deadline'] and self.proc.poll() is None

    def open_asset(asset, frame):
        def local(epoch):
            remaining = config['deadline'] - time.time()
            if remaining <= 0 or not active():
                raise SessionUnavailable('Room ownership expired')
            launch = dict(config, asset_sha256=digest(wire(asset)))
            return OwnedChannel([sys.executable, '-B', str(ROOT/'execution_cuda.py'), wire(launch).decode()],
                                memory_bytes=config['memory_bytes'],
                                timeout=min(config['timeout'] or remaining, remaining))
        return Coordinator(asset, config['kernel'], local, body_frame=frame,
                           checkpoint_frames=config['checkpoint_frames'])
    open_asset.memory_bytes = config['memory_bytes']
    return open_asset


def run(config):
    """Single-threaded launcher. The Node worker owns the pipe to Coordinator."""
    spec = admitted(config)
    check(re.fullmatch('[0-9a-f]{64}', config['asset_sha256']), 'Invalid physical asset')
    check(guard.gpu_idle(spec), 'CUDA unavailable while primary is busy')
    folder = ROOT/'solver'
    memory = config['memory_bytes']
    pids = config['pids']
    def limit(address):
        resource.setrlimit(resource.RLIMIT_AS, (address, address))
        resource.setrlimit(resource.RLIMIT_NPROC, (pids, pids))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    stopped = False
    def stop(*_):
        nonlocal stopped
        stopped = True
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stop)
    # This private PID file tracks the child for exact local cleanup. Only
    # the outer supervisor writes the rental's shared admission directory.
    with tempfile.TemporaryDirectory(prefix='physical-') as tmp:
        device = guard.CudaChild(spec, Path(tmp), 'room')
        node = None
        try:
            env, fds = device.start(lambda: limit(spec['address_limit_bytes']), folder,
                                    installation=folder)
            env.update(PATH='/usr/bin:/bin', UV_THREADPOOL_SIZE='1', HOME=tmp,
                       TEXTILE_PHYSICAL_LOCAL='1', TEXTILE_GPU_ASSET=config['asset_sha256'])
            command = [str(folder/'node'), '--permission', '--allow-fs-read='+str(folder),
                       '--v8-pool-size=1', '--max-old-space-size='+str(max(1, memory//(4<<20))),
                       str(folder/'textile_session_worker.mjs')]
            node = subprocess.Popen(command, cwd=folder, env=env, pass_fds=fds,
                                    preexec_fn=lambda: limit(memory))
            device.detach()
            while not stopped and time.time() < config['deadline']:
                try:
                    node.wait(timeout=.25)
                    return
                except subprocess.TimeoutExpired:
                    pass
                if device.proc.poll() is not None or not guard.gpu_idle(spec, device.proc.pid):
                    break
                state = guard.fence.proc_state(node.pid)
                if not state:
                    break
                device.account(state)
                if device.closed or state['rss'] > memory or state['threads'] > pids:
                    break
        finally:
            try:
                device.close()
            finally:
                if node is not None:
                    if node.poll() is None:
                        node.kill()
                    node.wait()


if __name__ == '__main__':
    try:
        run(json.loads(sys.argv[1]))
    except guard.CUDA_FAILURES as exc:
        print(json.dumps(dict(kind='error', reason=str(exc)[:240])), flush=True)
