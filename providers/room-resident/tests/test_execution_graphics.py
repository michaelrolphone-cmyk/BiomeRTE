"""Worker-side admission checks. No SSH, model ports, GPU context or browser rendering."""
import http.client
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import execution_graphics as graphics
import execution_guard as guard
import execution_placement as placement
import rental_cpu_sandbox as fence


def report():
    return dict(uid=600, chrome='/usr/bin/chromium', browser='Chromium test', python='3.11',
                missing_graphics=[], missing_compute=[], missing_python=[], nvidia_icd=True,
                nvidia_smi='NVIDIA, 595, 7.5, 22528 MiB, 16750 MiB, 0 %')


class Inventory(unittest.TestCase):
    def test_distinguish_compute_libraries_from_graphics(self):
        row = dict(report(), missing_graphics=['libvulkan.so.1'], nvidia_icd=False, browser='')
        with patch.object(graphics, 'inventory', return_value=row), patch.object(guard, 'gpu') as gpu:
            with self.assertRaisesRegex(fence.Unavailable, 'Chromium.*libvulkan.*Vulkan ICD'):
                guard.runtime()
            gpu.assert_not_called()
        for fields in [dict(missing_python=['numpy']), dict(missing_compute=['libcuda.so.1']),
                       dict(nvidia_smi='')]:
            self.assertTrue(graphics.blockers(dict(report(), **fields)))

    def test_software_candidate_does_not_require_nvidia_render_device_or_claim_qualification(self):
        row = dict(report(), nvidia_icd=False, render_nodes={'renderD1':False},
                   user_namespace='ok', mesa_icd={'lvp.json':True}, sandbox_helpers={})
        self.assertTrue(graphics.blockers(row))
        self.assertEqual(graphics.software_blockers(row), [])
        proof = graphics.render_preflight(row)
        self.assertFalse(proof['software_mesa_cuda']['qualified'])
        self.assertIn('CPU Mesa', proof['software_mesa_cuda']['rendering'])
        row['user_namespace'] = 'unshare: Operation not permitted'
        self.assertTrue(any('sandbox' in e for e in graphics.software_blockers(row)))
        row['sandbox_helpers'] = {'chrome-sandbox':dict(root_owned=True,setuid=True,executable=True)}
        self.assertEqual(graphics.software_blockers(row), [])
        self.assertFalse(graphics.render_preflight(row)['software_mesa_cuda']['qualified'])
        row['missing_compute'] = ['libcuda.so.1']
        self.assertTrue(any('CUDA' in e for e in graphics.software_blockers(row)))

    def test_no_unassigned_groups_or_root(self):
        account = SimpleNamespace(pw_uid=1005, pw_gid=993, pw_name='biome-room')
        render = SimpleNamespace(gr_gid=812, gr_mem=['other'])
        with (patch.object(os, 'geteuid', return_value=0),
              patch.object(graphics.pwd, 'getpwnam', return_value=account),
              patch.object(graphics.grp, 'getgrnam', return_value=render)):
            self.assertEqual(graphics.worker_user(), dict(user=1005, group=993, extra_groups=[]))
            render.gr_mem.append('biome-room')
            self.assertEqual(graphics.worker_user()['extra_groups'], [812])
            account.pw_uid = 0
            with self.assertRaises(RuntimeError):
                graphics.worker_user()

    @unittest.skipUnless(sys.platform == 'linux', 'Linux rental')
    def test_exact_ssh_guard_and_unprivileged_preflight(self):
        source = shlex.split(placement._command())[-1]
        ns = dict(__name__='guard_test')
        with patch.dict(sys.modules):
            exec(source, ns)
            self.assertEqual(ns['graphics']._source, Path(graphics.__file__).read_text())
            # Verify remote injection without creating an auxiliary marker,
            # reserving a resource or sending the enrolled Room.
            result = ns['graphics'].inventory()
            self.assertGreater(result['uid'], 0)
            self.assertIn('missing_compute', result)
            self.assertIn('user_namespace', result)
            self.assertNotIn('HOME', json.dumps(result))

    def test_recheck_before_admission_and_on_launch(self):
        with (patch.object(os, 'nice'), patch.object(os, 'umask'),
              patch.object(fence, 'marker_path'), patch.object(fence, 'cgroup_root'),
              patch.object(fence, 'epoch'), patch.object(guard, 'admit') as admit,
              patch.object(guard, 'runtime', return_value=('/chrome', {}, 10**10, 97))):
            for mode in ('probe', 'launch'):
                with self.assertRaisesRegex(fence.Unavailable, 'busy'):
                    guard.run(dict(mode=mode, lease='test'))
            admit.assert_not_called()

    @unittest.skipUnless(sys.platform == 'linux' and hasattr(os, 'pidfd_open'), 'Linux rental')
    def test_worker_identity_and_renderer_flags_are_pinned(self):
        with (patch.object(graphics, 'inventory', return_value=report()),
              patch.object(guard, 'gpu', return_value=({'uuid':'dev'}, 123, 0))):
            chrome, device, free, busy = guard.runtime()
            self.assertEqual((chrome, free, busy), ('/usr/bin/chromium', 123, 0))
            self.assertEqual(device['worker'], 600)
            self.assertIn('--use-angle=vulkan', device['renderer_args'])
            self.assertIn('--disable-software-rasterizer', device['renderer_args'])
            self.assertFalse(any('sandbox' in flag for flag in device['renderer_args']))

    def test_reject_disabled_gpu_sandbox_or_reused_process(self):
        tree, device = {17: {'start':'123'}}, {'minor':'0'}
        with (patch.object(Path, 'read_bytes') as command,
              patch.object(guard, 'owns_fd', return_value=True) as owner,
              patch.object(fence, 'proc_state', return_value=tree[17]) as state):
            tag = b'chromium\0--type=gpu-process\0'
            for suffix in (b'--no-sandbox\0', b'--disable-gpu-sandbox=true\0'):
                command.return_value = tag + suffix
                self.assertIsNone(guard.graphics_pid(tree, device))
            owner.assert_not_called()
            command.return_value = tag
            self.assertEqual(guard.graphics_pid(tree, device), 17)
            owner.assert_called_once_with(17, {'/dev/nvidia0'})
            state.return_value = {'start':'124'}
            self.assertIsNone(guard.graphics_pid(tree, device))

    @unittest.skipUnless(sys.platform == 'linux' and
                         (placement.ROOT/'node_modules/.bin/esbuild').is_file(),
                         'Linux worker with the project page builder')
    def test_staged_service_runs_with_no_checkout_or_npm_on_worker(self):
        from benchmarks.execution_replay import stage
        from execution_director import Channel
        # Activate only the real service and its control channel. Rendering
        # is not requested until the separate enrolled /host/start call.
        with stage() as (source, files, sha), tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive, digest = placement._bundle(source, files)
            self.assertEqual(sha, digest)
            guard.unpack(archive, root, dict(memory_bytes=1<<30, archive_size=len(archive),
                         archive_sha256=guard.digest(archive), source_sha256=sha))
            self.assertTrue((root/'execution_cuda.py').is_file())
            self.assertTrue((root/'execution_graphics.py').is_file())
            self.assertFalse((root/'node_modules').exists())
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            cfg = dict(cpu=1, port=port, epoch=9, device=dict(uuid='test', driver='1'),
                       lease='test', deadline=time.time()+30)
            config = dict(host_id='test', key='a'*32, mode='remote', source=sha)
            proc = guard.start(cfg, root, '/usr/bin/chromium', json.dumps(config).encode()+b'\n')
            try:
                end = time.monotonic()+10
                while not guard.listening(proc.pid, port):
                    self.assertIsNone(proc.poll(), 'Staged service exited before binding')
                    self.assertLess(time.monotonic(), end, 'No private control listener')
                    time.sleep(.05)
                channel = Channel('http://127.0.0.1:%d'%port, config, 9, None)
                hello = channel.call('challenge')
                channel.call('renew', dict(duration=15, nonce=hello['nonce']))
                self.assertEqual(channel.call('status')['host_id'], 'test')
                for path, name in [('/', 'host_bundle.html'), ('/view', 'web/host_view.html')]:
                    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
                    try:
                        conn.request('GET', path)
                        response = conn.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.read(), (root/name).read_bytes())
                    finally:
                        conn.close()
                channel.call('stop', {})
                self.assertEqual(proc.wait(timeout=4), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def test_diagnostics_skip_a_retiring_lease(self):
        with (patch('rental_cpu.inventory', return_value=[object()]),
              patch('vast_compute.Settings'), patch('vast_compute.run_ssh') as ssh,
              patch.object(placement, '_eligible', return_value=False)):
            self.assertEqual(graphics.inspect_existing(Path('.')), [])
            ssh.assert_not_called()


if __name__ == '__main__':
    unittest.main()
