"""Fixed Linux supervisor for one isolated Room process tree, sent over SSH.

Only the Mac-side control plane chooses code and launch budgets. The worker
never receives this channel, its SSH session, or the primary environment.
"""
import ctypes
import hashlib
import io
import json
import math
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time
from xml.etree import ElementTree

import execution_graphics as graphics
from execution_graphics import worker_user
import rental_cpu_sandbox as fence


def check(condition, reason):
    if not condition:
        raise fence.Unavailable(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def gpu():
    """A visible GPU and spare VRAM alone are *not* hardware-render proof."""
    xml = subprocess.check_output(['/usr/bin/nvidia-smi', '-q', '-x'], timeout=1.5,
                                  stderr=subprocess.DEVNULL)
    root = ElementTree.fromstring(xml)
    # Without an unambiguous graphics adapter binding an allocation on one
    # device must not authorize Chrome on another.
    check(len(root.findall('gpu')) == 1, 'No unique graphics adapter')
    item = root.find('gpu')
    device = dict(name=item.findtext('product_name'), uuid=item.findtext('uuid'),
                  driver=root.findtext('driver_version'), minor=item.findtext('minor_number'))
    check(all(device.values()) and device['minor'].isdigit(), 'Missing driver identity')
    free = int(item.findtext('fb_memory_usage/free').split()[0]) * 1024**2
    usage = int(item.findtext('utilization/gpu_util').split()[0])
    check(free >= 0 and 0 <= usage <= 100, 'Invalid GPU accounting')
    return device, free, usage


def runtime():
    # Root's PATH, render-node access and libraries do not establish worker
    # compatibility. Inspect the exact child identity with its isolated env.
    report = graphics.inventory()
    errors = graphics.blockers(report)
    check(not errors, '; '.join(errors))
    check(hasattr(os, 'pidfd_open') and hasattr(signal, 'pidfd_send_signal'),
          'Exact process fence unavailable')
    device, free, usage = gpu()
    device.update(browser=report['browser'], python=report['python'],
                  renderer_args=graphics.CHROME_GPU_ARGS, worker=report['uid'])
    return report['chrome'], device, free, usage


def room_tree():
    """All descendants, including Chrome grandchildren in separate sessions."""
    parents = {}
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields = path.read_text().rsplit(')', 1)[1].split()
            parents.setdefault(int(fields[1]), []).append((int(path.parent.name), fields[19]))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            pass
    pending, found = [os.getpid()], {}
    while pending:
        parent = pending.pop()
        for pid, start in parents.get(parent, ()):
            state = fence.proc_state(pid)
            if state and state['start'] == start and pid not in found:
                found[pid] = state
                pending.append(pid)
    return found


def graphics_pid(tree, device):
    """Corroborate the source WebGL renderer with a matching device descriptor."""
    node = '/dev/nvidia' + device['minor']
    for pid in tree:
        proc = Path('/proc') / str(pid)
        try:
            args = (proc / 'cmdline').read_bytes().split(b'\0')
            if b'--type=gpu-process' not in args or any(
                    arg.split(b'=', 1)[0] in (b'--no-sandbox', b'--disable-gpu-sandbox') for arg in args):
                continue
            if owns_fd(pid, {node}) and (fence.proc_state(pid) or {}).get('start') == tree[pid]['start']:
                return pid
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            pass
    return None


def stop_tree(proc):
    """As child subreaper, retain custody even across fork and setsid."""
    until = time.monotonic() + 5
    while time.monotonic() < until:
        for pid, state in room_tree().items():
            check(fence.portable_kill(dict(pid=pid, start=state['start'])),
                  'Room process did not retire')
        proc.poll()
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            return
        time.sleep(.02)
    raise fence.Unavailable('Room descendants remain unreconciled')


def unpack(raw, root, cfg):
    import zipfile
    check(len(raw) == cfg['archive_size'] and digest(raw) == cfg['archive_sha256'],
          'Unverified Room archive')
    manifest = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        check(sum(row.file_size for row in z.infolist()) <= cfg['memory_bytes'],
              'Source staging exceeds declared budget')
        for row in z.infolist():
            path = root / row.filename
            check(path.resolve() == path and path.is_relative_to(root) and row.filename not in manifest,
                  'Unsafe Room source path')
            path.parent.mkdir(exist_ok=True, parents=True)
            data = z.read(row)
            with path.open('xb') as out:
                out.write(data)
            manifest[row.filename] = digest(data)
    actual = digest(json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode())
    check(actual == cfg['source_sha256'] and 'execution_host.py' in manifest,
          'Installed Room source mismatch')


def listening(pid, port):
    """Do not forward the bearer to a different process already using this port."""
    # SSH forwarding and the worker share the guard's network namespace.
    addresses = {line.split()[9] for line in Path('/proc/self/net/tcp').read_text().splitlines()[1:]
                 if line.split()[1] == '0100007F:%04X' % port and line.split()[3] == '0A'}
    return bool(addresses) and owns_fd(pid, {'socket:[' + inode + ']' for inode in addresses})


def owns_fd(pid, expected):
    directory = Path('/proc') / str(pid) / 'fd'
    try:
        for fd in directory.iterdir():
            try:
                if os.readlink(fd) in expected:
                    return True
            except FileNotFoundError:
                pass
    except PermissionError:
        # A container root without CAP_SYS_PTRACE cannot inspect an
        # unprivileged child's descriptors. Ask as the worker's own UID.
        # No elevated capability or broader /proc access is requested.
        user = worker_user()
        if not user:
            return False
        probe = """import os, sys
for name in os.listdir(sys.argv[1]):
    try:
        if os.readlink(os.path.join(sys.argv[1], name)) in sys.argv[2:]:
            sys.exit(0)
    except FileNotFoundError:
        pass
sys.exit(1)
"""
        result = subprocess.run([sys.executable, '-I', '-B', '-S', '-c', probe, str(directory), *expected],
                                env={}, cwd='/', stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=1, **user)
        return result.returncode == 0
    return False


def admit(cfg, marker, cg):
    check(time.time() < cfg['deadline'] and not (marker / 'preempt').exists(),
          'Expired or fenced primary lease')
    before, _, events = fence.portable_sample(cg, marker)
    time.sleep(.25)
    after, active, latest = fence.portable_sample(cg, marker)
    limits = fence.budget(before, after, fence.cpu_capacity(cg), cfg['primary_reserve_bytes'])
    check(not pressure(events, latest) and limits['cpu'] >= cfg['cpu']
          and limits['memory'] >= cfg['memory_bytes'] + sum(row['memory'] for _, row, _ in active),
          'Insufficient spare CPU or RAM')
    return after, latest


def pressure(old, new):
    return any(new.get(k, 0) > old.get(k, 0) for k in ('high', 'max', 'oom', 'oom_kill'))


def supervise(cfg, marker, cg, proc, generation, initial_free, before, events, stopped):
    last, old_cpu = time.monotonic(), 0.
    device = cfg['device']
    ready = False
    while not stopped() and proc.poll() is None:
        if select.select([0], [], [], .25)[0]:
            pulse = os.read(0, 4096)
            if not pulse:
                break
            check(not pulse.strip(b'.'), 'Invalid supervision heartbeat')
            last = time.monotonic()
        check(time.monotonic() - last < 5 and time.time() < cfg['deadline']
              and fence.epoch(marker) == generation and not (marker / 'preempt').exists(),
              'Room lease heartbeat or primary fence retired')
        tree = room_tree()
        rss = sum(x['rss'] for x in tree.values())
        threads = sum(x['threads'] for x in tree.values())
        cpu = sum(x['cpu'] for x in tree.values())
        after, active, latest = fence.portable_sample(cg, marker)
        # portable_sample includes the supervisor only. Attribute every child
        # as auxiliary so that the primary growth calculation remains honest.
        after = fence.Sample(after.cpu_seconds, after.aux_seconds + cpu, after.at, after.memory,
                             after.aux_memory + rss, after.limit)
        limits = fence.budget(before, after, fence.cpu_capacity(cg), cfg['primary_reserve_bytes'])
        used_cpu = max(0., cpu - old_cpu) / (after.at - before.at)
        check(not pressure(events, latest) and limits['cpu'] >= cfg['cpu']
              and limits['memory'] >= sum(row['memory'] for _, row, _ in active)
              and rss <= cfg['memory_bytes'] and threads <= cfg['pids'],
              'Primary pressure or Room resource overrun')
        before, events, old_cpu = after, latest, cpu
        info, free, util = gpu()
        check(all(device[k] == v for k, v in info.items())
              and free >= cfg['primary_reserve_gpu_bytes']
              and initial_free - free <= cfg['gpu_bytes'], 'Primary GPU reserve exhausted')
        if not ready:
            ready = listening(proc.pid, cfg['port'])
        if ready:
            print(json.dumps(dict(status='ready', device=device, gpu_process_pid=graphics_pid(tree, device),
                              free_gpu_bytes=free, gpu_percent=util, room_rss_bytes=rss,
                              room_threads=threads, room_cpu=used_cpu, primary_cpu=limits['primary_cpu'],
                              primary_memory_bytes=limits['primary_memory'], source_sha256=cfg['source_sha256'])),
                  flush=True)


SOLVER_INSTALLATION = Path('/workspace/biome-rental-cpu-runtime')


def stage_solver(cfg, root, bootstrap):
    """Copy only pinned numerical code into this tree before dropping UID.

    The installation and root-owned admission marker remain private. No code
    from the staged host or catalog is imported by this SSH supervisor.
    """
    physical = json.loads(bootstrap).get('colocated_physical')
    if physical is None:
        return set()
    import re
    check(all(re.fullmatch('[a-f0-9]{64}', physical[key])
              for key in ('bundle', 'binary', 'node', 'kernel')), 'Invalid numerical digests')
    check(physical['lease'] == cfg['lease'] and physical['deadline'] == cfg['deadline']
          and 0 < physical['memory_bytes'] < cfg['memory_bytes']
          and 0 < physical['pids'] < cfg['pids'], 'Numerical allocation outside Room lease')
    install = SOLVER_INSTALLATION
    source = install/'textile'/physical['bundle']
    dest = root/'solver'
    dest.mkdir()
    remaining = cfg['memory_bytes']

    def copy(path, target, expected, executable=False):
        nonlocal remaining
        check(path == path.resolve() and path.is_relative_to(install)
              and path.is_file() and not path.stat().st_mode & 0o022
              and target == target.resolve() and target.is_relative_to(dest),
              'Unsafe staged numerical source')
        target.parent.mkdir(exist_ok=True, parents=True)
        h = hashlib.sha256()
        with path.open('rb') as src, target.open('xb') as dst:
            for block in iter(lambda: src.read(1<<20), b''):
                remaining -= len(block)
                check(remaining >= 0, 'Numerical staging exceeds Room allocation')
                h.update(block)
                dst.write(block)
        check(h.hexdigest() == expected, 'Staged numerical digest mismatch')
        target.chmod(0o500 if executable else 0o400)

    copy(source/'manifest.json', dest/'manifest.json', physical['bundle'])
    manifest = json.loads((dest/'manifest.json').read_bytes())
    spec = manifest['cuda']
    check(spec['protocol'] == 'variational-v2' and physical['kernel'] == manifest['kernel']
          and physical['node'] == manifest['node_sha256'] and spec['sha256'] == physical['binary']
          and spec['gpu_uuid'] == cfg['device']['uuid']
          and spec['driver_version'] == cfg['device']['driver']
          and 0 < spec['vram_bytes'] < cfg['gpu_bytes']
          and 0 < spec['reserve_bytes'] <= cfg['primary_reserve_gpu_bytes'],
          'Solver release outside device reservation')
    for name, expected in manifest['files'].items():
        check(not Path(name).is_absolute() and '..' not in Path(name).parts,
              'Invalid numerical bundle path')
        copy(source/name, dest/name, expected)
    node = dest/'node'
    binary = dest/'gpu'/physical['binary']
    copy(install/'node-v24.22.2-linux-x64'/'node', node, physical['node'], True)
    copy(install/'gpu'/physical['binary'], binary, physical['binary'], True)
    return {node, binary}


def start(cfg, root, chrome, bootstrap):
    # No shell, owner environment, SSH descriptors or root browser. A hosted
    # browser must support its normal sandbox. Missing support fails closed.
    binaries = stage_solver(cfg, root, bootstrap)
    user = worker_user()
    if user:
        # The SSH guard owns all code. Give the worker group read/traverse
        # access only, even when SSH or the parent directory imposed 0077.
        for path in (root, *root.rglob('*')):
            os.chown(path, -1, user['group'])
            path.chmod(0o750 if path.is_dir() or path in binaries else 0o640)
    home = root / 'home'
    home.mkdir(mode=0o700)
    if user:
        os.chown(home, user['user'], user['group'])
    env = dict(HOME=str(home), TMPDIR=str(home), XDG_RUNTIME_DIR=str(home),
               CHROME=chrome, OMP_NUM_THREADS='1',
               PATH=graphics.WORKER_PATH, LANG='C.UTF-8')
    if 'device' in cfg:
        # Bootstrap is a request. Bind trust to the independently observed
        # supervisor identity and deadline, never values selected in the page.
        env.update(ROOM_EXECUTION_LEASE=cfg['lease'], ROOM_EXECUTION_UUID=cfg['device']['uuid'],
                   ROOM_EXECUTION_DRIVER=cfg['device']['driver'],
                   ROOM_EXECUTION_DEADLINE=str(cfg['deadline']))
    # After setuid, /proc/self files can remain root-owned until exec.
    # Apply limits *after* the privilege drop and first exec, before any
    # staged code runs. The actual host inherits this same PID and stdin.
    launcher = """import os, sys
os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:int(sys.argv[1])])
with open('/proc/self/oom_score_adj', 'w') as out:
    out.write('1000')
os.execv(sys.executable, [sys.executable, '-B', '-s', 'execution_host.py', *sys.argv[2:]])
"""
    proc = subprocess.Popen([sys.executable, '-I', '-S', '-B', '-c', launcher,
                             str(max(1, math.floor(cfg['cpu']))), '--port', str(cfg['port']),
                             '--epoch', str(cfg['epoch'])], cwd=root, env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True, **user)
    try:
        with proc.stdin:
            proc.stdin.write(bootstrap)
    except BaseException:
        stop_tree(proc)
        raise
    return proc


def run(cfg):
    os.nice(19)
    os.umask(0o077)
    marker = fence.marker_path(cfg['lease'])
    cg = fence.cgroup_root(False)
    generation = fence.epoch(marker)
    chrome, device, free, usage = runtime()
    check(usage == 0, 'GPU currently busy with primary workload')
    check(free >= cfg['gpu_bytes'] + cfg['primary_reserve_gpu_bytes'], 'Insufficient spare GPU RAM')
    admit(cfg, marker, cg)
    if cfg['mode'] == 'probe':
        return dict(status='eligible', device=device)
    check(cfg['mode'] == 'launch' and device == cfg['device'], 'Runtime identity changed')
    check(0 < cfg['archive_size'] <= cfg['memory_bytes'], 'Invalid Room source size')
    check(ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0, 'Cannot supervise orphaned Room children')
    requested = False
    def retire(*_):
        nonlocal requested
        requested = True
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, retire)
    with tempfile.TemporaryDirectory(prefix='room-service-') as directory:
        root = Path(directory)
        unpack(sys.stdin.buffer.read(cfg['archive_size']), root, cfg)
        line = sys.stdin.buffer.readline(16385)
        check(line.endswith(b'\n') and len(line) <= 16384, 'Invalid bootstrap line')
        proc = None
        receipt = marker / ('room-tree-' + digest(cfg['operation'].encode()) + '.json')
        _, events = admit(cfg, marker, cg)
        pid = os.getpid()
        row = dict(pid=pid, start=fence.proc_state(pid)['start'], memory=cfg['memory_bytes'],
                   gpu=device['uuid'], kind='room-process-tree')
        with fence.lock(marker / 'admission.lock'):
            after, active, latest = fence.portable_sample(cg, marker)
            committed = sum(r['memory'] for _, r, _ in active)
            check(not pressure(events, latest) and after.limit - max(after.memory - after.aux_memory,
                  cfg['primary_reserve_bytes']) >= committed + cfg['memory_bytes'],
                  'Primary or another worker reserved the spare RAM')
            check(not requested and not receipt.exists() and generation == fence.epoch(marker)
                  and not (marker / 'preempt').exists() and time.time() < cfg['deadline']
                  and not any(r.get('gpu') == row['gpu'] for _, r, _ in active),
                  'Room placement fenced')
            tmp = receipt.with_suffix('.tmp')
            tmp.write_text(json.dumps(row))
            os.replace(tmp, receipt)
        try:
            reason = 'Room worker retired'
            # Upload and verification can outlive the idle window. Recheck
            # outside the admission lock so primary preemption never waits
            # on a driver query. No Room process is running yet.
            info, free, usage = gpu()
            check(all(device.get(k) == v for k, v in info.items()) and usage == 0 and
                  free >= cfg['gpu_bytes'] + cfg['primary_reserve_gpu_bytes'],
                  'Graphics allocation changed during staging')
            before, _, events = fence.portable_sample(cg, marker)
            check(not requested and generation == fence.epoch(marker)
                  and time.time() < cfg['deadline']
                  and not (marker / 'preempt').exists(), 'Retired before launch')
            proc = start(cfg, root, chrome, line)
            supervise(cfg, marker, cg, proc, generation, free, before, events, lambda: requested)
        except fence.Unavailable as exc:
            reason = str(exc)
        finally:
            if proc is not None:
                stop_tree(proc)
            # Primary preemption waits for this after the last child is gone.
            receipt.unlink(missing_ok=True)
    return dict(status='stopped', reason=reason, quiescent=True)


if __name__ == '__main__':
    try:
        print(json.dumps(run(json.loads(sys.stdin.buffer.readline()))), flush=True)
    except fence.Unavailable as exc:
        print(json.dumps(dict(status='stopped', reason=str(exc))), flush=True)
    except Exception as exc:
        print(json.dumps(dict(status='stopped', reason=type(exc).__name__)), flush=True)
