"""Offline continuity checks. No provider, GPU, Android client or live folder."""
import copy
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import brain
import resident_interface
import resident_reset
import resident_turns
import resident_working_memory as wm
from world import World


class Continuity(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.open_room(1)

    def open_room(self,now):
        self.w=World(self.root/'room.sqlite',now,portrait=True)
        self.addCleanup(self.w.db.close)
        self.w.autonomous_resident=True
        self.mind=self.w.s.setdefault('residentMind',{})

    def snapshot(self,now):
        return copy.deepcopy(self.w.observe(now))

    def test_reminder_outlives_interruptions_and_restart_without_selecting_any_action(self):
        initial=self.snapshot(2)
        plan=wm.apply(self.mind,dict(continuityNote='I like quiet afternoons.',
            intention=dict(description='Study the light',continuation='I wonder how the shadows move.')),
            initial,1,'notice',3)
        self.mind['decisions']=[dict(action='wait',id=str(i)) for i in range(32)]
        with self.w.db:self.w.persist()
        self.w.db.close()
        self.open_room(4)
        fresh=self.snapshot(5)
        for depth in brain.RESIDENT_DEPTHS:
            context=brain.resident_context(dict(fresh,thinkingDepth=depth))
            self.assertEqual(context['residentMind']['continuityNote'],'I like quiet afternoons.')
            self.assertIn('I wonder how the shadows move.',str(context['workingMemory']))
        schema=resident_interface.schema({'sit':[],'wait':[]},fresh)
        self.assertEqual(schema['required'],['operation'])
        self.assertTrue({'continuityNote','expectedEffect','requestNotes'} <= schema['properties'].keys())
        self.assertIsNone(wm.apply(self.mind,{'action':'sit'},fresh,2,'free',6))
        wm.apply(self.mind,dict(continuityNote='',intention=dict(id=plan,continuation='')),fresh,3,'revise',7)
        later=brain.resident_context(self.snapshot(8))
        self.assertNotIn('continuityNote',later['residentMind'])
        self.assertNotIn('how the shadows move',str(later['workingMemory']))

    def test_slow_thought_cannot_overwrite_revised_note_or_retire_revised_idea(self):
        plan=wm.apply(self.mind,dict(intention=dict(description='Try something')),self.snapshot(2),1,'a',3)
        obs=self.snapshot(4)
        wm.apply(self.mind,dict(continuityNote='new',intention=dict(id=plan,continuation='changed')),obs,2,'b',5)
        wm.apply(self.mind,dict(continuityNote='late',retireIntentions=[plan]),obs,1,'c',6)
        self.assertEqual(self.mind['continuityNote'],'new')
        self.assertNotIn('retired',wm.get(self.mind)['intentions'][plan])
        self.assertEqual(self.mind['sharedStateHistory'][-1]['value'],'late')

    def test_interrupt_during_motion_retains_live_phase_and_operation(self):
        plan=wm.apply(self.mind,dict(intention=dict(description='Rest')),self.snapshot(2),1,'a',3)
        op=self.w.begin(dict(action='sit',target='',intent='Rest',text=''),4,resident=True)
        wm.link_operation(self.mind,plan,op,'a','sit')
        self.w.inbox('What are you doing?', 'interrupt',4.05)
        view=brain.resident_context(self.snapshot(4.1))
        active=view['ongoingAction']
        self.assertEqual((active['actionId'],active['intentionId'],active['operationAction']),(op,plan,'sit'))
        self.assertLess(active['progress'],1)
        self.assertEqual(view['incomingMessages'][0]['from'],'owner')
        self.w.tick(30)
        self.assertNotIn('ongoingAction',brain.resident_context(self.snapshot(31)))

    def test_two_requests_no_automatic_success_or_resumption(self):
        first=self.w.inbox('Look around.','older-id',2)
        second=self.w.inbox('Find the book.','newer-id',3)
        plan=wm.apply(self.mind,dict(inputInterpretations=[
            dict(messageId=first,kind='request',meaning='Look around'),
            dict(messageId=second,kind='request',meaning='Find book')],
            intention=dict(description='Search the desk',sourceMessageIds=[second])),self.snapshot(4),1,'a',5)
        wm.apply(self.mind,dict(retireIntentions=[plan]),self.snapshot(6),2,'b',7)
        requests=brain.resident_context(self.snapshot(8))['ownerRequests']
        self.assertEqual(requests['current']['ids'],[second])
        self.assertIn('outcome unspecified',requests['current']['planStatus'])
        self.assertEqual(requests['other'][0]['ids'],[first])
        obs=self.snapshot(9)
        def mark(state,snapshot,t):
            wm.apply(self.mind,dict(requestNotes=[dict(messageId=second,state=state,note='My impression')]),
                     snapshot,1,str(t),t)
        mark('resolved',obs,10)
        mark('open',obs,11)
        self.assertEqual(wm.request_view(self.mind,obs)['lastSetAside']['perspective']['state'],'resolved')
        self.assertFalse(wm.get(self.mind)['intentions'][plan]['outcomes'])
        mark('open',self.snapshot(12),13)
        self.assertEqual(wm.request_view(self.mind,obs)['current']['ids'],[second])
        old=self.snapshot(14)
        third=self.w.inbox('I meant the lamp.','clarify-id',15)
        wm.apply(self.mind,dict(inputInterpretations=[dict(messageId=third,kind='correction',
            revisesMessageIds=[second],meaning='Lamp',requestMeaning='Find lamp')]),self.snapshot(16),2,'d',17)
        mark('resolved',old,18)
        revised=wm.request_view(self.mind,self.snapshot(19))
        self.assertEqual(revised['current']['goal'],'Find lamp')
        self.assertNotIn('perspective',revised['current'])

    def test_conversation_reset_does_not_bind_new_message_to_old_plan(self):
        mid=self.w.inbox('Remember the lamp','before-id',2)
        obs=self.snapshot(3)
        resident_turns.apply(self.mind,dict(turnUpdates=[dict(messageId=mid,state='deferred')]),obs)
        plan=wm.apply(self.mind,dict(currentRequest=dict(messageId=mid,request='Study lamp'),
            intention=dict(description='Try different lighting',sourceMessageIds=[mid])),obs,1,'a',4)
        with self.w.db:self.w.persist()
        self.w.db.close()
        resident_reset.clear_history(self.root,['conversation'])
        self.open_room(5)
        self.w.inbox('Hello','after-id',6)
        view=brain.resident_context(self.snapshot(7))
        self.assertEqual(view['roomTurns']['threads'][0]['state'],'unmarked')
        self.assertIsNone(view['ownerRequests']['current'])
        self.assertFalse(wm.get(self.mind)['intentions'][plan].get('sources'))

    def test_intentional_repeat_is_independent_of_clock(self):
        observation=self.snapshot(2)
        send=self.w.resident_correspondence
        message=dict(action='text',text='Echo')
        self.assertTrue(send(message,observation,3,operation='a')['ok'])
        self.assertTrue(send(message,observation,4,operation='race')['ok'])
        self.assertTrue(send(message,self.snapshot(4.1),4.2,operation='follow-up')['ok'])

    def test_retrospective_pass_perceives_but_does_not_answer_message(self):
        mid=self.w.inbox('Are you there?', 'new-question',time.time())
        stop=threading.Event()
        service=SimpleNamespace(world=self.w,data=self.root,brain={},stop=stop,epoch=1,
                                fabric=[],eye_revision=None,display=lambda now:None)
        observations=[]
        def choose(config,metadata,**callbacks):
            bundle=callbacks['refresh']()
            obs=bundle['observation']
            obs['learningPass']=True
            callbacks['on_dispatch'](bundle)
            observations.append(obs)
            if len(observations)==2:stop.set()
            return dict(action='review_experience',target='')
        with patch.object(brain,'resident_parallel_capacity',return_value=1),patch.object(brain,'choose',side_effect=choose):
            worker=threading.Thread(target=brain.loop,args=(service,),daemon=True)
            worker.start()
            try:worker.join(5)
            finally:stop.set();worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.mind['decisions'][0]['result'],'experience reviewed')
        self.assertEqual(observations[1]['incomingMessages'],[])
        self.assertIn(mid,observations[1]['roomTurns']['unlinkedIncomingIds'])
        self.assertEqual(self.w.s['readThrough'],mid)
