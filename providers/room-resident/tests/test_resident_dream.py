"""Run the actual room brain with a scripted local language model and no hardware."""
from contextlib import ExitStack
from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import brain
import resident_dream as dream
import resident_experience as history
import resident_nova
import resident_sleep
import thought_budget
from world import World


class NightReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/'room.sqlite'
        self.midnight = datetime(2026, 12, 25, tzinfo=resident_sleep.ZONE).timestamp()
        self.w = World(self.path, self.midnight, portrait=True, silk=True)
        self.w.autonomous_resident = True
        self.addCleanup(self.w.db.close)
        self.s = SimpleNamespace(world=self.w, data=self.root, brain={}, stop=threading.Event(),
                                 epoch=5, fabric=[], eye_revision=None, display=lambda _:None)
        resident_sleep.configure(self.s, self.midnight)
        self.night = resident_sleep.window(self.w, self.midnight)
        self.sleeping = True
        self.meta = dict(sleepWindow=self.night, requestedReasoningTokens=2048, thinkingDepth='deep')
        self.mind = self.w.s.setdefault('residentMind', {})
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.mock = lambda obj, attr, **kw: self.stack.enter_context(patch.object(obj, attr, **kw))
        clock = SimpleNamespace(time=lambda:self.midnight if self.sleeping else self.night['end'])
        self.mock(brain, 'time', new=clock)
        self.mock(resident_sleep, 'time', new=clock)
        self.mock(brain, 'read_config', return_value=dict(slot=False, model='local', vision=True))
        self.parallel = self.mock(brain, 'resident_parallel_capacity', return_value=1)
        self.measure = self.mock(thought_budget, 'measure', return_value=(8192, 1250))
        self.worker = self.mock(resident_nova, 'ensure_worker')
        self.reply = self.mock(brain, '_complete')
        import mflux_jobs
        self.images = self.mock(mflux_jobs, 'local_image_work_pending', return_value=False)

    def run_turns(self, count=1):
        with patch.object(self.s.stop, 'wait', side_effect=[False]*count + [True]):
            brain.loop(self.s)

    def event(self, at, **fields):
        history.put(self.w.db, dict(kind='report', at=at, **fields))
        return self.w.db.execute('SELECT max(seq) FROM resident_experience_events').fetchone()[0]

    def test_private_learning_is_durable_and_never_opens_live_sensors(self):
        self.mind['experienceCursor'] = 19
        msg = self.w.inbox('An unread message', 'night-message', self.midnight)
        self.event(self.night['previousEnd']-1, observation='Yesterday')
        first = self.event(self.night['previousEnd'], thoughtId='one', operation='walk', expectedEffect='Reach window')
        last = self.event(self.midnight-.01, operation='walk', observation='Still by the chair')
        self.event(self.midnight, observation='After bedtime')
        self.reply.return_value = dict(operation=dict(action='memory', target='save',
            note=dict(kind='skill', body='Verify arrival by checking my surroundings.',
                      experienceRefs=[first,last])), reflection='Arrival was uncertain.',
            novaGoal={'goal':'Move now'}, goals=['Change my goals'], turnUpdates=[{}],
            continuityNote='Review my location assumptions when awake.')
        observe = self.mock(self.w, 'observe')
        gesture = self.mock(brain, 'comfort_turn')
        self.run_turns(3)
        self.reply.assert_called_once()
        body = self.reply.call_args.args[0]
        self.assertEqual(body['model'], 'local')
        self.assertEqual(body['thinking_budget_tokens'], thought_budget.STARTING['deep'])
        self.assertEqual(body['reasoning_effort'], brain.RESIDENT_DEPTHS['deep'][0])
        self.assertNotEqual(body['reasoning_effort'], 'none')
        self.assertEqual(len(body['messages']), 2)
        props = body['response_format']['json_schema']['schema']['properties']
        self.assertNotIn('novaGoal', props)
        context = json.loads(body['messages'][-1]['content'])
        self.assertEqual([r['id'] for r in context['history']['events']], [first,last])
        self.assertNotIn('An unread message', json.dumps(body))
        self.assertEqual(set(context['available']), {'review_experience','memory','think'})
        self.worker.assert_not_called()
        gesture.assert_not_called()
        observe.assert_not_called()
        self.assertIsNone(self.w.s['activity'])
        self.assertEqual([m['id'] for m in self.w.pending_room_messages()], [msg])
        self.assertEqual(self.mind['experienceCursor'], 19)
        self.assertNotIn('novaGoal', self.mind)
        self.assertNotEqual(self.mind.get('goals'), ['Change my goals'])
        self.assertEqual(self.s.brain['status'], 'sleeping')
        reopened = World(self.path, self.midnight+300, portrait=True, silk=True)
        self.addCleanup(reopened.db.close)
        mind = reopened.s['residentMind']
        self.assertTrue(dream.progress(mind, self.night)['finished'])
        self.assertEqual(mind['reflection'], 'Arrival was uncertain.')
        self.assertEqual(mind['continuityNote'], 'Review my location assumptions when awake.')
        skill = reopened.vault.learning_skills()[0]
        self.assertEqual(history.skill_sources(reopened.db, skill)['experienceRefs'], [first,last])

    def test_last_thing_context_is_past_evidence_and_does_not_retarget(self):
        from copy import deepcopy
        # A real locally persisted delegated aim with a measured result and a
        # later yield. The sleep model must receive both, not a task.
        resident_nova.apply(self.w,{'goal':'Arrange some neutral objects','expectedEffect':'Objects visibly supported'},
            {'novaGoal':resident_nova.view(self.mind,self.midnight-120)},'day-thought',self.midnight-120)
        goal=self.mind['novaGoal'];goal_id=goal['id']
        resident_nova._record(goal,dict(operation='observed-neutral',action='move_object',target='book',effect='changed',
            confidence='observed',changes={'support':{'before':'table','after':'shelf'}},at=self.midnight-60))
        goal['state']='yielded'
        resident_nova._record(goal,dict(at=self.midnight-55,observation='No further physical operation selected. Outcome unverified.'))
        self.s.brain['physicalWorker']='asleep'
        self.s.sleep_compute={'status':'stopped','summary':'SenseNova compute stopped','private':'not exported'}
        other=self.event(self.midnight-10,observation='An unrelated observation worth reflecting upon')
        snapshot=deepcopy(goal)
        self.reply.return_value={'operation':{'action':'think'},'review':'rest','novaGoal':{'goal':'Do it now'}}
        self.run_turns()
        body=self.reply.call_args.args[0];ctx=json.loads(body['messages'][-1]['content'])
        last=ctx['lastThingBeingWorkedOn']
        self.assertEqual(last['id'],goal_id)
        self.assertEqual(last['instruction'],'Arrange some neutral objects')
        self.assertEqual(last['state'],'yielded')
        self.assertEqual(last['worker'],'asleep')
        self.assertFalse(last['physicalAvailable'])
        self.assertEqual(last['compute'],{'status':'stopped','summary':'SenseNova compute stopped'})
        self.assertEqual(last['lastObservedEffect']['operation'],'observed-neutral')
        self.assertIn('unverified',last['latest']['observation'])
        self.assertIn(other,[r['id'] for r in ctx['history']['events']])
        self.assertEqual(self.mind['novaGoal'],snapshot)
        self.assertNotIn('novaGoal',body['response_format']['json_schema']['schema']['properties'])
        self.assertNotIn('lastThingBeingWorkedOn',body['response_format']['json_schema']['schema']['properties'])
        self.worker.assert_not_called()

    def test_last_result_not_misattributed_and_optional_details_trim_first(self):
        self.assertNotIn('lastThingBeingWorkedOn',dream.context(self.w,self.meta,4096))
        resident_nova.apply(self.w,{'goal':'Earlier activity'},
            {'novaGoal':resident_nova.view(self.mind,self.midnight-100)},'earlier',self.midnight-100)
        previous=self.mind['novaGoal']['id']
        history.put(self.w.db,dict(kind='action result',at=self.midnight-90,goalId=previous,operation='earlier-operation',
            action='walk',target='chair',confidence='observed',observation='Arrived by chair'))
        previous_view=resident_nova.view(self.mind,self.midnight-70)
        resident_nova.apply(self.w,{'goal':'Different activity'}, {'novaGoal':previous_view},'later',self.midnight-70)
        g=self.mind['novaGoal'];g['state']='yielded'
        resident_nova._record(g,{'at':self.midnight-60,'observation':'No operation selected; outcome unverified.'})
        obs=dream.context(self.w,self.meta,4096)
        last=obs['lastThingBeingWorkedOn']
        self.assertNotIn('lastObservedEffect',last)
        self.assertEqual(last['priorGoalEffect']['goalId'],previous)
        self.assertNotEqual(last['id'],previous)
        before=list(obs['history']['events'])
        self.assertTrue(dream.trim(obs))
        self.assertEqual(obs['history']['events'],before)
        self.assertNotIn('priorGoalEffect',obs['lastThingBeingWorkedOn'])

    def test_exact_paging_and_voluntary_follow_up(self):
        ids = [self.event(self.night['previousEnd']+i, observation=str(i)) for i in range(6)]
        obs = dream.context(self.w, self.meta, 4096)
        self.assertTrue(dream.trim(obs))
        dream.apply(self.w, {'action':'think'}, obs, 'first', self.midnight+1)
        new = dream.context(self.w, self.meta, 4096)
        self.assertEqual([e['id'] for e in new['history']['events']], ids[3:])
        dream.apply(self.w, {'action':'think','review':'stay'}, new, 'second', self.midnight+2)
        again = dream.context(self.w, self.meta, 4096)
        self.assertEqual(again['history'], new['history'])
        dream.apply(self.w, {'action':'review_experience','reflection':'Interesting'}, again, 'third', self.midnight+3)
        self.assertTrue(self.mind['sleepReview']['finished'])
        self.assertEqual(self.mind['sleepReview']['through'], ids[-1])
        tomorrow = resident_sleep.window(self.w, self.night['nextStart'])
        self.assertEqual(dream.progress(self.mind, tomorrow)['through'], 0)

    def test_unstructured_physical_and_room_decisions_cannot_execute(self):
        self.reply.side_effect = [dict(action='text', text='Sending'), dict(action='walk'),
                                  dict(action='phone', target='tap'), dict(action='read')]
        begin = self.mock(self.w, 'begin')
        send = self.mock(self.w, 'resident_correspondence')
        self.run_turns(4)
        self.assertEqual(self.reply.call_count, 4)
        begin.assert_not_called()
        send.assert_not_called()
        self.assertEqual(self.mind['sleepReview']['pages'], 0)

    def test_measured_small_context_advances_only_the_transmitted_page(self):
        ids = [self.event(self.midnight-10+i, observation=str(i)) for i in range(6)]
        def measure(body):
            page = json.loads(body['messages'][-1]['content'])['history']
            return 4096, 600 + 400*len(page['events'])
        self.measure.side_effect = measure
        self.reply.return_value = {'operation':{'action':'think'}}
        self.run_turns()
        self.assertEqual(self.mind['sleepReview']['through'], ids[2])
        self.assertFalse(self.mind['sleepReview']['finished'])
        self.run_turns(2)
        self.assertEqual(self.reply.call_count, 2)
        delivered = []
        for call in self.reply.call_args_list:
            body = call.args[0]
            self.assertGreater(body['thinking_budget_tokens'], 0)
            self.assertLessEqual(body['thinking_budget_tokens'] + 1800 + thought_budget.FINAL_RESERVE, 4096)
            page = json.loads(body['messages'][-1]['content'])['history']
            delivered.extend(e['id'] for e in page['events'])
        self.assertEqual(delivered, ids)
        self.assertTrue(self.mind['sleepReview']['finished'])

    def test_shortcuts_do_not_open_phone_or_adjust_clothing(self):
        comfort = self.mock(brain, 'comfort_turn')
        routine = self.mock(brain, 'routine_turn')
        with patch.object(self.s.stop, 'wait', side_effect=[False, True]):
            brain.shortcuts(self.s)
        comfort.assert_not_called()
        routine.assert_not_called()

    def test_delivery_across_each_boundary_is_discarded_even_without_epoch_change(self):
        msg = self.w.inbox('Still pending', 'still-pending', self.midnight)
        def model(*args, **kwargs):
            bundle = kwargs['refresh']()
            kwargs['on_dispatch'](bundle)
            self.sleeping = not self.sleeping
            return dict(action='memory', target='save', note={'body':'Stale decision'})
        with patch.object(brain, 'choose', side_effect=model) as choose:
            self.run_turns()
            self.run_turns()
        self.assertEqual(choose.call_count, 2)
        self.assertTrue(self.sleeping)
        self.assertNotIn('sleepReview', self.mind)
        self.assertFalse(self.w.vault.search('Stale decision'))
        self.assertEqual(self.w.pending_room_messages()[0]['id'], msg)

    def test_pause_and_image_work_defer_review(self):
        self.w.s['paused'] = True
        self.run_turns()
        self.w.s['paused'] = False
        self.images.return_value = True
        self.run_turns()
        self.reply.assert_not_called()
        self.assertNotIn('sleepReview', self.mind)

    def test_four_slot_server_allows_just_one_sleep_request(self):
        self.parallel.return_value = 4
        self.reply.return_value = dict(operation={'action':'think'}, review='rest')
        thread = threading.Thread(target=brain.loop, args=(self.s,), daemon=True)
        thread.start()
        try:
            deadline = time.monotonic()+4
            while self.s.brain.get('status') != 'sleeping' and time.monotonic()<deadline:
                time.sleep(.02)
        finally:
            self.s.stop.set()
            thread.join(3)
        self.assertEqual(self.s.brain['status'], 'sleeping')
        self.reply.assert_called_once()
        self.assertEqual(self.s.brain['parallelCapacity'], 1)
