import copy
import json
import time
import unittest
from unittest.mock import patch

from biomerte.app import Application
from biomerte.process_config import VALIDATOR, lower_config, validation_graph
from biomerte.store import Fault
from biomerte.xmlprofile import compile_xml
from tests import test_runtime as runtime


REF = {'namespace': 'generic.weather', 'key': 'limits',
       'fields': {'attempts': {'type': 'int', 'min': 1, 'max': 100}}}
GRAPH = {
    'config': {'limits': REF, 'same': {'namespace': REF['namespace'], 'key': REF['key']}},
    'start': 'wait', 'outputs': {'attempts': 'int', 'same': 'obj'},
    'nodes': {'wait': {'type': 'human', 'outputs': {}, 'next': 'end'},
              'end': {'type': 'end', 'result': {'attempts': {'$': 'config.limits.attempts'},
                                                  'same': {'$': 'config.same'}}}}}


class ProcessConfig(unittest.TestCase):
    setUp = runtime.Runtime.setUp
    call = runtime.Runtime.call
    drain = runtime.Runtime.drain

    def enroll(self):
        self.call('cap.define', {'name': 'config.get', 'inputs': {'namespace': 'str', 'key': 'str'},
                                 'outputs': {'result': 'obj'}})
        self.call('cap.offer', {'provider': 'settings', 'resource': 'configuration.site',
                                'contract': 'config.get:1', 'configuration': {'effect_class': 'read'}})

    def start(self, name='configured'):
        return self.call('process.start', {'name': name, 'inputs': {}})['id']

    def get(self, run):
        return self.call('process.get', {'run': run})

    def reply(self, record, state='succeeded'):
        self.drain()
        inbox = lambda: self.call('provider.poll', {'provider': 'settings'})
        for fence in inbox()['fences']:
            self.call('cap.fenced', {'provider': 'settings', 'lease': fence['id'],
                                     'generation': fence['generation']})
        action, = inbox()['actions']
        self.assertEqual(action['inputs'], {'namespace': REF['namespace'], 'key': REF['key']})
        args = {'provider': 'settings', 'operation': action['id'], 'generation': action['generation']}
        self.call('provider.claim', args)
        self.call('provider.result', dict(args, state=state, result={'result': record}))
        return action

    @staticmethod
    def record(value):
        return {'namespace': REF['namespace'], 'key': REF['key'], 'visibility': 'public', 'value': value}

    def test_resolved_once_per_run_and_snapshot_survives_resume(self):
        self.enroll()
        graph = copy.deepcopy(GRAPH)
        self.call('process.publish', {'name': 'configured', 'graph': graph})
        published = self.call('process.definition', {'name': 'configured'})
        self.assertEqual(published['graph'], lower_config(graph))
        self.assertEqual(self.call('process.definition', {'name': VALIDATOR})['graph'], validation_graph())
        self.assertEqual(published['id'], self.call('process.publish', {
            'name': 'configured', 'graph': published['graph']})['rev'])
        one = self.start()
        first = self.reply(self.record({'attempts': 5}))
        self.a = Application(self.home)  # A provider receipt exists, token has not consumed it yet.
        self.drain()
        waiting = self.get(one)['tokens'][0]
        self.assertEqual(waiting['at'], 'wait')
        self.assertEqual(waiting['vars']['config']['limits'], {'attempts': 5})
        self.assertNotIn('error', waiting['vars'])
        self.assertEqual(self.call('cap.lease', {'lease': first['lease']})['state'], 'released')
        two = self.start()
        second = self.reply(self.record({'attempts': 2}))
        self.assertNotEqual(first['id'], second['id'])
        self.drain()
        self.a = Application(self.home)
        for run, count in ((one, 5), (two, 2)):
            self.call('process.answer', {'wait': self.get(run)['tokens'][0]['wait'], 'answer': {}})
            self.drain()
            done = self.get(run)
            self.assertEqual(done['result'], {'attempts': count, 'same': {'attempts': count}})
            self.assertEqual(len(done['trace']), 1)

    def test_unavailable_transport_retries_without_holding_lease(self):
        self.enroll()
        self.call('process.publish', {'name': 'configured', 'graph': GRAPH})
        run = self.start()
        for offset, record, state in ((0, {'error': 'service_unavailable'}, 'succeeded'),
                                      (40, {'reason': 'provider stopped'}, 'failed')):
            with patch('time.time', return_value=time.time() + offset):
                action = self.reply(record, state)
                self.drain()
                token = self.get(run)['tokens'][0]
                self.assertIn('deadline', token)
                self.assertEqual(self.call('cap.lease', {'lease': action['lease']})['state'], 'released')
        with patch('time.time', return_value=time.time() + 90):
            self.reply(self.record({'attempts': 2}))
            self.drain()
            self.assertEqual(self.get(run)['tokens'][0]['at'], 'wait')

    def test_invalid_or_hidden_configuration_stops_before_business_work(self):
        self.enroll()
        self.call('process.publish', {'name': 'configured', 'graph': GRAPH})
        for record in ({'error': 'not_found'}, self.record({'attempts': True}), self.record({'attempts': 2.5}),
                       self.record({'attempts': 0}), self.record({'attempts': 101}), self.record({}),
                       dict(self.record({'attempts': 5}), visibility='protected'),
                       dict(self.record({'attempts': 5}), namespace='different'),
                       {'key': REF['key'], 'namespace': REF['namespace'], 'visibility': 'public'}):
            with self.subTest(record=record):
                run = self.start()
                self.reply(record)
                self.drain()
                outcome = self.get(run)
                self.assertEqual(outcome['state'], 'failed')
                self.assertIn('generic.weather/limits', outcome['result']['error'])

    def test_bpmn_entry_and_timer_compile_and_run(self):
        ref = json.dumps({'delay': {'namespace': REF['namespace'], 'key': REF['key'], 'type': 'int', 'min': 0}})
        xml = """<process id="p" xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"
            xmlns:x="urn:biomerte:v1" x:config='%s' x:outputs='{"delay":"int"}'>
          <startEvent id="_config_get_0"/><sequenceFlow id="f1" sourceRef="_config_get_0" targetRef="timer"/>
          <intermediateCatchEvent id="timer"><timerEventDefinition>
            <timeDuration x:seconds='{"$":"config.delay"}'/>
          </timerEventDefinition></intermediateCatchEvent><sequenceFlow id="f2" sourceRef="timer" targetRef="end"/>
          <endEvent id="end" x:result='{"delay":{"$":"config.delay"}}'/>
        </process>""" % ref
        self.enroll()
        compiled = compile_xml(xml)
        self.assertEqual(compiled['nodes']['timer']['seconds'], {'$': 'config.delay'})
        self.assertNotEqual(compiled['start'], '_config_get_0')
        self.call('bpmn.import', {'name': 'p', 'xml': xml})
        self.assertEqual(self.call('process.definition', {'name': 'p'})['graph'], compiled)
        run = self.start('p')
        self.reply(self.record(0))
        self.drain()
        self.assertEqual(self.get(run)['result'], {'delay': 0})
        with self.assertRaises(Fault):
            compile_xml(xml.replace('/>\n          </timerEventDefinition>', '>PT1S</timeDuration>\n          </timerEventDefinition>'))

    def test_invalid_dynamic_duration_fails_only_its_run(self):
        for node_id, timer in (('delay', {'type': 'timer'}),
                               ('signal', {'type': 'signal', 'topics': ['ready']})):
            graph = {'inputs': {'seconds': 'any'}, 'start': node_id, 'nodes': {
                node_id: dict(timer, next='end', seconds={'$': 'input.seconds'}), 'end': {'type': 'end'}}}
            self.call('process.publish', {'name': node_id, 'graph': graph})
            for seconds in (True, 10**500, -1, 'one'):
                with self.subTest(node_id=node_id, seconds=seconds):
                    run = self.call('process.start', {'name': node_id, 'inputs': {'seconds': seconds}})['id']
                    self.drain()
                    self.assertEqual(self.get(run)['state'], 'failed')
            run = self.call('process.start', {'name': node_id, 'inputs': {'seconds': 0}})['id']
            self.drain()
            self.assertEqual(self.get(run)['state'], 'completed')

    def test_validation_legacy_compatibility_and_reserved_variables(self):
        original = {k: v for k, v in GRAPH.items() if k != 'config'}
        self.assertIs(lower_config(original), original)
        for spec in ({}, {'alias.with.dot': REF}, {'alias': dict(REF, namespace='bad/name')},
                     {'alias': dict(REF, fields={'attempts': {'type': 'int', 'min': True}})},
                     {'alias': dict(REF, fields={'attempts': {'type': 'int', 'min': 3, 'max': 1}})}):
            with self.subTest(spec=spec), self.assertRaises(Fault):
                lower_config(dict(original, config=spec))
        with self.assertRaises(Fault):
            lower_config(dict(GRAPH, nodes={'x': {'type': 'set', 'values': {'config': {}}, 'next': 'x'}}))
        with self.assertRaises(Fault):
            self.call('process.publish', {'name': VALIDATOR, 'graph': {'start': 'x', 'nodes': {'x': {'type':'end'}}}})
