"""Physical practice, recall and one-turn speech routing."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import brain
import movement
import performance
import repertoire
from world import World


class Exploration(unittest.TestCase):
    def test_variation_keeps_support_and_preserves_source(self):
        s = dict(repertoire={}, turns=8)
        source = deepcopy(movement.POSES)
        request = dict(action='explore', target='pose', base='tree', name='Sky Reach', seconds=12)
        duration, track, book, name = repertoire.plan(s, request)
        self.assertEqual(name, 'sky_reach')
        self.assertAlmostEqual(duration, 12)
        self.assertEqual(repertoire.plan(s, request), (duration, track, book, name))
        self.assertEqual(movement.POSES, source)
        self.assertEqual(s['repertoire'], {})
        variant = book[name]['frame']
        self.assertEqual(variant.get('support'), source['tree'].get('support'))
        self.assertNotEqual(variant['joints'], source['tree']['joints'])
        for joint, angles in source['tree']['joints'].items():
            if joint.startswith(('Thigh', 'Shin', 'Foot')):
                self.assertEqual(variant['joints'][joint], angles)
        performance.plan_pose(dict(target='custom', joints=variant['joints']))
        s['repertoire'] = json.loads(json.dumps(book))
        replay = repertoire.plan(s, dict(action='practice', target=name))
        self.assertEqual(replay[:2], (duration, track))
        self.assertEqual(replay[2][name]['plays'], 2)
        self.assertEqual(s['repertoire'][name]['plays'], 1)
        self.assertNotIn('frame', repertoire.summary(s)[name])

    def test_refine_a_custom_shape_and_use_it_in_an_explored_routine(self):
        s = {}
        _, _, s['repertoire'], first = repertoire.plan(s, dict(
            action='explore', target='pose', joints={'Head':[2, 0, 3]}))
        _, _, s['repertoire'], second = repertoire.plan(s, dict(
            action='explore', target='pose', base=first, joints={'HandL':[7, 2, 1]}))
        self.assertNotEqual(first, second)
        self.assertEqual(s['repertoire'][second]['frame']['joints'],
                         {'Head':[2, 0, 3], 'HandL':[7, 2, 1]})
        _, track, s['repertoire'], flow = repertoire.plan(s, dict(action='explore', target='routine'))
        steps = s['repertoire'][flow]['steps']
        self.assertIn(steps[0], (first, second))
        self.assertTrue(2 <= len(steps) <= 8)
        self.assertEqual(track, repertoire.plan(s, dict(action='routine', target=flow))[1])
        _, _, revised, name = repertoire.plan(s, dict(action='explore', target='routine', base=flow))
        new_steps = revised[name]['steps']
        self.assertEqual([new_steps[0], new_steps[-1]], [steps[0], steps[-1]])
        self.assertNotEqual(revised[name]['steps'], steps)

    def test_invalid_input_cannot_damage_a_stored_movement(self):
        _, _, book, name = repertoire.plan({}, dict(action='explore', target='pose', base='mountain'))
        saved = deepcopy(book)
        for args in [dict(target='pose', name=name), dict(target='pose', name='tree'),
                     dict(target='pose', name='../not_a_name'), dict(target='pose', base='handstand'),
                     dict(target='pose', joints={'Head':[80, 0, 0]}),
                     dict(target='pose', joints={'Head':[float('nan'), 0, 0]}),
                     dict(target='pose', joints={'HandL':[True, 1, 2]}),
                     dict(target='routine', steps=['tree', 'unknown']),
                     dict(target='routine', steps=['tree']*9), dict(target='routine', steps=['tree']),
                     dict(target='routine', steps=['tree', 'yoga_flow']),
                     dict(target='routine', base='unknown')]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                repertoire.plan(dict(repertoire=book), dict(action='explore', **args))
            self.assertEqual(saved, book)


class MovementCommands(unittest.TestCase):
    def request(self, message):
        return dict(available={**repertoire.choices({}), 'apply':['coral','berry','custom'],
                               'move_object':['brush', 'pillow'], 'remove':[]},
                    last='read', lastOutcome=dict(action='read', ok=True), readThrough=10,
                    objectNames=dict(brush='makeup brush', pillow='blue pillow'),
                    conversation=[dict(id=10, text=message, **{'from':'owner'})])

    def test_practice_from_a_confirmed_request_without_an_extra_inference(self):
        with patch.object(brain, '_complete', side_effect=AssertionError('unexpected inference')):
            for text, action, target in (
                    ('Could you do a tree pose for 8 seconds?', 'practice', 'tree'),
                    ('Show me warrior two', 'practice', 'warrior_ii'),
                    ('Please do a handstand!', 'practice', 'handstand'),
                    ('Do yoga', 'routine', 'yoga_flow'),
                    ('Show me a gymnastics pose', 'practice', movement.GYMNASTICS[0]),
                    ('Perform your gymnastics routine', 'routine', 'gymnastics_flow'),
                    ('Create a new pose called Daybreak', 'explore', 'pose'),
                    ('Make up your own routine', 'explore', 'routine'),
                    ('Please do your own makeup.', 'apply', 'coral'),
                    ('Put on berry makeup', 'apply', 'berry'),
                    ('Remove your makeup', 'remove', ''),
                    ('Move the blue pillow onto the bed', 'move_object', 'pillow')):
                decision = brain.choose({}, self.request(text))
                self.assertEqual((decision['action'], decision['target']), (action, target))
            self.assertEqual(decision['destination'], 'bed')
        self.assertEqual(brain.directed_movement(self.request('Do tree for 8 seconds'))['seconds'], 8)

    def test_named_invention_is_available_to_the_next_request_in_the_same_discipline(self):
        obs = self.request('Invent a new yoga routine and remember it as Morning Light')
        _, track, book, name = repertoire.plan({}, brain.choose({}, obs))
        self.assertEqual(name,'morning_light')
        self.assertTrue(set(book[name]['steps']) <= set(movement.YOGA))
        obs = self.request('Show me Morning Light again')
        obs['available'].update(repertoire.choices(dict(repertoire=book)))
        replay = brain.choose({},obs)
        self.assertEqual(replay['action'],'routine')
        self.assertEqual(track,repertoire.plan(dict(repertoire=book),replay)[1])

    def test_unread_failed_repeated_negated_and_ambiguous_requests_are_not_commands(self):
        for text in ('Do not do a handstand', 'Do a tree pose and send me a picture',
                     'How do you do yoga?', 'Move the pillow to an unknown place'):
            self.assertIsNone(brain.directed_movement(self.request(text)))
        request = self.request('Do a handstand')
        for altered in (dict(unread=True), dict(last='practice handstand'),
                        dict(lastOutcome=dict(action='read', ok=False)), dict(readThrough=9),
                        dict(previousError='Cannot reach the rug'), dict(available={'wait':[]})):
            self.assertIsNone(brain.directed_movement({**request, **altered}))
        request['conversation'][0]['from'] = 'resident'
        self.assertIsNone(brain.directed_movement(request))

    def test_schema_supports_self_directed_compositions_without_owner_text(self):
        obs = self.request('unused')
        obs.update(conversation=[], silk=True, portrait=True)
        obs['available']['pose'] = performance.POSES
        decision = dict(action='explore', target='routine', name='sunrise',
                        steps=['mountain','tree','salute'], text='', intent='Test a new flow')
        with patch.object(brain,'_complete',return_value=decision) as infer:
            self.assertEqual(brain.choose(dict(model='local',slot=False,vision=False,personality=''),obs),decision)
        payload = infer.call_args.args[0]
        props = payload['response_format']['json_schema']['schema']['properties']
        self.assertTrue({'joints','name','base','steps','destination'} <= props.keys())
        self.assertIn('tree',props['steps']['items']['enum'])
        self.assertGreater(repertoire.plan({}, decision)[0], 0)


class PersistentPractice(unittest.TestCase):
    def test_held_phone_read_grips_and_movement_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            room = World(Path(folder)/'room.sqlite', 1, silk=True)
            now = 2
            commands = [
                ('Please do tree pose', 'practice tree'),
                ('Invent a yoga routine called Morning Light', 'explore morning_light'),
                ('Show me Morning Light', 'routine morning_light'),
                ('Move your makeup brush onto the bed', 'move_object brush'),
                ('Do your own makeup', 'apply coral')]
            try:
                for i, (text, result) in enumerate(commands):
                    room.inbox(text,'test-owner-'+str(i),now)
                    for _ in range(5):
                        room.phone(now)
                        obs = room.observe(now)
                        if obs['unread']:
                            self.assertNotIn(text, [m['text'] for m in obs['conversation']])
                        decision = brain.directed_movement(obs) or brain.choose({},obs)
                        uid = room.begin(decision,now)
                        now += room.s['activity']['duration'] + .01
                        room.tick(now)
                        if decision['action'] == 'read':
                            room.phone(now)
                            room.ack(dict(id=uid,ok=True),now)
                        if decision['action'] not in ('walk','pick_up','read'):
                            break
                    self.assertEqual(room.s['last'],result)
                    self.assertFalse(room.s['phoneHeld'])  # Direct chat never makes her pick up the phone.
                    self.assertIsNone(brain.directed_movement(room.observe(now)))
                self.assertEqual(room.s['makeup'],'coral')
                self.assertIn('brush',room.s['objects'])
                self.assertEqual(room.s['repertoire']['morning_light']['plays'],2)
            finally:
                room.db.close()

    def test_commit_only_on_completion_and_replay_after_reopening(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'world.sqlite'
            now = 1
            room = World(path, now, silk=True)
            try:
                for kind, name, details in (
                        ('pose', 'dawn', dict(base='tree', joints=dict(Head=[0, 0, 6]))),
                        ('routine', 'sunrise', dict(steps=['mountain','dawn','salute']))):
                    room.begin(dict(action='explore', target=kind, name=name, **details), now)
                    self.assertNotIn(name, room.s['repertoire'])
                    now += room.s['activity']['duration'] + .01
                    room.tick(now)
                    self.assertIn(name,room.s['repertoire'])
                first = room.s['repertoire']['dawn']['frame']
            finally:
                room.db.close()
            room = World(path, now, silk=True)
            try:
                obs = room.observe(now)
                self.assertIn('sunrise',obs['available']['routine'])
                self.assertIn('dawn',obs['available']['practice'])
                self.assertEqual(room.s['repertoire']['dawn']['frame'],first)
                room.begin(dict(action='routine',target='sunrise'),now)
                now += room.s['activity']['duration'] + .01
                room.tick(now)
                self.assertEqual(room.s['repertoire']['sunrise']['plays'],2)
            finally:
                room.db.close()
