"""Place a complete Room host on an *existing* primary lease.

This module is Mac-side only. The checkout used for qualification also supplies
the bytes for the launch. The rented worker never receives the lease receipt,
SSH key, guardian settings, or any owner files outside the explicit code list.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
from dataclasses import dataclass
from pathlib import Path
import re
import shlex
import socket
import subprocess
import threading
import time
import uuid
import zipfile

import rental_cpu as rental
import vast_compute as vast

ROOT = Path(__file__).resolve().parent
ERRORS = (ValueError, KeyError, OSError, RuntimeError, TypeError, subprocess.SubprocessError)


@dataclass(frozen=True)
class Candidate:
    host: rental.Host
    device: dict
    demand: dict

    @property
    def key(self):
        # Bind the lease, driver, browser and actual adapter, not an offer name.
        return rental.identity([self.host.key, self.device])


@dataclass(frozen=True)
class Trial:
    """One end-to-end replay. workload_sha256 binds inputs, renderer and settings."""
    source_sha256: str
    workload_sha256: str
    host_key: str
    wall_s: float
    accepted_sim_s: float
    distinct_frames: int
    first_frame_ms: float
    input_ms: float
    sensory_ms: float
    migration_ms: float
    primary_p95_ms: float
    physical_exact: bool
    renderer: str
    telemetry: dict

    def valid(self):
        positive = (self.wall_s, self.accepted_sim_s, self.first_frame_ms, self.input_ms,
                    self.sensory_ms, self.primary_p95_ms)
        return (self.physical_exact is True and type(self.distinct_frames) is int
                and self.distinct_frames > 0
                and all(isinstance(x, str) and re.fullmatch('[0-9a-f]{64}', x)
                        for x in (self.source_sha256, self.workload_sha256))
                and all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in positive)
                and type(self.migration_ms) in (int, float)
                and math.isfinite(self.migration_ms) and self.migration_ms >= 0)


def hardware_verified(renderer, telemetry, device):
    """Tie the actual Room WebGL context to the GPU process in the same tree."""
    if not isinstance(renderer, str) or not isinstance(telemetry, dict):
        return False
    if re.search('software|swiftshader|llvmpipe|softpipe|lavapipe|basic render|virgl', renderer, re.I):
        return False
    name = re.sub('[^a-z0-9]', '', str(device.get('name', '')).lower())
    return bool(name and name in re.sub('[^a-z0-9]', '', renderer.lower())
                and telemetry.get('device') == device
                and type(telemetry.get('gpu_process_pid')) is int
                and telemetry['gpu_process_pid'] > 0)


def choose(local: Trial, candidates, *, horizon_s):
    """Keep the exact CPU control unless a measured replay wins after handoff.

    wall_s is sustained time, exclusive of startup and migration. No kernel
    counters enter this decision. A faster run with worse primary response,
    perception, visible latency or accepted frame cadence is not promoted.
    """
    if (not local.valid() or local.host_key != 'local' or type(horizon_s) not in (int, float)
            or not math.isfinite(horizon_s) or horizon_s <= 0):
        return None
    winner, best = None, horizon_s * local.accepted_sim_s / local.wall_s
    for host, trial in candidates:
        if (not trial.valid() or trial.host_key != host.key
                or (trial.source_sha256, trial.workload_sha256) != (local.source_sha256, local.workload_sha256)
                or not hardware_verified(trial.renderer, trial.telemetry, host.device)
                or trial.telemetry.get('source_sha256') != trial.source_sha256
                or trial.primary_p95_ms > local.primary_p95_ms
                or trial.input_ms > local.input_ms or trial.sensory_ms > local.sensory_ms
                or trial.distinct_frames / trial.wall_s < local.distinct_frames / local.wall_s):
            continue
        available_s = min(horizon_s, float(host.host.row['deadline']) - time.time())
        useful_s = available_s - (trial.migration_ms + trial.first_frame_ms) / 1000
        delivered = useful_s * trial.accepted_sim_s / trial.wall_s
        if delivered > best:
            winner, best = host, delivered
    return winner


def _eligible(settings, host):
    if not rental.current(settings, host) or time.time() >= float(host.row['deadline']):
        return False
    # Observe a scheduled stop as soon as requested, before the provider
    # changes state. Never resume a sleeping lease or extend its deadline.
    directory = host.receipt.parent
    control = directory / 'compute-control.json'
    if (directory / 'stop').exists():
        return False
    if control.exists():
        row = json.loads(control.read_text())
        if row.get('instanceId') != host.row['id'] or row.get('desired') != 'running':
            return False
    return True


def _command():
    # Fixed supervisor + the existing auxiliary epoch implementation. No
    # imports or installation into the primary's Python site-packages.
    sandbox = rental.SOURCE.read_text()
    guard = (ROOT / 'execution_guard.py').read_text()
    graphics = (ROOT / 'execution_graphics.py').read_text()
    prefix = ('import sys,types\nfence=types.ModuleType("rental_cpu_sandbox")\n'
              'sys.modules[fence.__name__]=fence\nexec(' + repr(sandbox) + ',fence.__dict__)\n')
    prefix += ('gfx=types.ModuleType("execution_graphics")\n'
               'sys.modules[gfx.__name__]=gfx\ngfx._source=' + repr(graphics) + '\n'
               'exec(gfx._source,gfx.__dict__)\n')
    return 'python3 -I -u -B -c ' + shlex.quote(prefix + guard)


def _config(host, demand):
    return dict(lease=host.key, deadline=float(host.row['deadline']),
                primary_reserve_bytes=rental.primary_reserve(host), **demand)


def available(settings, *, memory_bytes, cpu, primary_reserve_gpu_bytes, gpu_bytes, pids=512,
              errors=None):
    """Discover only already running leases. Return [] on unavailable telemetry."""
    if (any(type(v) is not int or v <= 0 for v in (memory_bytes, primary_reserve_gpu_bytes, gpu_bytes, pids))
            or type(cpu) not in (float, int) or not math.isfinite(cpu) or cpu < 1):
        raise ValueError('Declare CPU, RSS, thread, VRAM and primary GPU reserve budgets')
    demand = dict(memory_bytes=memory_bytes, cpu=cpu, primary_reserve_gpu_bytes=primary_reserve_gpu_bytes,
                  gpu_bytes=gpu_bytes, pids=pids)
    if errors is None:
        errors = []
    found = []
    try:
        hosts = rental.inventory(settings)
    except ERRORS as exc:
        errors.append('Inventory unavailable: ' + type(exc).__name__)
        return []
    for host in hosts:
        try:
            if not _eligible(settings, host):
                continue
            payload = dict(_config(host, demand), mode='probe')
            raw = vast.run_ssh(vast.ssh_args(host.instance, settings), _command(),
                               data=rental.canonical(payload).encode() + b'\n', timeout=25)
            result = json.loads(raw)
            if result.get('status') == 'eligible' and _eligible(settings, host):
                found.append(Candidate(host, result['device'], demand))
            else:
                errors.append(result.get('reason', 'No spare capacity'))
        except ERRORS as exc:
            errors.append('Probe unavailable: ' + type(exc).__name__)
    return found


def _bundle(source, files):
    source = Path(source).resolve()
    out = io.BytesIO()
    manifest = {}
    with zipfile.ZipFile(out, mode='w') as archive:
        for name in sorted(map(str, files)):
            path = source / name
            if (name in manifest or Path(name).as_posix() != name or path != path.resolve()
                    or not path.is_relative_to(source) or '..' in Path(name).parts
                    or Path(name).is_absolute() or not path.is_file()
                    or any(part.startswith('.') for part in Path(name).parts)
                    or not re.fullmatch(r'(?:[\w.-]+\.(?:py|json|js|cc|html|mjs)|(?:web|native|android|node_modules/three)/[\w./-]+)', name)):
                raise ValueError('Expected unique source files within the Room runtime')
            raw = path.read_bytes()
            manifest[name] = hashlib.sha256(raw).hexdigest()
            archive.writestr(name, raw, compress_type=zipfile.ZIP_DEFLATED)
    if 'execution_host.py' not in manifest:
        raise ValueError('Room execution entry point missing')
    return out.getvalue(), rental.identity(manifest)


def source_digest(source, files):
    return _bundle(source, files)[1]


class Endpoint:
    """A single forwarded, authenticated service. Never a per-interval RPC."""
    def __init__(self, settings, candidate, proc, local_port, authority=None, epoch=None):
        self.url = 'http://127.0.0.1:%d' % local_port
        self.settings, self.candidate, self.proc = settings, candidate, proc
        self.authority, self.epoch = authority, epoch
        self.ready, self.closed = threading.Event(), threading.Event()
        self.report = {}
        self.quiescent = False
        self.reason = 'Host disconnected before admission'
        self.last = 0.

    def telemetry(self):
        return dict(self.report)

    def hardware_ready(self, renderer):
        return self.current() and hardware_verified(renderer, self.telemetry(), self.candidate.device)

    def _live(self):
        try:
            if self.authority is not None:
                owner = self.authority.status()
                if not (owner['active'] and owner['host_id'] == self.candidate.key and owner['epoch'] == self.epoch):
                    return False
            return (not self.closed.is_set() and self.proc.poll() is None
                    and _eligible(self.settings, self.candidate.host))
        except ERRORS:
            return False

    def current(self):
        return self._live() and self.ready.is_set() and time.monotonic() - self.last < 5

    def _monitor(self):
        try:
            for line in self.proc.stdout:
                row = json.loads(line)
                if row.get('status') == 'ready':
                    self.report = row
                    self.last = time.monotonic()
                    self.ready.set()
                elif row.get('status') == 'stopped':
                    self.quiescent = row.get('quiescent') is True
                    self.reason = row.get('reason', 'Retired')
                    break
        except ERRORS:
            self.reason = 'Invalid guard telemetry'
        finally:
            self.closed.set()
            self.ready.set()

    def _keepalive(self):
        # Out-of-band lease health only. No frame, geometry or solver action
        # depends on a synchronous answer to these one-way messages.
        try:
            while self._live():
                self.proc.stdin.write(b'.')
                self.proc.stdin.flush()
                self.closed.wait(1)
        except (OSError, ValueError):
            pass
        finally:
            self.closed.set()
            with contextlib.suppress(OSError):
                self.proc.stdin.close()


@contextlib.contextmanager
def launch(settings, candidate, *, source, files, port, epoch, stdin, timeout=90, expected_sha256=None, authority=None):
    """Isolated supervised launch. Transfer only code and one bootstrap line."""
    host = candidate.host
    payload = json.loads(stdin)
    if (not isinstance(payload, dict) or payload.get('host_id') != candidate.key
            or type(port) is not int or not 1024 <= port <= 65535
            or type(epoch) is not int or epoch < 1):
        raise ValueError('Exact host identity, ownership epoch and private port required')
    raw, digest = _bundle(source, files)
    if expected_sha256 is not None and expected_sha256 != digest:
        raise RuntimeError('Room source no longer matches qualification')
    config = dict(_config(host, candidate.demand), device=candidate.device, mode='launch',
                  operation=uuid.uuid4().hex, source_sha256=digest, archive_size=len(raw),
                  archive_sha256=hashlib.sha256(raw).hexdigest(), epoch=epoch, port=port)
    if not _eligible(settings, host):
        raise RuntimeError('Existing rental retired')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        local = sock.getsockname()[1]
    ssh = vast.ssh_args(host.instance, settings)
    forward = '127.0.0.1:%d:127.0.0.1:%d' % (local, port)
    argv = [*ssh[:-1], '-T', '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=3',
            '-o', 'ServerAliveCountMax=2', '-L', forward, ssh[-1], _command()]
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        endpoint = Endpoint(settings, candidate, proc, local, authority, epoch)
        monitor = threading.Thread(target=endpoint._monitor, daemon=True)
        monitor.start()
        pulse = threading.Thread(target=endpoint._keepalive, daemon=True)
        try:
            proc.stdin.write(rental.canonical(config).encode() + b'\n')
            proc.stdin.write(raw)
            proc.stdin.write(rental.canonical(payload).encode() + b'\n')
            proc.stdin.flush()
            pulse.start()
            if not endpoint.ready.wait(timeout) or not endpoint.current():
                raise RuntimeError(endpoint.reason)
            if endpoint.report.get('source_sha256') != digest or endpoint.report.get('device') != candidate.device:
                raise RuntimeError('Mismatched Room runtime')
            yield endpoint
        finally:
            endpoint.closed.set()
            if pulse.ident is not None:
                pulse.join(timeout=2)
            else:
                with contextlib.suppress(OSError):
                    proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            monitor.join(timeout=2)
