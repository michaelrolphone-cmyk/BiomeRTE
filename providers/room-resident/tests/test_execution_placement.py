"""No rentals. Simulate hardware counters, exercise real Linux child custody."""
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

import execution_guard as guard
import execution_placement as placement
import rental_cpu as rental
import rental_cpu_sandbox as fence
import vast_compute as vast

DEVICE = dict(name='NVIDIA Example 1', uuid='GPU-test', driver='1.2', minor='0',
              browser='Example', python='3.12')
DEMAND = dict(memory_bytes=512 * 1024**2, cpu=2, primary_reserve_gpu_bytes=200, gpu_bytes=100, pids=128)


class Placement(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = vast.Settings(self.root)
        self.settings.update(credit=3)
        lease = vast.Lease(self.settings, self.root / 'run')
        lease.path.mkdir(exist_ok=True, parents=True)
        row = dict(id=2, label='primary', state='active', deadline=time.time()+600, controllerPid=os.getpid())
        lease.write(row)
        host = rental.Host(lease.receipt, row, dict(id=2, label='primary', actual_status='running',
                                                   ssh_host='invalid.example', ssh_port=22))
        self.host = placement.Candidate(host, DEVICE, DEMAND)
        self.control = placement.Trial('a'*64, 'b'*64, 'local', 10, 1, 20, 40, 100, 60, 0, 1000, True,
                                       'local', {})
        self.remote = replace(self.control, host_key=self.host.key, wall_s=5, migration_ms=300,
                              renderer='ANGLE (NVIDIA, NVIDIA Example 1, OpenGL)',
                              telemetry=dict(device=DEVICE, gpu_process_pid=91, source_sha256='a'*64))

    def test_require_delivery_and_real_graphics_not_raw_fps(self):
        def choice(trial, horizon=60):
            return placement.choose(self.control, [(self.host, trial)], horizon_s=horizon)

        self.assertIs(choice(self.remote), self.host)
        self.assertIsNone(choice(self.remote, .3))
        for key, value in [
            ('physical_exact', False), ('wall_s', float('nan')), ('wall_s', 10), ('input_ms', 101),
            ('primary_p95_ms', 1001), ('sensory_ms', 61), ('migration_ms', 31000), ('distinct_frames', 2),
            ('host_key', 'other'), ('accepted_sim_s', 0), ('workload_sha256', 'd'*64),
            ('source_sha256', 'd'*64), ('renderer', 'ANGLE (NVIDIA Example 1, SwiftShader)'),
            ('renderer', 'ANGLE (Other GPU, OpenGL)'), ('telemetry', {}),
            ('telemetry', dict(self.remote.telemetry, gpu_process_pid=None)),
            ('telemetry', dict(self.remote.telemetry, device=dict(DEVICE, driver='different'))),
        ]:
            with self.subTest(key=key, value=value):
                self.assertIsNone(choice(replace(self.remote, **{key:value})))
        self.host.host.row['deadline'] = time.time() + 1
        self.assertIsNone(choice(self.remote))

    def test_probe_shared_floor_sleep_and_no_provider_mutations(self):
        result = json.dumps(dict(status='eligible', device=DEVICE)).encode()
        with (patch.object(vast.Client, 'instances', return_value=[self.host.host.instance]) as listing,
              patch.object(vast.Lease, 'create', side_effect=AssertionError('no rental')),
              patch.object(vast, 'run_ssh', return_value=result) as ssh):
            self.assertEqual(placement.available(self.settings, **DEMAND), [self.host])
            listing.assert_called_once_with(fresh=False)
            self.settings.update(credit=1)
            self.assertFalse(placement.available(self.settings, **DEMAND))
            self.settings.update(credit=3)
            (self.host.host.receipt.parent / 'compute-control.json').write_text(
                json.dumps(dict(instanceId=2, desired='stopped')))
            self.assertFalse(placement.available(self.settings, **DEMAND))
            ssh.assert_called_once()

    def test_manifest_integrity_and_drift(self):
        entry = self.root / 'execution_host.py'
        entry.write_bytes(b'# example')
        raw, digest = placement._bundle(self.root, [entry.name])
        cfg = dict(archive_size=len(raw), archive_sha256=guard.digest(raw),
                   source_sha256=digest, memory_bytes=10000)
        stage = self.root / 'stage'
        guard.unpack(raw, stage, cfg)
        self.assertEqual((stage / entry.name).read_bytes(), entry.read_bytes())
        with self.assertRaises(fence.Unavailable):
            guard.unpack(raw[:-1], self.root / 'bad', cfg)
        (self.root / 'link.py').symlink_to(entry)
        for bad in ['link.py', '../outside', str(entry), '.secret.py', 'execution_host.py']:
            with self.assertRaises(ValueError):
                placement._bundle(self.root, [entry.name, bad])
        entry.write_bytes(b'# changed')
        with self.assertRaisesRegex(RuntimeError, 'no longer matches'):
            with placement.launch(self.settings, self.host, source=self.root, files=[entry.name],
                                  expected_sha256=digest, port=9099, epoch=1,
                                  stdin=json.dumps(dict(host_id=self.host.key)).encode()):
                self.fail('drifted runtime launched')

    def test_stale_guard_never_certifies_quiescence_or_signals_reused_pid(self):
        row = dict(pid=os.getpid(), start='stale', memory=1, kind='room-process-tree')
        path = self.root / 'room-tree-invalid.json'
        path.write_text(json.dumps(row))
        with self.assertRaisesRegex(fence.Unavailable, 'descendant teardown'):
            list(fence.portable_receipts(self.root))
        if hasattr(os, 'pidfd_open'):
            with patch.object(signal, 'pidfd_send_signal') as send:
                self.assertFalse(fence.kill_receipt(path, row))
                send.assert_not_called()
        self.assertTrue(path.exists())


# Hold a socket and an independent child session, just like a browser with
# descendants. The fixture never touches a system service or a rental.
HOST = """
import argparse, json, os, socket, subprocess, sys, time
from pathlib import Path
home = Path(os.environ['HOME'])
assert home == Path(os.environ['XDG_RUNTIME_DIR'])
assert home.stat().st_mode & 0o777 == 0o700
assert os.geteuid() != 0
assert int(Path('/proc/self/oom_score_adj').read_text()) == 1000
assert len(os.sched_getaffinity(0)) <= 2
assert Path('web/nested/data.json').read_bytes() == b'{}'
assert 'OWNER_TOKEN' not in os.environ
(home/'probe').write_text('writable')
args=argparse.ArgumentParser()
args.add_argument('--port',type=int)
args.add_argument('--epoch',type=int)
a=args.parse_args()
bootstrap=json.loads(sys.stdin.readline())
assert a.epoch==91 and bootstrap['key']=='test'
child = subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'],start_new_session=True)
with socket.socket() as s:
    s.bind(('127.0.0.1',a.port))
    s.listen()
    c,_=s.accept()
    c.send(str(child.pid).encode())
    c.close()
    time.sleep(30)
"""

# The guard and test use a private marker directory. Driver and cgroup
# observations are fixtures. SSH is a pipe, with real subprocesses throughout.
SUPERVISOR = """
import execution_guard as g, os,sys,json,time
from pathlib import Path
os.umask(0o077)
os.environ['OWNER_TOKEN'] = 'private'
g.fence.marker_path=lambda lease:Path(sys.argv[1])
g.fence.cgroup_root=lambda *args:Path(sys.argv[1])
g.fence.cpu_capacity=lambda root:8
def sample(cg,marker):
    return g.fence.Sample(0,0,time.monotonic(),0,0,4*1024**3),list(g.fence.portable_receipts(marker)),{}
g.fence.portable_sample=sample
device=json.loads(sys.argv[2])
g.gpu=lambda:({k:v for k,v in device.items() if k not in ('browser','python')},1000,0)
g.runtime=lambda:('/usr/bin/chromium',device,1000,0)
print(json.dumps(g.run(json.loads(sys.stdin.buffer.readline()))), flush=True)
"""


@unittest.skipUnless(sys.platform == 'linux' and hasattr(os, 'pidfd_open'), 'Linux pidfds')
class Supervision(unittest.TestCase):
    def start(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'execution_host.py').write_text(HOST)
        (root / 'web/nested').mkdir(parents=True)
        (root / 'web/nested/data.json').write_bytes(b'{}')
        raw, sha = placement._bundle(root, ['execution_host.py','web/nested/data.json'])
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        cfg = dict(mode='launch', lease='isolated', operation='test', deadline=time.time()+20,
                   primary_reserve_bytes=0, device=DEVICE, epoch=91, port=port, archive_size=len(raw),
                   archive_sha256=hashlib.sha256(raw).hexdigest(), source_sha256=sha, **DEMAND)
        proc = subprocess.Popen([sys.executable,'-B','-u','-c',SUPERVISOR,str(root),json.dumps(DEVICE)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd=placement.ROOT)
        self.addCleanup(proc.__exit__, None, None, None)
        self.addCleanup(proc.terminate)
        proc.stdin.write(json.dumps(cfg).encode()+b'\n'+raw+b'{"key":"test"}\n')
        proc.stdin.flush()
        self.assertTrue(select.select([proc.stdout], [], [], 8)[0])
        msg = proc.stdout.readline()
        if not msg:
            self.fail(proc.stderr.read().decode())
        row = json.loads(msg)
        self.assertEqual(row['status'], 'ready')
        self.assertIsNone(row['gpu_process_pid'])
        self.assertEqual(row['source_sha256'], sha)
        with socket.create_connection(('127.0.0.1', port), timeout=2) as s:
            pid = int(s.recv(100))
        self.assertIsNotNone(fence.proc_state(pid))
        return proc, root, pid

    def test_staged_permissions_when_ssh_runs_as_root(self):
        # Exercise the exact group permission path even in unprivileged CI.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'web').mkdir(mode=0o700)
            script = root / 'web' / 'page.js'
            script.write_text('test')
            script.chmod(0o600)
            user = dict(user=65534, group=65534, extra_groups=[])
            with (patch.object(guard,'worker_user',return_value=user), patch.object(os,'chown') as chown,
                  patch.object(subprocess, 'Popen') as launch):
                guard.start(dict(cpu=2,port=9441,epoch=4),root,'/usr/bin/chromium',b'{}')
                self.assertEqual(launch.call_args.kwargs['user'], 65534)
                self.assertEqual(launch.call_args.kwargs['extra_groups'], [])
                chown.assert_any_call(script,-1,65534)
                chown.assert_any_call(root / 'home',65534,65534)
            self.assertEqual(root.stat().st_mode & 0o777,0o750)
            self.assertEqual((root / 'web').stat().st_mode & 0o777,0o750)
            self.assertEqual(script.stat().st_mode & 0o777,0o640)
            self.assertEqual((root / 'home').stat().st_mode & 0o777,0o700)

    def test_descriptor_permission_probe_is_exact(self):
        # Simulate a root supervisor lacking ptrace capability. The helper
        # is a real child, reading the test owner's descriptors at its UID.
        if os.geteuid() == 0:
            self.skipTest('Unprivileged descriptor check')
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            s.listen()
            user=dict(user=os.geteuid(), group=os.getegid())
            with (patch.object(Path, 'iterdir', side_effect=PermissionError),
                  patch.object(guard, 'worker_user', return_value=user)):
                self.assertTrue(guard.listening(os.getpid(),s.getsockname()[1]))
                self.assertFalse(guard.owns_fd(os.getpid(),{'socket:[0]'}))

    def test_primary_preempts_separate_child_session_before_quiescent(self):
        proc, root, pid = self.start()
        with patch.object(fence, 'marker_path', return_value=root), patch.object(fence, 'cgroup_root', return_value=root):
            result = fence.control({'mode':'preempt','lease':'isolated'})
        self.assertTrue(result['quiescent'])
        self.assertEqual(result['terminated'], 1)
        self.assertIsNone(fence.proc_state(pid))
        proc.wait(timeout=3)
        self.assertTrue(json.loads(proc.stdout.readlines()[-1])['quiescent'])
        self.assertFalse(list(root.glob('room-tree-*.json')))

    def test_control_disconnect_reaps_all_children(self):
        proc, root, pid = self.start()
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=5), 0)
        self.assertIsNone(fence.proc_state(pid))
        self.assertFalse(list(root.glob('room-tree-*.json')))
        self.assertTrue(json.loads(proc.stdout.readlines()[-1])['quiescent'])


if __name__ == '__main__':
    unittest.main()
