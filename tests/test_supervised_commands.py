import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from biomerte import command_runner as runner
from biomerte import supervised_commands as supervised
from biomerte.worker import Worker
from biomerte.store import digest, encode, Fault


class Remote:
    site, realm, node = 'site', 'site', 'provider'
    def __init__(self):
        self.results = {}
        self.lose_ack = False
        self.heartbeats = 0
    def call(self, name, args, rid=None):
        if name == 'provider.claim':
            return dict(state='claimed', output_schema={'ok': {'type':'bool','required':True}})
        if name == 'cap.command.state':
            return {'state': 'claimed', 'kill_requested': False}
        if name == 'provider.custody':
            self.heartbeats += 1
            return {}
        if name == 'cap.heartbeat':
            self.heartbeats += 1
            return {}
        if name == 'provider.result':
            result = dict(id=args['operation'], provider=self.node, generation=args['generation'],
                          state=args['state'], result=args['result'])
            self.results[args['operation']] = result
            if self.lose_ack:
                self.lose_ack = False
                raise IOError('lost acknowledgement after durable acceptance')
            return result
        if name == 'cap.status':
            return self.results.get(args['operation'], {})
        return {}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
    def wait(self, directory):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            result = runner.inspect(directory)
            if result['state'] not in ('starting', 'launching', 'running'):
                return result
            time.sleep(.03)
        self.fail('runner did not complete')
    def argv(self, delay=.1):
        marker = os.path.join(self.root, 'effects')
        script = ("import json,time; "
                  "open(%r,'a').write('once\\n'); time.sleep(%r); print(json.dumps({'ok':True}))") % (marker, delay)
        return [sys.executable, '-S', '-c', script]
    def test_duplicate_ensure_executes_once(self):
        argv, request = self.argv(), {'operation': 'one', 'inputs': {}}
        for _ in range(5):
            runner.ensure(self.root, 'one', 'sig', argv, request)
        directory = runner.location(self.root, 'one')
        self.assertEqual(self.wait(directory)['state'], 'finished')
        self.assertEqual(self.text(os.path.join(self.root, 'effects')), 'once\n')
        with self.assertRaises(ValueError):
            runner.ensure(self.root, 'one', 'different', argv, request)

    def test_output_delivery_keeps_original_runner_identity_across_upgrade_and_rollback(self):
        argv = self.argv()
        for operation, first_uses_supervisor in [('old', False), ('new', True)]:
            plain = {'operation': operation, 'inputs': {}}
            retained = dict(plain, deliver_retained_output=True)
            first, resumed = (retained, plain) if first_uses_supervisor else (plain, retained)
            runner.ensure(self.root, operation, 'sig', argv, first)
            runner.ensure(self.root, operation, 'sig', argv, resumed)
            directory = runner.location(self.root, operation)
            self.assertEqual(self.wait(directory)['state'], 'finished')
            self.assertEqual(runner.read(os.path.join(directory, 'request.json'))['request'], plain)
            self.assertEqual(runner.read(os.path.join(directory, 'input.json')), first)
        self.assertEqual(self.text(os.path.join(self.root, 'effects')), 'once\nonce\n')
    def test_runner_survives_requesting_process_death(self):
        argv = self.argv(.4)
        script = ("from biomerte.command_runner import ensure; import os; "
                  "ensure(%r,'survive','sig',%r,{'operation':'survive'}); os._exit(0)") % (self.root, argv)
        subprocess.check_call([sys.executable, '-S', '-c', script])
        directory = runner.location(self.root, 'survive')
        self.assertEqual(self.wait(directory)['returncode'], 0)
        self.assertEqual(self.text(os.path.join(self.root, 'effects')), 'once\n')
    def test_dead_custodian_never_replays_launch(self):
        directory = runner.location(self.root, 'dead')
        os.makedirs(directory)
        runner.save(os.path.join(directory, 'state.json'), {'state': 'running', 'adapter_pid': 123})
        status = runner.ensure(self.root, 'dead', 'sig', self.argv(), {'operation': 'dead'})
        self.assertEqual(status['state'], 'interrupted')
        self.assertFalse(status['replay_allowed'])
        self.assertFalse(os.path.exists(os.path.join(self.root, 'effects')))
    def text(self, path):
        with open(path) as source:
            return source.read()
    def test_worker_process_death_reattaches_without_replay(self):
        script = ("import sys; from tests.test_supervised_commands import RunnerTests,Remote; "
                  "t=RunnerTests(); t.root=%r; "
                  "w,o=t.worker(Remote()); "
                  "o['argv']=t.argv(1.2); w.offers=[o]; w.perform(t.action())") % self.root
        process = subprocess.Popen([sys.executable, '-S', '-c', script])
        deadline = time.monotonic() + 10
        while not os.path.exists(os.path.join(self.root, 'effects')):
            if process.poll() is not None or time.monotonic() > deadline:
                self.fail('worker failed before adapter launch')
            time.sleep(.02)
        process.kill()
        process.wait()
        remote = Remote()
        worker, _ = self.worker(remote)
        try:
            worker.perform(supervised.pending(worker)[0])
            self.assertEqual(self.text(os.path.join(self.root, 'effects')), 'once\n')
            self.assertEqual(supervised.pending(worker), [])
        finally:
            worker.db.close()
    def test_admission_waits_for_pending_custody(self):
        remote = Remote()
        worker, offer = self.worker(remote)
        action = self.action()
        signature = digest([action[k] for k in ('contract','inputs','resource','generation','lease')])
        worker.db.execute('INSERT INTO supervised_pending VALUES(?,?,?,?,?)',
                          ('command',signature,encode(action),encode(offer),encode({})))
        remote.call = lambda name,args=None,rid=None: {'fences':[dict(id='new',guard='slot',resource='terminal')],
                                                      'actions':[]} if name=='provider.poll' else {}
        class Pool:
            failures, running = {}, {}
            def dispatch(self, actions, fences=()):
                self.actions, self.fences = actions, fences
                return 0
        pool = Pool()
        try:
            worker.once(pool)
            self.assertEqual(pool.fences, [])
            self.assertEqual(pool.actions[0]['id'], 'command')
        finally:
            worker.db.close()
    def test_launch_failure_is_known_not_executed(self):
        runner.ensure(self.root,'missing','sig',['/no/such/executable'],{})
        status = self.wait(runner.location(self.root,'missing'))
        self.assertEqual(status['state'], 'not_started')

    def test_runner_exit_before_adapter_start_settles_claim_without_replay(self):
        remote = Remote()
        worker, offer = self.worker(remote)
        self.addCleanup(worker.db.close)
        action = self.action()
        directory = runner.location(os.path.join(self.root, 'command-runners'), action['id'])
        start = subprocess.Popen

        def early_exit(_argv, **kwargs):
            return start([sys.executable, '-S', '-c', 'raise SystemExit(9)'], **kwargs)

        # Stop the test quickly if the old code keeps reporting 'starting'.
        read_observation = runner.inspect
        observations = []

        def inspect(path):
            value = read_observation(path)
            observations.append(value['state'])
            if len(observations) > 15:
                self.fail('exited runner never settled')
            return value

        with mock.patch.object(runner.subprocess, 'Popen', side_effect=early_exit) as launch, \
                mock.patch.object(runner, 'inspect', side_effect=inspect):
            worker.perform(action)
            request = dict(operation=action['id'], inputs={}, progress_path=os.path.join(directory, 'progress.json'))
            signature = digest([action[k] for k in ('contract', 'inputs', 'resource', 'generation', 'lease')])
            reopened = runner.ensure(os.path.dirname(directory), action['id'], signature, offer['argv'], request)
            self.assertEqual(reopened['state'], 'not_started')
            launch.assert_called_once()
        result = remote.results[action['id']]
        self.assertEqual(result['state'], 'failed')
        self.assertEqual(result['result']['evidence'], {'executed': False, 'quiescent': True})
        self.assertEqual(supervised.pending(worker), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, 'effects')))

    def test_observer_rechecks_starting_marker_after_custody_is_released(self):
        directory = runner.location(self.root, 'race')
        os.makedirs(directory)
        marker = os.path.join(directory, 'state.json')
        runner.save(marker, {'state': 'starting', 'signature': 'sig'})
        acquire = runner.locked

        def launched_before_observer_got_lock(path):
            runner.save(marker, {'state': 'launching', 'signature': 'sig'})
            return acquire(path)

        with mock.patch.object(runner, 'locked', side_effect=launched_before_observer_got_lock):
            observation = runner.inspect(directory)
        self.assertEqual(observation['state'], 'interrupted')
        self.assertEqual(observation['last_observation']['state'], 'launching')
        self.assertFalse(observation['replay_allowed'])
    def test_adapter_failure_retains_evidence(self):
        runner.ensure(self.root, 'bad', 'sig', [sys.executable, '-S', '-c',
                      "import sys; sys.stderr.write('failure'); sys.exit(7)"], {})
        directory = runner.location(self.root, 'bad')
        self.assertEqual(self.wait(directory)['returncode'], 7)
        self.assertEqual(self.text(os.path.join(directory, 'stderr')), 'failure')
    def worker(self, remote):
        offer = dict(contract='host.terminal.run:1', resource='terminal', argv=self.argv())
        worker = Worker(os.path.join(self.root, 'worker.sqlite'), remote, [offer], None)
        worker.db.execute('INSERT OR REPLACE INTO fences VALUES(?,?,?)', ('slot', 1, 'lease'))
        return worker, offer
    def action(self):
        return dict(id='command', provider='provider', contract='host.terminal.run:1', inputs={},
                    resource='terminal', guard='slot', generation=1, lease='lease')

    def test_control_read_fault_keeps_reporting_live_custody(self):
        class UnavailableControl(Remote):
            def __init__(self):
                super().__init__()
                self.running_custody = []
                self.fallback = []

            def call(self, name, args, rid=None):
                if name == 'cap.command.state':
                    raise Fault('Control read unavailable', 503)
                if name == 'provider.custody' and args['observation']['state'] == 'running':
                    self.running_custody.append(args)
                    if len(self.running_custody) == 1:
                        raise Fault('Custody RPC unavailable', 503)
                if name == 'cap.heartbeat':
                    self.fallback.append(dict(args))
                return super().call(name, args, rid)

        remote = UnavailableControl()
        worker, offer = self.worker(remote)
        self.addCleanup(worker.db.close)
        offer.update(argv=self.argv(.6), configuration={'heartbeat_interval_seconds': .1})
        action = self.action()
        worker.perform(action)

        self.assertGreaterEqual(len(remote.running_custody), 2)
        custody = remote.running_custody[-1]
        self.assertEqual(custody['operation'], action['id'])
        self.assertEqual(custody['generation'], action['generation'])
        self.assertEqual(custody['observation']['signature'], digest([
            action[k] for k in ('contract', 'inputs', 'resource', 'generation', 'lease')]))
        self.assertIn({'provider': remote.node, 'operation': action['id'], 'generation': action['generation']},
                      remote.fallback)
        self.assertEqual(remote.results[action['id']]['state'], 'succeeded')
        self.assertEqual(self.text(os.path.join(self.root, 'effects')), 'once\n')

    def test_restored_queue_requires_original_identity_before_redelivering_local_result(self):
        remote = Remote()
        remote.lose_ack = True
        worker, _ = self.worker(remote)
        self.addCleanup(worker.db.close)
        action = self.action()
        with self.assertRaises(IOError):
            worker.perform(action)
        restored = dict(action, state='queued', lease='foreign')
        call = remote.call
        submitted = []
        def gateway(name, args, rid=None):
            if name == 'provider.result':
                submitted.append(args)
            if name == 'provider.result' and restored['state'] == 'queued':
                raise Fault('Action has not been claimed', 409)
            if name == 'cap.status':
                return dict(restored)
            if name == 'provider.claim':
                restored['state'] = 'claimed'
                return dict(restored)
            return call(name, args, rid)
        remote.call = gateway
        guard = action.get('guard', action['resource'])
        current_grant = dict(service_id='controller', boot_epoch='new-33', grant_generation=2)
        worker.accept_controller_fence(guard, current_grant)
        action['controller_fence'] = dict(current_grant, boot_epoch='old-32')
        with mock.patch.object(runner, 'ensure', side_effect=AssertionError('runner replay')):
            worker.db.execute("UPDATE actions SET state='uncertain' WHERE id=?", (action['id'],))
            with self.assertRaisesRegex(Fault, 'superseded controller epoch'):
                worker.perform(action)
            worker.db.execute("UPDATE actions SET state='succeeded' WHERE id=?", (action['id'],))
            with self.assertRaisesRegex(Fault, 'differs from runner identity'):
                worker.perform(action)
            self.assertEqual(restored['state'], 'queued')
            restored['state'] = 'claimed'
            with self.assertRaisesRegex(Fault, 'differs from runner identity'):
                worker.perform(action)
            self.assertEqual(submitted, [])
            restored['state'] = 'queued'
            restored['lease'] = action['lease']
            worker.perform(action)
        self.assertEqual(remote.results['command']['state'], 'succeeded')
        self.assertEqual(worker.db.execute('SELECT epoch FROM controller_grants WHERE resource=?',
                                           (guard,)).fetchone(), ('new-33',))
        self.assertEqual(self.text(os.path.join(self.root, 'effects')), 'once\n')
        self.assertEqual(supervised.pending(worker), [])

    def test_lost_ack_restart_redelivers_without_execution(self):
        remote = Remote()
        remote.lose_ack = True
        worker, offer = self.worker(remote)
        action = self.action()
        with self.assertRaises(IOError):
            worker.perform(action)
        self.assertEqual(len(supervised.pending(worker)), 1)
        worker.db.close()
        worker, _ = self.worker(remote)
        try:
            # Simulate an empty controller inbox: the local pending index owns recovery.
            worker.perform(supervised.pending(worker)[0])
            self.assertEqual(supervised.pending(worker), [])
            self.assertEqual(self.text(os.path.join(self.root, 'effects')), 'once\n')
            self.assertEqual(remote.results['command']['state'], 'succeeded')
            directory = runner.location(os.path.join(self.root, 'command-runners'), 'command')
            self.assertFalse(os.path.exists(os.path.join(directory, 'stdout')))
            self.assertTrue(os.path.exists(os.path.join(directory, 'acknowledged.json')))
        finally:
            worker.db.close()
    def test_restart_attaches_running_adapter(self):
        remote = Remote()
        worker, offer = self.worker(remote)
        action = self.action()
        signature = digest([action[k] for k in ('contract','inputs','resource','generation','lease')])
        worker.db.execute('INSERT INTO actions VALUES(?,?,?,?,?)',
                          ('command', signature, 'uncertain', '{}', 'slot'))
        worker.db.execute('INSERT INTO result_retention_eligible VALUES(?,?)', ('command', signature))
        worker.db.execute('INSERT INTO supervised_pending VALUES(?,?,?,?,?)',
                          ('command', signature, encode(action), encode(offer), encode({'ok':{'type':'bool','required':True}})))
        root = os.path.join(self.root, 'command-runners')
        directory = runner.location(root, 'command')
        request = dict(operation='command', inputs={}, progress_path=os.path.join(directory,'progress.json'))
        runner.ensure(root,'command',signature,offer['argv'],request)
        worker.db.close()
        worker, _ = self.worker(remote)
        try:
            worker.perform(action)
            self.assertEqual(self.text(os.path.join(self.root, 'effects')), 'once\n')
            self.assertGreater(remote.heartbeats, 0)
        finally:
            worker.db.close()
    def test_acknowledged_runner_receipts_expire_with_action(self):
        remote = Remote()
        worker, offer = self.worker(remote)
        try:
            worker.perform(self.action())
            directory = runner.location(os.path.join(self.root, 'command-runners'), 'command')
            self.assertTrue(os.path.exists(os.path.join(directory,'acknowledged.json')))
            worker.db.execute("DELETE FROM actions WHERE id='command'")
            supervised.cleanup_expired(worker)
            self.assertFalse(os.path.exists(directory))
            self.assertEqual(list(worker.db.execute('SELECT id FROM supervised_delivery')), [])
        finally:
            worker.db.close()
    def test_ack_cleanup_retry_does_not_republish_empty_result(self):
        remote = Remote()
        worker, offer = self.worker(remote)
        original = worker.cleanup_results
        with mock.patch.object(worker, 'cleanup_results', side_effect=IOError('cleanup interrupted')):
            worker.perform(self.action())
            self.assertEqual(supervised.pending(worker), [])
        try:
            worker.perform(self.action())
            self.assertEqual(remote.results['command']['result'], {'ok': True})
            self.assertEqual(supervised.pending(worker), [])
        finally:
            worker.db.close()

    def test_failed_adapter_cleanup_keeps_diagnostics_without_holding_slot(self):
        remote = Remote()
        worker, offer = self.worker(remote)
        offer['acknowledge_argv'] = [sys.executable, '-c', 'raise SystemExit(7)']
        try:
            worker.perform(self.action())
            self.assertEqual(supervised.pending(worker), [])
            self.assertEqual(worker.db.execute(
                'SELECT id FROM result_cleanup').fetchall(), [('command',)])
            self.assertEqual(self.text(os.path.join(self.root, 'effects')), 'once\n')
            # A new fence must reach admission despite retained cleanup debt.
            remote.call = lambda name, args=None, rid=None: {
                'fences': [dict(id='new', guard='slot', resource='terminal')],
                'actions': []} if name == 'provider.poll' else {}
            class Pool:
                failures, running = {}, {}
                def dispatch(self, actions, fences=()):
                    self.actions, self.fences = actions, fences
                    return 0
            pool = Pool()
            worker.once(pool)
            self.assertEqual([f['id'] for f in pool.fences], ['new'])
            self.assertEqual(pool.actions, [])
            self.assertEqual(worker.db.execute(
                'SELECT id FROM result_cleanup').fetchall(), [('command',)])
        finally:
            worker.db.close()


