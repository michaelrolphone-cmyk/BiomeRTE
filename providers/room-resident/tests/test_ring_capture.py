"""Offline resident decisions, motion stream, and shutter on the single handset."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import brain
import camera_roll
import server
from world import World


class RingCapture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 100.
        self.w = World(Path(tmp.name)/'world.sqlite', self.now, portrait=True, silk=True)
        self.addCleanup(self.w.db.close)

    def run_action(self, action, target, **args):
        self.w.begin(dict(action=action, target=target, **args), self.now)
        self.now += self.w.s['activity']['duration'] + .01
        self.w.tick(self.now)
        self.assertTrue(self.w.s['lastOutcome']['ok'])

    def test_controls_flow_from_inference_to_physical_state(self):
        move = dict(action='ring_light', target='move', support='vanity', height=15,
                    pan=30, tilt=13, brightness=30, kelvin=3000, on=True,
                    intent='Light my face', text='')
        with patch.object(brain, '_complete', return_value=move) as model:
            decision = brain.choose(dict(model='local', slot=False, vision=False, personality=''),
                                    self.w.observe(self.now))
        request = model.call_args.args[0]
        fields = request['response_format']['json_schema']['schema']['properties']
        self.assertIn('ring_light', fields['action']['enum'])
        self.assertIn('vanity', fields['support']['enum'])
        self.assertEqual(fields['height']['maximum'], 84)
        self.assertIn('ringLight', json.loads(request['messages'][1]['content']))
        self.run_action(**decision)
        light = self.w.s['ringLight']
        for key in ('support', 'height', 'tilt', 'pan', 'brightness', 'kelvin', 'on'):
            self.assertEqual(light[key], move[key])
        self.w.begin(dict(action='ring_light', target='move', support='floor'), self.now)
        last = self.w.s['activity']['phases'][-1]['motion']
        with patch.object(server.time, 'time', return_value=last['start'] + .5*last['duration']):
            motion = server.live_motion(self.w.s)
        self.assertEqual(motion['grip']['id'], 'ring_light')
        self.assertGreater(motion['ringLight']['baseY'], .78)
        self.assertNotIn('intent', motion)
        self.assertNotIn('conversation', motion)

    def test_notification_retrieves_phone_before_read(self):
        self.run_action('ring_light', 'mount')
        self.w.inbox('Incoming', 'nonce-test', self.now)
        self.w.phone(self.now)
        decision = brain.choose({}, self.w.observe(self.now))
        self.assertEqual((decision['action'], decision['target']), ('ring_light', 'unmount'))
        svc = SimpleNamespace(world=self.w, epoch=0, cycle=Mock(), brain={})
        brain.routine_turn(svc, self.now)
        step = self.w.s['activity']['phases'][-1]['motion']
        with patch.object(server.time, 'time', return_value=step['start']+.5*step['duration']):
            self.assertAlmostEqual(server.live_motion(self.w.s)['ringPhoneMix'], .5)
        self.now += self.w.s['activity']['duration'] + .01
        self.w.tick(self.now)
        self.assertTrue(self.w.s['phoneHeld'])
        self.assertFalse(self.w.s['ringLight']['mounted'])
        self.assertEqual(self.w.s['readThrough'], 0)
        self.w.phone(self.now)
        brain.routine_turn(svc, self.now)
        self.assertEqual(self.w.s['activity']['action'], 'read')

    def test_front_preview_and_recorded_shutter_survive_teardown(self):
        self.run_action('ring_light', 'mount', on=True, kelvin=3200, height=46)
        self.run_action('walk', 'rug')
        self.w.phone(self.now)
        self.w.frame_seen = self.now
        self.w.begin(dict(action='photo', target='front'), self.now)
        action = self.w.s['activity']
        self.now += action['duration'] + .01
        with patch.object(server.time, 'time', return_value=self.now):
            self.assertEqual(server.live_motion(self.w.s)['lens'], 'front')
        state = self.w.snapshot(self.now)
        recipe = camera_roll.exposure(state, action, None, [])
        self.assertTrue(recipe['state']['ringLight']['mounted'])
        self.assertFalse(recipe['state']['phoneHeld'])
        self.w.s['ringLight'].update(mounted=False, height=0)
        self.assertEqual(recipe['state']['ringLight']['height'], 46)
        self.assertNotIn('phoneTask', recipe['state'])
