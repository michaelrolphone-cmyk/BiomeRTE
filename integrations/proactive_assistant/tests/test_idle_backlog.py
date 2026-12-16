import time
import unittest
from unittest.mock import patch

import test_delivery as delivery
from biomerte import assistant_support as assistant
from biomerte.app import Application
from biomerte.xmlprofile import compile_xml


class IdleBacklog(unittest.TestCase):
    setUp = delivery.Delivery.setUp
    tearDown = delivery.Delivery.tearDown
    execute = delivery.Delivery.execute
    frame = delivery.Delivery.frame
    install = delivery.Delivery.install
    r = delivery.Delivery.r

    def start_worker(self):
        self.install()
        self.r()
        self.execute(lambda tx: assistant.admit(tx, self.ctx, tx.need('assistant_responsibilities', 'r'), 'initial'))

    def wait_for(self, predicate):
        for _ in range(220):
            value = self.execute(predicate)
            if value:
                return value
            self.app.tick('site')
            if hasattr(self, 'config_fixture'):
                self.config_fixture.serve(self.app)
        self.fail('Worker did not reach expected BPMN state')

    def catch(self, exclude=None):
        return self.wait_for(lambda tx: next((
            (r['id'], t['signal']) for r in tx.matching('runs', states=('running',))
            if r['name']=='assistant.idle_wait' and r['id'] != exclude
            for t in r['tokens'] if 'signal' in t), None))

    def inputs(self):
        return self.execute(lambda tx: tx.rows('assistant_cycle_inputs'))

    def test_hourly_check_rearms_across_restart_without_model_work(self):
        now = time.time()
        with patch('time.time', return_value=now) as clock:
            self.start_worker()
            first_id, first = self.catch()
            self.assertEqual(first['deadline'], now + 3600)
            self.assertFalse(self.execute(lambda tx: tx.rows('assistant_wake_outbox')))
            self.app = Application(self.tmp.name)
            self.tx = self.app.stores['site']
            clock.return_value = now + 3599
            self.app.tick('site')
            self.assertEqual(len(self.inputs()), 1)
            clock.return_value += 1
            second_id, second = self.catch(exclude=first_id)
            self.assertEqual(second['deadline'], now + 7200)
            self.assertEqual(len(self.inputs()), 2)
            self.assertFalse(self.execute(lambda tx: tx.rows('assistant_background')))
            clock.return_value += 3600
            self.catch(exclude=second_id)
            self.assertEqual(len(self.inputs()), 3)
            self.assertEqual({a['contract'] for a in self.execute(lambda tx: tx.rows('actions'))}, {'config.get:1'})

    def test_updated_interval_is_used_by_next_wait_after_restart(self):
        now = time.time()
        with patch('time.time', return_value=now) as clock:
            self.start_worker()
            setting = ('assistant.idle_wait', 'backlog_check_seconds')
            self.config_fixture.records[setting] = 41
            first_id, first = self.catch()
            self.assertEqual(first['deadline'], now + 41)
            self.config_fixture.records[setting] = 73
            self.app = Application(self.tmp.name)
            self.tx = self.app.stores['site']
            clock.return_value += 40
            self.app.tick('site')
            self.assertEqual(len(self.inputs()), 1)
            clock.return_value += 1
            _, second = self.catch(exclude=first_id)
            self.assertEqual(second['deadline'], now + 41 + 73)
            self.assertEqual(len(self.inputs()), 2)

    def test_event_before_catch_is_armed_wakes_once(self):
        self.start_worker()
        self.wait_for(lambda tx: tx.rows('assistant_finalizations'))
        self.execute(lambda tx: tx.emit('work.created', {'id':'task'}))
        self.wait_for(lambda tx: len(tx.rows('assistant_cycle_inputs')) == 2)
        self.catch()
        self.assertEqual(len(self.inputs()), 2)
        self.assertIn(':signal', next(f['trigger_id'] for f in self.inputs() if f['trigger_id'] != 'initial'))

    def test_expired_wait_cannot_resume_paused_worker(self):
        self.start_worker()
        wait_id, wait = self.catch()
        self.app.call('assistant.control', {'id':'r','command':'pause','command_id':'pause'}, 'pause')
        with patch('time.time', return_value=wait['deadline']+1):
            self.wait_for(lambda tx: tx.need('runs', wait_id)['state'] == 'completed')
        self.assertEqual(len(self.inputs()), 1)
        self.app.call('assistant.control', {'id':'r','command':'resume','command_id':'resume'}, 'resume')
        self.catch(exclude=wait_id)
        self.assertEqual(len(self.inputs()), 2)

    def test_unrelated_workflow_chooses_its_own_signal_and_interval(self):
        graph = compile_xml('''<process xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"
            xmlns:b="urn:biomerte:v1" id="other" b:outputs='{"reason":"str"}'>
            <startEvent id="start"/><intermediateCatchEvent id="wait" b:save="result">
            <signalEventDefinition b:topics='["reading.ready"]'/>
            <timerEventDefinition><timeDuration>PT2M</timeDuration></timerEventDefinition>
            </intermediateCatchEvent><endEvent id="done" b:result='{"reason":{"$":"result.reason"}}'/>
            <sequenceFlow id="one" sourceRef="start" targetRef="wait"/>
            <sequenceFlow id="two" sourceRef="wait" targetRef="done"/></process>''')
        self.app.call('process.publish', {'name':'other','graph':graph}, 'publish-other')
        now = time.time()
        with patch('time.time', return_value=now):
            run = self.app.call('process.start', {'name':'other','inputs':{}}, 'other')
            at = lambda tx: tx.need('runs',run['id'])
            wait = self.wait_for(lambda tx: at(tx)['tokens'][0].get('signal'))
            self.assertEqual(wait['deadline'], now+120)
            self.execute(lambda tx: tx.emit('work.created', {}))
            self.app.tick('site')
            self.assertEqual(self.execute(at)['state'], 'running')
            self.execute(lambda tx: tx.emit('reading.ready', {}))
            self.wait_for(lambda tx: at(tx)['state']=='completed')
            self.assertEqual(self.execute(at)['result'], {'reason':'signal'})


if __name__ == '__main__':
    unittest.main()