class LateCompletionTests(unittest.TestCase):
    def test_late_result_does_not_revive_lease_or_emit_success(self):
        from biomerte.app import initialize, Application
        from biomerte.store import uid
        with tempfile.TemporaryDirectory() as home:
            initialize(home)
            app = Application(home)
            def call(name, arguments=None):
                return app.call(name, arguments or {}, uid(), 'site')
            provider = app.config['node']
            call('cap.define', dict(name='host.terminal.run', inputs={'argv':'list'}, outputs={'ok':'bool'}))
            call('cap.offer', dict(provider=provider, contract='host.terminal.run:1', resource='terminal'))
            lease = call('cap.acquire', dict(task='old', contract='host.terminal.run:1', resource='terminal'))
            call('cap.fenced', dict(provider=provider, lease=lease['id'], generation=lease['generation']))
            call('cap.invoke', dict(lease=lease['id'], operation='late', inputs={'argv':[]}))
            # Cancel before claim to force abandonment without depending on a clock.
            call('cap.kill', dict(operation='late'))
            current = call('cap.acquire', dict(task='new', contract='host.terminal.run:1', resource='terminal'))
            call('cap.fenced', dict(provider=provider, lease=current['id'], generation=current['generation']))
            args = dict(provider=provider, operation='late', generation=lease['generation'],
                        state='succeeded', result={'ok':True})
            outcome = call('provider.result', args)
            self.assertEqual(outcome['state'], 'abandoned')
            self.assertEqual(outcome['execution_state'], 'succeeded')
            self.assertEqual(call('provider.result', args), outcome)
            self.assertEqual(call('cap.lease', {'lease':current['id']})['state'], 'bound')
            with self.assertRaises(Fault):
                call('provider.result', dict(args, result={'ok':False}))
            app.close() if hasattr(app, 'close') else None


