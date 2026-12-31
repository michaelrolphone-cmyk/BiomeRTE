import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock
from biomerte.store import Fault, digest, encode
from biomerte.worker import Worker, run_worker


class FinishedProbe(Exception):
    pass


class RegistrationRecovery(unittest.TestCase):
    def test_writer_contention_defers_new_grant_until_fresh_poll_before_dispatch(self):
        remote = mock.Mock(node='provider', site='test', realm='site')
        grant = dict(service_id='service', boot_epoch='boot-1', grant_generation=1)
        action = dict(id='command', guard='slot', resource='device', generation=1,
                      lease='lease', contract='effect:1', inputs={})
        remote.call.side_effect = lambda name, args: dict(fences=[], actions=[dict(action)],
                                                          controller_fence=dict(grant))
        with tempfile.TemporaryDirectory() as path:
            worker = Worker(str(Path(path) / 'worker.sqlite'), remote, [])
            self.addCleanup(worker.db.close)
            worker.accept_controller_fence('slot', grant)
            rival = sqlite3.connect(worker.path, isolation_level=None)
            self.addCleanup(rival.close)
            rival.execute('BEGIN IMMEDIATE')
            self.addCleanup(rival.rollback)
            worker.accept_controller_fence('slot', grant)
            with self.assertRaises(Fault):
                worker.accept_controller_fence('slot', dict(grant, grant_generation=True))
            grant['grant_generation'] = 2
            with mock.patch.object(worker, 'perform') as effect:
                with self.assertRaisesRegex(Fault, 'ledger busy') as caught:
                    worker.once(receipt_maintenance=mock.Mock())
                self.assertEqual(caught.exception.status, 503)
                self.assertEqual(worker.db.execute('PRAGMA busy_timeout').fetchone(), (30000,))
                self.assertEqual(worker.db.execute('SELECT generation FROM controller_grants').fetchone(), (1,))
                effect.assert_not_called()
                rival.rollback()
                self.assertEqual(worker.once(receipt_maintenance=mock.Mock()), 1)
                effect.assert_called_once()
                self.assertEqual(worker.db.execute('SELECT generation FROM controller_grants').fetchone(), (2,))

    def test_initialized_recovery_projections_need_no_writer(self):
        from biomerte.supervised_commands import pending
        remote = mock.Mock(node='provider', site='test', realm='site')
        with tempfile.TemporaryDirectory() as path:
            worker = Worker(str(Path(path) / 'worker.sqlite'), remote, [])
            self.addCleanup(worker.db.close)
            rival = sqlite3.connect(worker.path, isolation_level=None)
            self.addCleanup(rival.close)
            rival.execute('BEGIN IMMEDIATE')
            self.addCleanup(rival.rollback)
            worker.db.execute('PRAGMA busy_timeout=0')
            statements = []
            worker.db.set_trace_callback(statements.append)
            worker._initialize_result_recovery()
            self.assertEqual(pending(worker), [])
            self.assertTrue(all(s.lstrip().upper().startswith('SELECT') for s in statements), statements)

    def test_unanswered_old_receipt_does_not_delay_fresh_fence(self):
        old = dict(id='old', provider='enrolled-provider', contract='sample:1', inputs={},
                   resource='slot', generation=1, lease='old-lease', state='succeeded', result={'ok': True})
        signature = digest([old[k] for k in ('contract', 'inputs', 'resource', 'generation', 'lease')])
        offer = dict(contract=old['contract'], resource=old['resource'])
        receipt_started, allow_receipt = threading.Event(), threading.Event()
        fresh_fenced, stopped, retired = threading.Event(), threading.Event(), threading.Event()

        class Remote:
            node, site, realm = old['provider'], 'test-site', 'site'

            def call(self, name, args, rid=None):
                if name == 'cap.status':
                    receipt_started.set()
                    if allow_receipt.wait(5):
                        return old
                    raise AssertionError('fixture did not release the historical receipt')
                if name == 'provider.poll':
                    if stopped.is_set():
                        raise FinishedProbe
                    fences = [] if fresh_fenced.is_set() else [dict(id='fresh-lease', resource='slot', generation=2)]
                    return dict(fences=fences, actions=[], activations=[])
                if name == 'cap.fenced':
                    self.fence = args
                    fresh_fenced.set()
                    return {}
                if name == 'cap.offer':
                    return {}
                raise AssertionError(name)

        original_retire = Worker.retire_result

        def record_retirement(worker, *args, **kwargs):
            result = original_retire(worker, *args, **kwargs)
            if result:
                retired.set()
            return result

        remote = Remote()
        with tempfile.TemporaryDirectory() as path, ThreadPoolExecutor(max_workers=1) as pool:
            seed = Worker(str(Path(path) / 'worker.sqlite'), remote, [offer])
            try:
                seed.db.execute('INSERT INTO actions VALUES(?,?,?,?,?)',
                                (old['id'], signature, old['state'], encode(old['result']), old['resource']))
                seed.db.execute('INSERT INTO result_retention_eligible VALUES(?,?)', (old['id'], signature))
                with mock.patch.object(Worker, 'retire_result', record_retirement):
                    process = pool.submit(run_worker, path, remote, dict(offers=[offer], poll_seconds=.01), False)
                    try:
                        self.assertTrue(receipt_started.wait(2))
                        self.assertTrue(fresh_fenced.wait(1), 'Historical receipt blocked fresh provider polling')
                        self.assertEqual(dict(provider=remote.node, lease='fresh-lease', generation=2), remote.fence)
                        self.assertIsNone(seed.db.execute('SELECT id FROM result_acknowledged').fetchone())
                        allow_receipt.set()
                        self.assertTrue(retired.wait(2))
                        self.assertEqual((old['id'],), seed.db.execute('SELECT id FROM result_acknowledged').fetchone())
                    finally:
                        allow_receipt.set()
                        stopped.set()
                        with self.assertRaises(FinishedProbe):
                            process.result(timeout=5)
            finally:
                seed.db.close()

    def test_partial_registration_keeps_serving_inbox_and_retries_only_missing_offer(self):
        events = []
        failed = False

        class Remote:
            node = 'enrolled-provider'
            site, realm = 'test-site', 'site'

            def call(self, name, args, rid=None):
                nonlocal failed
                contract = args['contract']
                events.append((contract, rid))
                if contract == 'second:1' and not failed:
                    failed = True
                    raise RuntimeError('The shared controller runtime is temporarily unavailable')

        def poll(worker, pool, **kwargs):
            events.append(('inbox', None))
            if sum(name == 'inbox' for name, _ in events) == 1:
                raise RuntimeError('Managed controller is busy')
            if sum(name == 'inbox' for name, _ in events) == 5:
                raise FinishedProbe
            return 0

        offers = [dict(contract=name + ':1', resource=name) for name in ('first', 'second', 'third')]
        with tempfile.TemporaryDirectory() as path, mock.patch.object(Worker, 'once', poll), \
                mock.patch('biomerte.worker.time.sleep'), self.assertRaises(FinishedProbe):
            run_worker(path, Remote(), dict(offers=offers, retry_seconds=0), False)
        attempts = [(name, rid) for name, rid in events if name != 'inbox']
        self.assertEqual([name for name, _ in attempts], ['first:1', 'second:1', 'third:1', 'second:1'])
        self.assertTrue(attempts[1][1])
        self.assertEqual(attempts[1][1], attempts[3][1])
        self.assertLess(events.index(('inbox', None)), events.index(attempts[1]))

    def test_one_shot_preserves_registration_then_poll_for_legacy_remote(self):
        events = []
        class Remote:
            node, site, realm = 'provider', 'test-site', 'site'
            def call(self, name, args):
                events.append(args['contract'])

        offers = [dict(contract=name, resource='r') for name in ('first', 'second')]
        with tempfile.TemporaryDirectory() as path, mock.patch.object(
                Worker, 'once', lambda worker, pool: events.append('inbox')):
            self.assertEqual(0, run_worker(path, Remote(), dict(offers=offers), True))
        self.assertEqual(['first', 'second', 'inbox'], events)

    def test_unrelated_runtime_error_keeps_its_original_failure(self):
        class Remote:
            node, site, realm = 'provider', 'test-site', 'site'
            def call(self, name, args):
                raise RuntimeError('Unexpected gateway origin')

        with tempfile.TemporaryDirectory() as path, self.assertRaisesRegex(RuntimeError, 'Unexpected gateway origin'):
            run_worker(path, Remote(), dict(offers=[dict(contract='first', resource='r')]), False)
