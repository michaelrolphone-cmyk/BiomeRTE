import json
import time
import unittest
from unittest.mock import patch

import test_delivery as delivery
import test_idle_backlog as idle
from biomerte import assistant_support, assistant_maintenance
from biomerte.app import Application


class MaintenanceAdmission(unittest.TestCase):
    setUp = delivery.Delivery.setUp
    tearDown = delivery.Delivery.tearDown
    execute = delivery.Delivery.execute
    frame = delivery.Delivery.frame
    install = delivery.Delivery.install
    r = delivery.Delivery.r
    wait_for = idle.IdleBacklog.wait_for
    catch = idle.IdleBacklog.catch
    inputs = idle.IdleBacklog.inputs

    def start(self, trigger='initial', hold=False):
        self.install()
        if hold:
            # A source task stays in flight while the independently armed idle branch admits work.
            graph = {'start': 'start', 'inputs': {'frame': 'obj'}, 'nodes': {
                'start': {'type': 'start', 'next': 'admit'},
                'admit': {'type': 'service', 'operation': 'assistant.maintenance_admit',
                          'args': {'frame': {'$': 'input.frame'}}, 'next': 'hold'},
                'hold': {'type': 'message', 'next': 'done'}, 'done': {'type': 'end'}}}
            for name in ('quality_scan', 'cycle_commit', 'lifecycle'):
                if name != 'quality_scan':
                    graph = json.loads((delivery.R / 'compiled' / (name + '.json')).read_text())
                self.app.call('process.publish', {'name': 'assistant.' + name, 'graph': graph}, 'hold-' + name)
        self.r()
        self.execute(lambda tx: assistant_support.admit(
            tx, self.ctx, tx.need('assistant_responsibilities', 'r'), trigger))

    def test_forged_timer_and_real_work_event_do_not_admit_discovery(self):
        with patch('time.time', return_value=time.time()) as clock, patch(
                'biomerte.assistant_maintenance_queue.quality_projects', return_value={'repo': {}}):
            self.start(trigger='wake:external:timer', hold=True)
            first, signal = self.catch()
            self.assertFalse(self.execute(lambda tx: tx.rows('assistant_maintenance_receipts')))
            clock.return_value = signal['deadline'] - 600
            self.execute(lambda tx: tx.emit('work.created', {'id': 'signal-before-poll'}))
            second, again = self.catch(exclude=first)
            self.assertEqual(again['deadline'], signal['deadline'])
            self.assertEqual(len(self.inputs()), 2)
            self.assertFalse(self.execute(lambda tx: tx.rows('assistant_idle_wakes'))[0]['period_elapsed'])
            self.assertFalse(self.execute(lambda tx: tx.rows('assistant_maintenance_receipts')))
            clock.return_value = again['deadline']
            self.execute(lambda tx: tx.emit('work.created', {'id': 'concurrent-unrelated-event'}))
            self.catch(exclude=second)
            scan = self.wait_for(lambda tx: tx.rows('assistant_maintenance_receipts'))[0]
            wake = self.execute(lambda tx: tx.need('assistant_idle_wakes', scan['cycle_id']))
            self.assertEqual((wake['reason'], wake['elapsed'], wake['period_elapsed']), ('timer', 3600, True))

    def test_real_timer_survives_restart_and_does_not_block_new_work_or_overlap(self):
        with patch('time.time', return_value=time.time()) as clock, patch(
                'biomerte.assistant_maintenance_queue.quality_projects', return_value={'repo': {}}):
            self.start(hold=True)
            first, signal = self.catch()
            self.app = Application(self.tmp.name)
            self.tx = self.app.stores['site']
            clock.return_value = signal['deadline']
            second, signal = self.catch(exclude=first)
            receipt = self.wait_for(lambda tx: tx.rows('assistant_maintenance_receipts'))[0]
            origin = self.execute(lambda tx: tx.need('assistant_idle_wakes', receipt['cycle_id']))
            self.assertEqual((origin['wait_run'], origin['reason'], origin['elapsed']), (first, 'timer', 3600))
            clock.return_value = signal['deadline']
            third, _ = self.catch(exclude=second)
            self.assertEqual(len(self.execute(lambda tx: tx.rows('assistant_maintenance_receipts'))), 1)
            self.execute(lambda tx: tx.emit('work.created', {'id': 'normal-work'}))
            self.catch(exclude=third)
            self.assertEqual(len(self.inputs()), 4)
            self.assertEqual(self.execute(lambda tx: tx.need('runs', receipt['run_id'])['state']), 'running')

    def test_unconsumed_hourly_check_moves_to_next_idle_owner_once(self):
        with patch('time.time', return_value=time.time()) as clock, patch(
                'biomerte.assistant_maintenance_queue.quality_projects', return_value={'repo': {}}):
            self.start(hold=True)
            first, signal = self.catch()
            clock.return_value = signal['deadline']
            with patch('biomerte.assistant_maintenance.available', return_value=False):
                second, _ = self.catch(exclude=first)
                self.wait_for(lambda tx: tx.need('assistant_responsibilities', 'r').get('active_cycle') is None)
                for _ in range(12):
                    self.app.tick('site')
                due = self.execute(lambda tx: tx.need('assistant_maintenance_due', 'r'))
                self.assertFalse(self.execute(lambda tx: tx.rows('assistant_maintenance_receipts')))
            self.execute(lambda tx: tx.emit('assistant.operation.settled', {'id': 'observer'}))
            self.catch(exclude=second)
            receipt = self.wait_for(lambda tx: tx.rows('assistant_maintenance_receipts'))[0]
            self.assertNotEqual(receipt['cycle_id'], due['cycle_id'])
            self.assertEqual(receipt['timer_cycle'], due['cycle_id'])
            self.assertIsNone(self.execute(lambda tx: tx.get('assistant_maintenance_due', 'r')))

    def test_pending_review_releases_scan_lane_and_coalesces_same_source(self):
        finding = dict(id='finding', responsibility_id='r', project='repo', base_branch='main', category='documentation',
                       path='readme.md', anchor='unexplained', commit='a', policy_revision='p')
        def arrange(tx):
            tx.put('assistant_responsibilities', 'r', {'id': 'r', 'epoch': 1, 'desired': 'run'})
            tx.put('assistant_quality_findings', finding['id'], finding)
            for cycle in ('one', 'two'):
                tx.put('runs', cycle, {'id': cycle, 'rev': 'v', 'name': 'assistant.quality_scan',
                                       'state': 'running'})
                tx.put('assistant_maintenance_receipts', cycle, {'cycle_id': cycle, 'run_id': cycle,
                       'owner_epoch': 1, 'responsibility_id': 'r', 'phase': 'scan'})
            tx.put('assistant_maintenance_active', 'r', 'one')
        self.execute(arrange)
        def slot(cycle):
            self.ctx.workflow = {'name': 'assistant.quality_scan', 'run_id': cycle, 'revision': 'v'}
            return self.execute(lambda tx: assistant_maintenance.review_slot(tx, self.ctx, {
                'cycle_id': cycle, 'owner_epoch': 1, 'responsibility_id': 'r', 'finding_id': 'finding'}))
        with patch('biomerte.assistant_maintenance_queue.quality_projects', return_value={'repo': {}}):
            self.assertFalse(self.execute(lambda tx: assistant_maintenance.available(tx, 'r')))
            self.assertEqual(slot('one'), {'requested': True})
            self.assertTrue(self.execute(lambda tx: assistant_maintenance.available(tx, 'r')))
            self.assertEqual(slot('two'), {'requested': False})
            # Old terminal runs may have left history retention by the next inspection.
            self.execute(lambda tx: tx.drop('runs', 'one'))
            self.assertEqual(slot('two'), {'requested': True})

    def test_short_observation_does_not_trigger_a_scan(self):
        with patch('time.time', return_value=time.time()) as clock, patch(
                'biomerte.assistant_maintenance_queue.quality_projects', return_value={'repo': {}}):
            self.start(hold=True)
            self.wait_for(lambda tx: tx.rows('assistant_finalizations'))
            def shorten_coverage(tx):
                r = tx.need('assistant_responsibilities', 'r')
                cycle = r['checkpoint']['cycle_id']
                receipt = tx.need('assistant_finalizations', cycle)
                receipt['coverage']['due_at'] = clock.return_value + 120
                r['coverage'] = receipt['coverage']
                tx.put('assistant_finalizations', cycle, receipt)
                tx.put('assistant_responsibilities', 'r', r)
            self.execute(shorten_coverage)
            first, signal = self.catch()
            # Even a delayed controller cannot turn a short inspection into an hourly discovery.
            clock.return_value = max(signal['deadline'], clock.return_value + 3600)
            self.catch(exclude=first)
            self.assertEqual(self.execute(lambda tx: tx.rows('assistant_idle_wakes'))[0]['elapsed'], 120)
            self.assertFalse(self.execute(lambda tx: tx.rows('assistant_maintenance_receipts')))

    def test_hourly_scan_runs_while_prior_repair_is_waiting(self):
        with patch('time.time', return_value=time.time()) as clock, patch(
                'biomerte.assistant_maintenance_queue.quality_projects', return_value={'repo': {}}):
            self.start(hold=True)
            first, signal = self.catch()

            graph = {'start': 'start', 'nodes': {'start': {'type': 'start', 'next': 'hold'},
                     'hold': {'type': 'message', 'next': 'done'}, 'done': {'type': 'end'}}}
            self.app.call('process.publish', {'name': 'test.repair_wait', 'graph': graph}, 'publish-repair-wait')
            run = self.app.call('process.start', {'name': 'test.repair_wait', 'inputs': {}}, 'start-repair-wait')

            def arrange(tx):
                tx.put('work', 'repair', {'id': 'repair', 'kind': 'task', 'state': 'running', 'assigned': 'r'})
                tx.put('assistant_episodes', 'repair', {'id': 'repair', 'run_id': run['id'], 'state': 'running',
                                                        'responsibility_id': 'r'})
                tx.put('work', 'queued', {'id': 'queued', 'kind': 'task', 'state': 'open', 'assigned': 'r'})

            self.execute(arrange)
            self.assertFalse(self.execute(lambda tx: assistant_maintenance.available(tx, 'r')))
            self.execute(lambda tx: tx.drop('work', 'queued'))
            clock.return_value = signal['deadline']
            self.catch(exclude=first)
            receipt = self.wait_for(lambda tx: tx.rows('assistant_maintenance_receipts'))[0]
            self.assertEqual(self.execute(lambda tx: tx.need('runs', receipt['run_id'])['state']), 'running')
            self.assertEqual(self.execute(lambda tx: tx.need('work', 'repair')['state']), 'running')
            self.assertEqual(self.execute(lambda tx: tx.need('assistant_episodes', 'repair')['state']), 'running')