if __name__ == '__main__':
    unittest.main()


class DockerDeliveryRecoveryTests(unittest.TestCase):
    def test_supervisor_uploads_retained_docker_output_once(self):
        import base64
        import hashlib
        from tests.test_docker_cli import adapter

        publications = []
        class Delivery(Remote):
            def call(self, name, args, rid=None):
                if name == 'artifact.put':
                    raw = base64.b64decode(args['data'])
                    publications.append(raw)
                    return {'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}
                if name == 'provider.claim':
                    from biomerte.api import schema
                    return {'state': 'claimed', 'output_schema': schema(adapter['OUTPUTS'])}
                return super().call(name, args, rid)

        with tempfile.TemporaryDirectory() as root:
            remote = Delivery()
            config = dict(executable=sys.executable, spool=root, workspace=root, client_config=root, socket='/unused')
            action = dict(id='docker-output', contract='docker.cli:1', provider=remote.node, resource='docker',
                          guard='slot', lease='lease', generation=1, inputs={'argv': [
                              '-c', 'import sys;print("out");sys.stderr.write("err");sys.exit(7)']})
            offer = dict(contract=action['contract'], resource=action['resource'], argv=[sys.executable])
            worker = Worker(os.path.join(root, 'worker.sqlite'), remote, [offer], None)
            self.addCleanup(worker.db.close)
            worker.db.execute('INSERT INTO fences VALUES(?,?,?)', ('slot', 1, 'lease'))

            def launch(directory, operation, signature, argv, request, timeout):
                path = os.path.dirname(request['progress_path'])
                os.makedirs(path, exist_ok=True)
                adapter['execute'](config, request['inputs'], remote, request['progress_path'],
                                   deliver_retained_output=request.get('deliver_retained_output', False))
                return {'state': 'finished', 'returncode': 0}

            with mock.patch.object(runner, 'ensure', side_effect=launch) as start:
                worker.perform(action)
            start.assert_called_once()
            self.assertEqual(publications, [b'out\n', b'err'])
            result = remote.results[action['id']]['result']
            self.assertEqual((result['exit_code'], result['stdout'], result['stderr']), (7, 'out\n', 'err'))

    def test_upload_failure_keeps_exact_completion_without_reexecution(self):
        import types,hashlib,base64
        path=os.path.join(os.path.dirname(__file__),'..','providers','pi-docker','docker_cli.py')
        docker=types.ModuleType('runner_docker_delivery');docker.__file__=path
        with open(path) as source:exec(compile(source.read(),path,'exec'),docker.__dict__)
        with tempfile.TemporaryDirectory() as root:
            effects=os.path.join(root,'effects')
            args={'argv':['-S','-c',"open(%r,'a').write('once\\n');print('retained completion')"%effects]}
            cfg=dict(executable=sys.executable,workspace=root,spool=root,socket='/unused',client_config=root)
            class Offline:
                def call(self,*args,**kwargs):raise IOError('lost output upload')
            progress=os.path.join(root,'progress.json')
            with self.assertRaises(IOError):docker.execute(cfg,args,Offline(),progress)
            self.assertTrue(os.path.isfile(os.path.join(root,'docker-completion.json')))
            class Online:
                def call(self,name,args,rid=None):
                    block=base64.b64decode(args['data'])
                    return dict(sha256=hashlib.sha256(block).hexdigest(),size=len(block))
            result=supervised.recover_docker_result(root,dict(inputs=args),Online())
            self.assertEqual(result['exit_code'],0)
            self.assertEqual(result['stdout'],'retained completion\n')
            self.assertEqual(set(result),set(docker.OUTPUTS))
            with open(os.path.join(root,'docker-completion.json')) as stream:
                self.assertTrue(json.load(stream)['result']['evidence']['quiescent'])
            with open(effects) as source:self.assertEqual(source.read(),'once\n')
            with self.assertRaises(Fault):
                supervised.recover_docker_result(root,dict(inputs={'argv':['different']}),Online())
            with open(os.path.join(root,'docker.stdout'),'ab') as stream:stream.write(b'tampered')
            with self.assertRaises(Fault):supervised.recover_docker_result(root,dict(inputs=args),Online())
