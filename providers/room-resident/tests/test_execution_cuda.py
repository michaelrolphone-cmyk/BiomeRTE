"""Linux and CPU checks of the trusted host integration, never CUDA timings."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import execution_cuda as adapter
import execution_guard as outer
from execution_host import Room
from execution_director import Director
from textile_local_service import LocalPhysicalSessions


def sha(data):
    return hashlib.sha256(data).hexdigest()


class CUDAIntegration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.room = self.root/'room'
        self.room.mkdir()
        self.install = self.root/'installed'
        self.spec = dict(protocol='variational-v2', kernel='a'*64, sha256=sha(b'helper'),
                         gpu_uuid='GPU-example', driver_version='42.0', reserve_bytes=1<<30,
                         vram_bytes=512<<20, address_limit_bytes=8<<30, buffer_bytes=32<<20)
        self.cfg = dict(lease='existing', deadline=time.time()+30, pids=1024, memory_bytes=8<<30,
                        gpu_bytes=2<<30, primary_reserve_gpu_bytes=1<<30,
                        device=dict(uuid='GPU-example', driver='42.0'))
        self.candidate = SimpleNamespace(device=self.cfg['device'], demand=self.cfg,
            host=SimpleNamespace(key=self.cfg['lease'], row=dict(deadline=self.cfg['deadline'])))
        self.files = ['textile_session_worker.mjs', 'textile_gpu.mjs', 'textile_session_guard.py',
                      'rental_cpu_sandbox.py', 'web/textile_physics.js']
        self.manifest = dict(files={name: adapter.guard.sha(adapter.ROOT/name) for name in self.files},
                             kernel='a'*64, node_sha256=sha(b'node'), cuda=self.spec)
        raw = json.dumps(self.manifest).encode()
        self.catalog = self.install/'textile'/sha(raw)
        self.catalog.mkdir(parents=True)
        (self.catalog/'manifest.json').write_bytes(raw)
        for name in self.files:
            path = self.catalog/name
            path.parent.mkdir(exist_ok=True)
            shutil.copyfile(adapter.ROOT/name, path)
        release = dict(bundle=sha(raw), kernel='a'*64, memory_bytes=4<<30, pids=512, checkpoint_frames=1)
        (self.catalog/'release.json').write_text(json.dumps(release))
        self.node = self.install/'node-v24.22.2-linux-x64'/'node'
        self.node.parent.mkdir()
        self.node.write_bytes(b'node')
        self.helper = self.install/'gpu'/self.spec['sha256']
        self.helper.parent.mkdir()
        self.helper.write_bytes(b'helper')
        self.helper.chmod(0o500)
        for op in (patch.object(outer, 'SOLVER_INSTALLATION', self.install),
                   patch.object(adapter, 'NODE_BINARY', sha(b'node'))):
            op.start()
            self.addCleanup(op.stop)
        self.config = adapter.configuration(self.room, self.catalog, self.candidate)
        self.line = json.dumps(dict(colocated_physical=self.config)).encode()

    def test_prestage_only_verified_winner_reuses_existing_pinned_installer(self):
        # Run the real release stage and remote probe in isolated processes,
        # substituting the temporary installation root and hardware evidence.
        import execution_placement as placement
        import textile_session_placement as sessions
        self.candidate.host.instance = {}
        self.candidate.key = 'measured-device'
        self.candidate.host.key = 'winning-lease'
        self.spec['qualification'] = {k:self.spec[k] for k in ('sha256','kernel','protocol')}
        raw = json.dumps(self.manifest).encode()
        target = self.catalog.with_name(sha(raw))
        self.catalog.rename(target)
        (target/'manifest.json').write_bytes(raw)
        pins = {'installer_sha256':'textile_session_install.py',
                'cuda_installer_sha256':'textile_device_install.py'}
        release = json.loads((target/'release.json').read_bytes())
        release.update(bundle=sha(raw), **{key:sha((adapter.ROOT/path).read_bytes())
                                         for key,path in pins.items()})
        (target/'release.json').write_text(json.dumps(release))
        (target/'gpu').mkdir()
        shutil.move(self.helper, target/'gpu'/self.helper.name)
        uploads=[]
        def ssh(argv, command, *, data, timeout):
            args = shlex.split(command)
            source = args.index('-c')+1
            args[source] = args[source].replace('/workspace/biome-rental-cpu-runtime', str(self.install))
            if 'def _stage_ready' in args[source]:
                self.assertNotIn('winning-lease', command)
                args[source] = args[source].replace('def _stage_ready',
                    'guard.cuda_release=lambda m,*a:m["cuda"]\nguard.gpu_idle=lambda s:True\ndef _stage_ready')
            elif data:
                uploads.append(data)
            return subprocess.check_output(args, input=data, timeout=timeout)
        with patch.object(placement,'_eligible',return_value=True), \
             patch.object(placement,'available',return_value=[self.candidate]) as measured, \
             patch.object(sessions.cpu,'current',return_value=True), \
             patch.object(sessions.cpu,'measure',return_value=dict(pressure=False,cpu=2,memory=8<<30)), \
             patch.object(sessions.vast,'ssh_args',return_value=[]), \
             patch.object(sessions.vast,'run_ssh',side_effect=ssh):
            for _ in range(2):
                self.assertIs(adapter.prepare({}, self.room, target, self.candidate, margin=1),
                              self.candidate)
            self.assertEqual(self.helper.read_bytes(), b'helper')
            self.assertEqual(uploads, [b'helper'])
            measured.assert_called_once()
            self.helper.unlink()
            (target/'gpu'/self.helper.name).unlink()
            # CPU staging still succeeds on absence of the optional GPU. The
            # whole host must stay local, with no drain signalled to its caller.
            with self.assertRaisesRegex(ValueError, 'installation did not complete'):
                adapter.prepare({}, self.room, target, self.candidate, margin=1)

    def test_prestage_expired_or_sleeping_lease_does_not_contact_target(self):
        with patch.object(adapter, '_installed') as probe, \
             patch('execution_placement._eligible',return_value=False):
            for margin in [1, 90]:
                with self.assertRaisesRegex(ValueError, 'no longer available'):
                    adapter.prepare({}, self.room, self.catalog, self.candidate, margin=margin)
            probe.assert_not_called()

    def test_prestage_rejects_changed_artifact_or_busy_primary(self):
        raw = (self.catalog/'manifest.json').read_bytes()
        with patch.object(adapter.guard,'ROOT',self.install), \
             patch.object(adapter.guard,'NODE',self.node), \
             patch.object(adapter.guard,'cuda_release',return_value=self.spec), \
             patch.object(adapter.guard,'gpu_idle',return_value=False) as idle:
            with self.assertRaisesRegex(RuntimeError,'No idle'):
                adapter._stage_ready(self.config,raw)
            idle.return_value=True
            self.node.write_bytes(b'wrong')
            with self.assertRaisesRegex(RuntimeError,'installation differs'):
                adapter._stage_ready(self.config,raw)

    def test_one_private_tree_no_permission_changes_in_installation(self):
        binaries = outer.stage_solver(self.cfg, self.room, self.line)
        folder = self.room/'solver'
        self.assertEqual(binaries, {folder/'node', folder/'gpu'/self.helper.name})
        self.assertEqual(self.helper.stat().st_mode & 0o777, 0o500)
        self.assertFalse((folder/'release.json').exists())
        self.assertEqual((folder/'manifest.json').read_bytes(), (self.catalog/'manifest.json').read_bytes())
        self.assertTrue(all(path.stat().st_mode & 0o100 for path in binaries))
        self.assertFalse((folder/'textile_session_guard.py').stat().st_mode & 0o111)
        self.assertEqual(outer.stage_solver(self.cfg, self.room, b'{}'), set())

    def test_source_drift_and_insufficient_aggregate_reservation(self):
        for key, value in [('memory_bytes', 4<<30), ('pids', 512),
                           ('gpu_bytes', 512<<20), ('primary_reserve_gpu_bytes', 1)]:
            with self.subTest(key=key), patch.dict(self.cfg, {key:value}), self.assertRaises(ValueError):
                adapter.configuration(self.room, self.catalog, self.candidate)
        (self.room/'rental_cpu_sandbox.py').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'Staged solver'):
            adapter.configuration(self.room, self.catalog, self.candidate)

    def test_unverified_node_and_lease_drift_prevent_launch(self):
        with self.assertRaises(outer.fence.Unavailable):
            outer.stage_solver(dict(self.cfg, lease='different'), self.room, self.line)
        self.node.write_bytes(b'not pinned')
        with self.assertRaisesRegex(outer.fence.Unavailable, 'digest'):
            outer.stage_solver(self.cfg, self.room, self.line)

    def test_missing_certificate_or_changed_environment_rejects_cuda(self):
        outer.stage_solver(self.cfg, self.room, self.line)
        env = dict(ROOM_EXECUTION_LEASE='existing', ROOM_EXECUTION_UUID='GPU-example',
                   ROOM_EXECUTION_DRIVER='42.0', ROOM_EXECUTION_DEADLINE=str(self.cfg['deadline']))
        with patch.object(adapter, 'ROOT', self.room), patch.dict(os.environ, env):
            with self.assertRaisesRegex(ValueError, 'qualified CUDA'):
                adapter.admitted(self.config)
            with patch.object(adapter.guard, 'cuda_release', return_value=self.spec):
                self.assertIs(adapter.admitted(self.config), self.spec)
                for key in env:
                    with self.subTest(key=key), patch.dict(os.environ, {key:'0'}), self.assertRaises(ValueError):
                        adapter.admitted(self.config)

    @unittest.skipUnless(sys.platform == 'linux' and shutil.which('node') and shutil.which('cat'),
                         'Linux child process test')
    def test_real_inherited_pipes_use_restricted_node_without_nested_admission(self):
        # Echo bytes through a real helper process. This tests descriptor
        # ownership and preemption only, without a physical candidate.
        script = '''
import {readSync,writeSync} from "node:fs";
const b=Buffer.alloc(3);
writeSync(+process.env.TEXTILE_GPU_WRITE_FD,Buffer.from('xyz'));
readSync(+process.env.TEXTILE_GPU_READ_FD,b,0,b.length);
console.log(JSON.stringify({protocol:process.env.TEXTILE_GPU_PROTOCOL,
   child:process.permission.has('child'),received:b.toString(),
   physical:process.env.TEXTILE_PHYSICAL_LOCAL,asset:process.env.TEXTILE_GPU_ASSET}));
'''
        folder = self.root/'solver'
        (folder/'gpu').mkdir(parents=True)
        (folder/'textile_session_worker.mjs').write_text(script)
        (folder/'node').symlink_to(shutil.which('node'))
        binary = Path(shutil.which('cat')).read_bytes()
        executable = folder/'gpu'/sha(binary)
        executable.write_bytes(binary)
        executable.chmod(0o500)
        spec = dict(self.spec, sha256=sha(binary))
        code = '''
import json,sys
from pathlib import Path
import execution_cuda as adapter
adapter.ROOT = Path(sys.argv[1])
adapter.admitted = lambda config: json.loads(sys.argv[2])
adapter.guard.gpu_idle = lambda *args: True
adapter.run(json.loads(sys.argv[3]))
'''
        reply = subprocess.check_output([sys.executable, '-B', '-c', code, str(self.root), json.dumps(spec),
            json.dumps(dict(self.config, asset_sha256='f'*64))], timeout=10, cwd=adapter.ROOT)
        self.assertEqual(json.loads(reply), dict(protocol='variational-v2', child=False,
                                                 received='xyz', physical='1', asset='f'*64))

    def test_local_portable_catalog_and_explicit_metal_are_distinct(self):
        root=self.root
        (root/'textile_session_worker.mjs').write_text("fixture")
        configured=SimpleNamespace(data=root)
        d=Director(None,'source',root=root,settings=configured)
        portable=SimpleNamespace(open_asset=lambda a,b:None,memory=123)
        with patch('execution_director.sys.platform','darwin'), \
             patch('textile_cpu_local.configured',return_value=True), \
             patch('textile_cpu_local.PortableCatalog',return_value=portable) as open_cpu, \
             patch('textile_local_service.metal_opener') as open_metal:
            self.assertEqual(d.local_physics(self.catalog),(portable.open_asset,'portable',123))
            open_cpu.assert_called_once_with(root,root/'textile-native-cpu-runtime')
            with self.assertRaisesRegex(ValueError,'primary-work'):d.local_physics(self.catalog,device='metal')
            idle=lambda:True
            self.assertEqual(d.local_physics(self.catalog,device='metal',gpu_idle=idle)[1],'metal')
            open_metal.assert_called_once_with(root,self.catalog,idle)
            open_cpu.side_effect=RuntimeError("source drift")
            self.assertEqual(d.local_physics(self.catalog),(None,'portable',None))
            with self.assertRaisesRegex(RuntimeError,'source drift'):
                d.local_physics(self.catalog,device='portable')

    def test_only_finished_endpoints_count_and_cold_cpu_stays_complete(self):
        r = Room(self.room, dict(host_id='mac', key='x'*40), 1)
        self.addCleanup(r.close)
        self.assertIsNone(r.local_physical)
        self.assertEqual(r.status()['solver']['mode'], 'cpu')
        r.world = SimpleNamespace(lock=threading.RLock(), db=SimpleNamespace(close=lambda:None))
        r.current = dict(roomRevision=1, physicalEpoch=2, actionId='move')
        r.busy = True
        r.deadline = time.monotonic()+20
        proof = dict(device='cuda', scope='worker-provisional-candidate', deviceIntervals=2,
                     fallbacks=0, faults=0)
        def open_asset(asset, frame):
            return SimpleNamespace(body_frame=frame, channel=None, close=lambda:None,
                propose_local=lambda item:dict(receipt=dict(seq=1, acceptedSeconds=.01, localNumerical=proof),
                                              checkpoint={}),
                finish_local=lambda **k:dict(seq=1, accepted=k['accept'], numerical=proof))
        r.bind_physical(open_asset,'cuda',memory_bytes=4<<30)
        start = dict(kind='local-physical-propose', owner=r.current, session='a', previousBodyFrame='pose',
                     asset=dict(localPhysical=True), input={})
        end = dict(kind='local-physical-finish', owner=r.current, session='a', seq=1,
                   stateHash='state', inputHash='input', accept=False)
        r.numerical(start, 10)
        self.assertEqual(r.solver['deviceIntervals'], 0)
        r.numerical(end, 5)
        self.assertEqual(r.solver['declined'], 1)
        r.numerical(start, 10)
        r.numerical(dict(end, accept=True), 5)
        self.assertEqual(r.solver['accepted'], 1)
        self.assertEqual(r.solver['deviceIntervals'], 2)
        self.assertEqual(r.solver['requestBytes'], 30)
        r.busy = False
        self.assertEqual(r.numerical(start, 10)['mode'], 'superseded')
        self.assertEqual(r.solver['cpuFallbacks'], 0)
        self.assertEqual(r.solver['accepted'], 1)


if __name__ == '__main__':
    unittest.main()
