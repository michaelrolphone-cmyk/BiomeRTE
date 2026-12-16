"""Regression coverage for bounded lease and result lifecycle."""
import tempfile
import unittest
from unittest.mock import patch
from biomerte.app import Application, initialize
from biomerte.store import Fault, Records, encode, uid


class BoundedLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        initialize(self.tmp.name)
        self.app = Application(self.tmp.name)
        self.now = 10000.
        self.clock = patch('time.time', side_effect=lambda: self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.call('cap.define', name='sample', inputs={}, outputs={})

    def call(self, op, **args):
        return self.app.call(op, args, uid())

    def offer(self, cls='command', **cfg):
        cfg['lease_class'] = cls
        return self.call('cap.offer', provider='test', contract='sample:1', resource='slot',
                         configuration=cfg)

    def test_read_claim_uses_active_index_and_still_observes_dirty_siblings(self):
        from biomerte.api import Context
        from biomerte.providers import claim

        self.offer('persistent', effect_class='read', max_concurrent_reads=1)
        lease = self.acquire()
        self.call('cap.fenced', provider='test', lease=lease['id'], generation=lease['generation'])
        for operation in ('read-a', 'read-b'):
            self.call('cap.invoke', lease=lease['id'], inputs={}, operation=operation,
                      release_after_result=False)
        store = self.app.stores['site']
        def check(tx):
            for index in range(4000):
                key = 'historical-' + str(index)
                tx.put('actions', key, dict(id=key, state='succeeded', lease=lease['id']))
            instructions = []
            tx.db.set_progress_handler(lambda: instructions.append(1) or 0, 1000)
            try:
                value = claim(tx, Context(self.app), 'test', 'read-a', lease['generation'])
            finally:
                tx.db.set_progress_handler(None, 0)
            self.assertEqual(value['state'], 'claimed')
            # A scan of the historical rows costs over 60k SQLite instructions.
            self.assertLess(len(instructions), 15)
            tx.db.execute("UPDATE records SET value=value WHERE kind='actions' AND id='read-a'")
            with self.assertRaises(Fault) as full:
                claim(tx, Context(self.app), 'test', 'read-b', lease['generation'])
            self.assertEqual(full.exception.status, 429)
        store.execute(check)

    def acquire(self, task='one'):
        return self.call('cap.acquire', task=task, contract='sample:1', resource='slot')

    def action(self, cls='command', **cfg):
        self.offer(cls, **cfg)
        lease = self.acquire()
        self.call('cap.fenced', provider='test', lease=lease['id'], generation=lease['generation'])
        action = self.call('cap.invoke', lease=lease['id'], inputs={}, operation='one')
        self.call('provider.claim', provider='test', operation='one', generation=lease['generation'])
        return lease, action

    def test_task_lease_lookup_skips_the_full_inventory_and_reads_dirty_records(self):
        def seed(tx):
            for key, task in (('a', 'wanted'), ('b', 'other'), ('c', 'wanted')):
                tx.put('leases', key, dict(id=key, task=task, state='released'))
            tx.db.execute('UPDATE records SET value=? WHERE kind=? AND id=?',
                          (encode(dict(id='b', task='wanted', state='released')), 'leases', 'b'))
            tx.db.execute('UPDATE records SET value=? WHERE kind=? AND id=?',
                          (encode(dict(id='c', task='other', state='released')), 'leases', 'c'))

        self.app.stores['site'].execute(seed)
        original = Records.rows

        def no_full_scan(tx, kind):
            if kind == 'leases':
                self.fail('a task-scoped read scanned unrelated lease history')
            return original(tx, kind)

        with patch.object(Records, 'rows', no_full_scan):
            self.assertEqual(['a', 'b'], [row['id'] for row in self.call('cap.leases', task='wanted')])
            self.assertEqual(['c'], [row['id'] for row in self.call('cap.leases', task='other')])
            self.assertEqual([], self.call('cap.leases', task='absent'))
        self.assertEqual(['a', 'b', 'c'], [row['id'] for row in self.call('cap.leases')])

    def test_fence_timeout_abandons_queued_action_and_promotes_without_caller(self):
        self.offer('persistent')
        lease = self.acquire()
        self.call('cap.invoke', lease=lease['id'], inputs={}, operation='one')
        second = self.acquire('two')
        self.now += 121
        self.app.tick('site')
        self.assertEqual('released', self.call('cap.lease', lease=lease['id'])['state'])
        self.assertEqual('abandoned', self.call('cap.status', operation='one')['state'])
        self.assertEqual('fencing', self.call('cap.lease', lease=second['id'])['state'])
        with self.assertRaises(Fault) as e:
            self.call('cap.fenced', provider='test', lease=lease['id'], generation=lease['generation'])
        self.assertEqual(409, e.exception.status)

    def test_uninvoked_command_releases_slot_after_idle_watch(self):
        self.offer(watch_ttl_seconds=30)
        first = self.acquire()
        self.call('cap.fenced', provider='test', lease=first['id'], generation=first['generation'])
        next_owner = self.acquire('next')
        self.now += 31
        self.app.tick('site')
        self.assertEqual('released', self.call('cap.lease', lease=first['id'])['state'])
        self.assertEqual('fencing', self.call('cap.lease', lease=next_owner['id'])['state'])

    def test_legacy_empty_command_gets_one_grace_period_and_can_be_renewed(self):
        self.offer(watch_ttl_seconds=30)
        lease = self.acquire()
        self.call('cap.fenced', provider='test', lease=lease['id'], generation=lease['generation'])
        def pre_upgrade(tx):
            stored = tx.need('leases', lease['id'])
            stored['lease_policy']['reservation_policy'].pop('idle_seconds', None)
            tx.put('leases', lease['id'], stored)
            tx.drop('_reservation_activity', lease['id'])
        self.app.stores['site'].execute(pre_upgrade)
        self.now += 86400
        self.app.tick('site')
        self.now += 25
        self.assertEqual('bound', self.acquire()['state'])
        self.now += 24
        self.app.tick('site')
        self.assertEqual('bound', self.call('cap.lease', lease=lease['id'])['state'])
        self.now += 31
        self.app.tick('site')
        self.assertEqual('released', self.call('cap.lease', lease=lease['id'])['state'])

    def test_read_renewals_extend_only_live_idle_clock(self):
        self.offer(write=False, watch_ttl_seconds=20)
        lease = self.acquire()
        args = dict(lease=lease['id'], generation=lease['generation'])
        self.call('cap.fenced', provider='test', **args)
        for step in (12, 15, 19):
            self.now += step
            self.app.tick('site')
            renewed = self.call('cap.renew', **args)
            self.assertEqual(('bound', args['generation'], lease['guard']),
                             (renewed['state'], renewed['generation'], renewed['guard']))
            self.assertEqual([], self.call('provider.poll', provider='test')['fences'])
        # The idle deadline applies even before the next maintenance tick.
        self.now += 20
        with self.assertRaisesRegex(Fault, 'expired'):
            self.call('cap.renew', **args)
        self.app.tick('site')
        self.assertEqual('released', self.call('cap.lease', lease=lease['id'])['state'])

    def test_changed_registration_and_legacy_read_require_new_provider_ack(self):
        self.offer(write=False)
        lease = self.acquire()
        args = dict(lease=lease['id'], generation=lease['generation'])
        self.call('cap.fenced', provider='test', **args)
        for change in ('changed', 'legacy'):
            if change == 'changed':
                self.offer(write=False, host='new-host')
            else:
                def legacy(tx):
                    row = tx.need('leases', lease['id'])
                    row.pop('read_registration')
                    tx.put('leases', row['id'], row)
                self.app.stores['site'].execute(legacy)
            fenced = self.call('cap.renew', **args)
            self.assertEqual('fencing', fenced['state'])
            self.assertGreater(fenced['generation'], args['generation'])
            with self.assertRaisesRegex(Fault, 'Superseded'):
                self.call('cap.renew', **args)
            args['generation'] = fenced['generation']
            with self.assertRaisesRegex(Fault, 'unavailable'):
                self.call('cap.renew', **args)
            self.call('cap.fenced', provider='test', **args)
            self.assertEqual(args['generation'], self.call('cap.renew', **args)['generation'])
        self.call('cap.offer', provider='test', contract='sample:1', resource='slot', state='offline')
        with self.assertRaisesRegex(Fault, 'unavailable'):
            self.call('cap.renew', **args)

    def test_reader_renewal_does_not_extend_running_provider_command_watch(self):
        lease, action = self.action(write=False, watch_ttl_seconds=20)
        self.now += 15
        args = dict(lease=lease['id'], generation=lease['generation'])
        self.assertEqual(args['generation'], self.call('cap.renew', **args)['generation'])
        self.now += 6
        self.app.tick('site')
        self.assertEqual('abandoned', self.call('cap.status', operation=action['id'])['state'])
        with self.assertRaises(Fault):
            self.call('cap.renew', **args)

    def test_unfenced_command_retains_full_fence_interval(self):
        self.offer(watch_ttl_seconds=10, fence_ttl_seconds=60)
        lease = self.acquire()
        self.now += 30
        self.app.tick('site')
        self.call('cap.fenced', provider='test', lease=lease['id'], generation=lease['generation'])
        self.now += 9
        self.app.tick('site')
        self.assertEqual('bound', self.call('cap.lease', lease=lease['id'])['state'])

    def test_stream_and_manually_retained_reservations_preserve_their_lifetime(self):
        for configuration in ({'stream': {'enabled': True}},
                              {'reservation_policy': {'release_after_result': False}}):
            with self.subTest(configuration=configuration):
                self.offer(**configuration)
                lease = self.acquire()
                self.call('cap.fenced', provider='test', lease=lease['id'], generation=lease['generation'])
                self.now += 86400
                self.app.tick('site')
                self.assertEqual('bound', self.call('cap.lease', lease=lease['id'])['state'])
                self.call('cap.release', lease=lease['id'])

    def test_explicit_unlimited_idle_reservation_is_preserved(self):
        self.offer(reservation_policy={'idle_seconds': 0})
        lease = self.acquire()
        self.call('cap.fenced', provider='test', lease=lease['id'], generation=lease['generation'])
        self.now += 86400
        self.app.tick('site')
        self.assertEqual('bound', self.call('cap.lease', lease=lease['id'])['state'])

    def test_watch_progress_and_restart(self):
        lease, action = self.action()
        self.now += 100
        self.call('cap.heartbeat', provider='test', operation='one', generation=lease['generation'])
        self.app = Application(self.tmp.name)
        self.now += 100
        self.app.tick('site')
        self.assertEqual('claimed', self.call('cap.status', operation='one')['state'])
        self.now += 21
        self.app.tick('site')
        self.assertEqual('abandoned', self.call('cap.status', operation='one')['state'])
        for op in ('provider.result', 'provider.claim', 'cap.heartbeat'):
            args = dict(provider='test', operation='one', generation=action['generation'])
            if op == 'provider.result':
                args.update(state='succeeded', result={})
            with self.assertRaises(Fault) as e:
                self.call(op, **args)
            self.assertEqual(409, e.exception.status)

    def test_assistant_wait_keeps_abandoned_submission_until_workflow_finishes(self):
        from biomerte.api import Context
        from biomerte.lifecycle import RETENTION, sweep
        from biomerte.providers import recover_reservations

        self.offer(watch_ttl_seconds=20)
        request = dict(contract='sample:1', inputs={}, resource='slot', operation='assistant-push')
        action = self.call('cap.submit', **request)
        binding = dict(provider='test', lease=action['lease'], generation=action['generation'])
        self.call('cap.fenced', **binding)
        self.call('provider.claim', provider='test', operation=action['id'], generation=action['generation'])
        run = {'id': 'workflow', 'state': 'running', 'tokens': [{'assistant_wait': {'operation': action['id']}}]}
        store = self.app.stores['site']
        store.execute(lambda tx: tx.put('runs', run['id'], run))
        self.now += 21
        store.execute(lambda tx: recover_reservations(tx, Context(self.app)))
        abandoned = self.call('cap.status', operation=action['id'])
        self.assertEqual(abandoned['state'], 'abandoned')
        self.now += RETENTION + 1
        self.app = Application(self.tmp.name)
        store = self.app.stores['site']
        store.execute(lambda tx: sweep(tx, Context(self.app), self.now))
        retained = self.call('cap.submit', **request)
        self.assertEqual(retained, abandoned)
        self.assertEqual(self.call('cap.lease', lease=action['lease'])['state'], 'released')
        store.execute(lambda tx: tx.put('runs', run['id'], dict(run, state='completed')))
        store.execute(lambda tx: sweep(tx, Context(self.app), self.now))
        self.assertIsNone(store.execute(lambda tx: tx.get('actions', action['id'])))
        self.assertIsNone(store.execute(lambda tx: tx.get('_submissions', action['id'])))

    def test_persistent_has_no_watch_or_heartbeat_requirement(self):
        lease, action = self.action('persistent')
        self.now += 100000
        self.app.tick('site')
        self.assertEqual('claimed', self.call('cap.status', operation='one')['state'])
        self.call('provider.result', provider='test', operation='one',
                  generation=action['generation'], state='succeeded', result={})
        self.assertEqual('bound', self.call('cap.lease', lease=lease['id'])['state'])

    def test_long_command_misses_are_elapsed_intervals_not_tick_count(self):
        lease, action = self.action('long_command', heartbeat_interval_seconds=10, missed_heartbeats_limit=3)
        for i in range(20):
            self.app.tick('site')
        self.now += 29
        self.app.tick('site')
        self.assertEqual('claimed', self.call('cap.status', operation='one')['state'])
        self.call('cap.heartbeat', provider='test', operation='one', generation=lease['generation'])
        self.now += 30
        self.app.tick('site')
        self.assertEqual('abandoned', self.call('cap.status', operation='one')['state'])

    def test_destination_ack_is_not_redelivered_and_expiry_cleans_records(self):
        self.call('destination.register', id='bot', kind='app', inbox='results',
                  ttl_seconds=3600, retention_seconds=1800)
        self.offer()
        lease = self.acquire()
        self.call('cap.fenced', provider='test', lease=lease['id'], generation=lease['generation'])
        a = self.call('cap.invoke', lease=lease['id'], inputs={}, operation='one', destination='bot')
        self.call('provider.claim', provider='test', operation='one', generation=a['generation'])
        self.call('provider.result', provider='test', operation='one', generation=a['generation'],
                  state='succeeded', result={})
        self.assertEqual(1, len(self.call('inbox.list', destination='bot')))
        self.call('inbox.ack', destination='bot', operation='one')
        self.app.tick('site')
        self.assertEqual([], self.call('inbox.list', destination='bot'))
        self.now += 901
        self.app.tick('site')
        with self.assertRaises(Fault):
            self.call('cap.status', operation='one')
        # Generation remains monotonic after action, lease and guard collection.
        again = self.acquire('two')
        self.assertGreater(again['generation'], a['generation'])

    def test_no_destination_without_registration_and_no_ephemeral_inbox(self):
        self.offer()
        lease = self.acquire()
        with self.assertRaises(Fault):
            self.call('cap.invoke', lease=lease['id'], inputs={}, operation='one', destination='absent')
        a = self.call('cap.invoke', lease=lease['id'], inputs={}, operation='two')
        self.assertEqual('', a['destination'])
        with self.app.stores['site'].connect() as db:
            self.assertEqual(0, db.execute("SELECT COUNT(*) FROM records WHERE kind='result_inbox'").fetchone()[0])

    def test_invalid_policy_does_not_publish(self):
        for cfg in ({'lease_class': 'wrong'}, {'watch_ttl_seconds': 901},
                    {'heartbeat_interval_seconds': 0}, {'missed_heartbeats_limit': 1.2}):
            with self.assertRaises(Fault):
                self.call('cap.offer', provider='test', contract='sample:1', resource='slot', configuration=cfg)

    def test_recovery_uses_active_state_and_expiry_indexes_not_historical_bodies(self):
        from biomerte.store import Records
        from biomerte.api import Context
        from biomerte.providers import recover_reservations
        lease, action = self.action()
        def seed(tx):
            for i in range(25000):
                tx.put('actions','history-%05d'%i,dict(id='history-%05d'%i,lease='old',
                    generation=1,state='succeeded',result={'large_history':'historical'},expires_at=20000))
        self.app.stores['site'].execute(seed)
        original = Records.rows
        def no_history(tx, kind):
            if kind in ('actions','leases','guards','events','runs','artifacts','_receipt'):
                raise AssertionError('Recovery decoded complete historical '+kind)
            return original(tx,kind)
        self.now += 121
        with patch.object(Records,'rows',no_history):
            recovered = self.app.stores['site'].execute(lambda tx:recover_reservations(tx,Context(self.app)))
        self.assertEqual(1,recovered)
        self.assertEqual('abandoned',self.call('cap.status',operation='one')['state'])

    def test_derived_index_does_not_constrain_arbitrary_document_shapes(self):
        value={'state':{'mode':'ready'},'lease':{'nested':True},'expires_at':{'not_a_lifecycle':True}}
        self.app.stores['site'].execute(lambda tx:tx.put('custom','shape',value))
        result=self.app.stores['site'].execute(lambda tx:tx.need('custom','shape'))
        self.assertEqual(value,result)

    def test_adapter_launch_failure_records_nonexecution_without_masking_error(self):
        import os
        from biomerte.worker import Worker
        lease, action = self.action()
        class Remote:
            node='test'
            site='site'
            realm='site'
            def call(inner, name, args, rid=None):
                return self.app.call(name,args,rid or uid())
        worker=Worker(os.path.join(self.tmp.name,'worker.sqlite'),Remote(),
                      [{'contract':'sample:1','resource':'slot','argv':['/nonexistent/biomerte-adapter']}])
        try:
            worker.perform(action)
            result=self.call('cap.status',operation='one')
            self.assertEqual('failed',result['state'])
            self.assertFalse(result['result']['evidence']['executed'])
            self.assertTrue(result['result']['evidence']['quiescent'])
            self.assertIn('No such file',result['result']['reason'])
        finally:
            worker.db.close()

    def test_persistent_provider_offline_revokes_authority_without_duration_watch(self):
        lease,action=self.action('persistent')
        self.call('cap.offer',provider='test',contract='sample:1',resource='slot',state='offline',
                  configuration={'lease_class':'persistent'})
        self.app.tick('site')
        self.assertEqual('abandoned',self.call('cap.status',operation='one')['state'])
        self.assertEqual('provider_offline',self.call('cap.status',operation='one')['result']['reason'])
        released = self.call('cap.lease',lease=lease['id'])
        self.assertEqual(('released','provider_offline'),
                         (released['state'],released['release_reason']))
