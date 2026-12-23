import json,tempfile,unittest,time,threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
import brain,world,purpose,resident_working_memory as wm

class WorkingMemory(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=world.World(Path(self.tmp.name)/'room.sqlite',10,portrait=True,silk=True)
        self.addCleanup(self.w.db.close);self.w.autonomous_resident=True
        self.cfg=dict(model='local',slot=False,vision=False,personality='Fictional resident.')

    def test_fresh_dialogue_and_request_not_manually_set(self):
        w=self.w
        hello=w.inbox('Hello, how are you?','test-msg-hello',10)
        o=w.observe(11);self.assertIsNone(brain.resident_context(o)['ownerRequests']['current'])
        with patch.object(brain,'_complete',return_value={'operation':{'action':'wait'},'inputInterpretations':[{'messageId':hello,'kind':'question','meaning':'A greeting and question.'}]}):
            reply=brain.resident_choose(self.cfg,o)
        w.acknowledge_room_observation(o['incomingMessages'])
        wm.apply(w.s.setdefault('residentMind',{}),reply,o,1,'one',11)
        self.assertIsNone(brain.resident_context(w.observe(12))['ownerRequests']['current'])
        req=w.inbox('Please sit down.','test-msg-request',12)
        o=w.observe(13);self.assertIsNone(brain.resident_context(o)['ownerRequests']['current'])
        with patch.object(brain,'_complete',return_value={'operation':{'action':'sit'},'inputInterpretations':[{'messageId':req,'kind':'request','meaning':'Sit down.'}],'intention':{'description':'Sit down to rest','sourceMessageIds':[req]}}):
            decision=brain.resident_choose(self.cfg,o)
        w.acknowledge_room_observation(o['incomingMessages'])
        mind=w.s['residentMind'];ident=wm.apply(mind,decision,o,1,'two',13)
        self.assertEqual(brain.resident_context(w.observe(14))['ownerRequests']['current']['ids'],[req])
        self.assertEqual(wm.view(mind,1)['ownIntention']['description'],'Sit down to rest')
        self.assertEqual(wm.view(mind,2)['ownIntention'],None)
        op=w.begin(decision,14,resident=True);wm.link_operation(mind,ident,op,'two','sit')
        w.tick(100);self.assertEqual(w.s['posture'],'sitting');self.assertTrue(w.s['lastOutcome']['ok'])
        result=wm.view(mind,1)['ownIntention']['outcomes'][-1]
        self.assertEqual(result['operation'],op);self.assertEqual(result['confidence'],'observed')
        with w.db:w.persist()
        w2=world.World(Path(self.tmp.name)/'room.sqlite',101,portrait=True,silk=True)
        try:
            self.assertEqual(wm.view(w2.s['residentMind'],1)['ownIntention']['id'],ident)
            self.assertEqual(wm.view(w2.s['residentMind'],1)['ownIntention']['outcomes'][-1]['operation'],op)
        finally:w2.db.close()

    def test_no_interpretation_does_not_block_action_or_lose_event(self):
        w=self.w;mid=w.inbox('Please sit down.','uninterpreted-1',10);o=w.observe(11)
        d={'action':'sit','target':'','inputInterpretations':[{'messageId':mid+100,'kind':'request','meaning':'Invented'}]}
        mind=w.s.setdefault('residentMind',{});self.assertIsNone(wm.apply(mind,d,o,1,'ignored',11))
        w.acknowledge_room_observation(o['incomingMessages'])
        later=w.observe(12);c=brain.resident_context(later)
        self.assertIsNone(c['ownerRequests']['current']);self.assertIn(mid,c['ownerRequests']['uninterpretedIds'])
        self.assertIn(mid,[m['id'] for m in c['inputEvents']])
        w.begin(d,12,resident=True);w.tick(40)
        self.assertEqual(w.s['posture'],'sitting')

    def test_independent_intentions_revision_retirement_and_outcomes(self):
        mind={};o={'incomingMessages':[{'id':1,'from':'owner','text':'Try resting.','time':10}]}
        a=wm.apply(mind,{'intention':{'description':'Rest','sourceMessageIds':[1]}},o,1,'a',10)
        b=wm.apply(mind,{'intention':{'description':'Explore the room'}},o,2,'b',10)
        self.assertNotEqual(a,b)
        self.assertEqual(wm.apply(mind,{},o,1,'c',11),a)
        self.assertEqual(wm.apply(mind,{'intention':{'description':'Rest by sitting'}},o,1,'d',12),a)
        self.assertEqual(wm.view(mind,2)['ownIntention']['id'],b)
        wm.link_operation(mind,a,'op','d','sit')
        event={'kind':'action result','operation':'op','action':'sit','confidence':'observed failure','observation':'busy','at':13}
        wm.record_outcome(mind,event)
        self.assertEqual(wm.view(mind,1)['ownIntention']['outcomes'][0]['observation'],'busy')
        self.assertEqual(wm.view(mind,2)['ownIntention']['outcomes'],[])
        self.assertIsNone(wm.apply(mind,{'retireIntentions':[a]},o,1,'e',14))
        self.assertEqual(wm.view(mind,2)['ownIntention']['id'],b)

    def test_real_loop_persists_model_input_interpretation_before_action(self):
        w=self.w;mid=w.inbox('Please sit down.','real-loop-request',time.time())
        stop=threading.Event();service=SimpleNamespace(world=w,data=Path(self.tmp.name),
            cycle=Mock(),brain={},stop=stop,epoch=1,fabric=[],eye_revision=None,
            display=lambda now:None)
        # An old controller token may refer to a different completed action.
        # The autonomous loop must use the actual world and never consult it.
        service.cycle.ready.side_effect=RuntimeError('Resident effect does not match the pending action')
        service.cycle.record.side_effect=RuntimeError('Resident effect does not match the pending action')
        calls=[]
        def model(config,observation,**kwargs):
            calls.append(observation)
            if len(calls)>1:stop.set();return {'action':'wait','target':''}
            return {'action':'sit','target':'','intent':'Sit to rest',
                    'inputInterpretations':[{'messageId':mid,'kind':'request','meaning':'Sit down.'}],
                    'intention':{'description':'Sit down to rest','sourceMessageIds':[mid]}}
        with patch.object(brain,'resident_parallel_capacity',return_value=1),patch.object(brain,'choose',side_effect=model):
            worker=threading.Thread(target=brain.loop,args=(service,),daemon=True)
            worker.start()
            deadline=time.time()+5
            try:
                while time.time()<deadline:
                    with w.lock:
                        if w.s.get('activity') and w.s['activity']['action']=='sit':
                            w.tick(time.time()+10);break
                    time.sleep(.02)
                else:self.fail('resident loop did not start the selected action')
            finally:stop.set();worker.join(3)
        self.assertFalse(worker.is_alive())
        context=brain.resident_context(w.observe(time.time()+11))
        self.assertEqual(context['ownerRequests']['current']['ids'],[mid])
        self.assertEqual(w.s['posture'],'sitting')
        own=wm.view(w.s['residentMind'],1)['ownIntention']
        self.assertEqual(own['description'],'Sit down to rest')
        self.assertTrue(any(r.get('operation') for r in own['outcomes']))
        self.assertEqual(w.s['readThrough'],mid)
        service.cycle.ready.assert_not_called()
        service.cycle.record.assert_not_called()

    def test_failed_action_retains_independent_note_and_observed_failure(self):
        w=self.w
        stop=threading.Event();service=SimpleNamespace(world=w,data=Path(self.tmp.name),
            cycle=Mock(),brain={},stop=stop,epoch=1,fabric=[],eye_revision=None,
            display=lambda now:None)
        calls=[]
        def model(config,observation,**kwargs):
            calls.append(observation)
            if len(calls)>1:stop.set();return {'action':'wait','target':''}
            return {'action':'look','target':'unavailable-test-object','intent':'Inspect an object',
                    'note':{'op':'save','title':'Test learning','kind':'skill','body':'Different objects have different affordances.'}}
        with patch.object(brain,'resident_parallel_capacity',return_value=1),patch.object(brain,'choose',side_effect=model):
            worker=threading.Thread(target=brain.loop,args=(service,),daemon=True)
            worker.start();worker.join(6);stop.set();worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertTrue(w.vault.search('Test learning'))
        self.assertTrue(any('observed failure' in n['note'] for n in w.vault.search('Experience')))
        self.assertNotEqual((w.s.get('activity') or {}).get('action'),'look')

    def test_notebook_action_is_independent_of_physical_activity(self):
        w=self.w
        stop=threading.Event();service=SimpleNamespace(world=w,data=Path(self.tmp.name),
            cycle=Mock(),brain={},stop=stop,epoch=1,fabric=[],eye_revision=None,
            display=lambda now:None)
        calls=[]
        def model(config,observation,**kwargs):
            calls.append(observation)
            if len(calls)>1:stop.set();return {'action':'wait','target':''}
            return {'action':'memory','target':'save','note':{'title':'Independent note','body':'A physical movement does not prevent learning.'}}
        with patch.object(w,'begin',side_effect=AssertionError('Memory must not acquire physical body')),patch.object(brain,'resident_parallel_capacity',return_value=1),patch.object(brain,'choose',side_effect=model):
            worker=threading.Thread(target=brain.loop,args=(service,),daemon=True)
            worker.start();worker.join(6);stop.set();worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertTrue(w.vault.search('Independent note'))

    def test_owner_physical_action_does_not_consult_stale_legacy_cycle_in_autonomous_room(self):
        w=self.w
        cycle=Mock();cycle.ready.side_effect=RuntimeError('Resident effect does not match the pending action')
        cycle.record.side_effect=RuntimeError('Resident effect does not match the pending action')
        outcome=w.style({'action':'express','target':'Joy'},10,cycle=cycle)
        self.assertTrue(outcome['ok'])
        cycle.ready.assert_not_called();cycle.record.assert_not_called()
        w.tick(20)
        self.assertTrue(w.s['lastOutcome']['ok'])

    def test_native_schema_contains_optional_interpretation_and_intention(self):
        o=self.w.observe(11)
        with patch.object(brain,'_complete',return_value={'operation':{'action':'wait'}}) as call:
            brain.resident_choose(self.cfg,o)
        schema=call.call_args.args[0]['response_format']['json_schema']['schema']
        self.assertIn('inputInterpretations',schema['properties'])
        self.assertIn('intention',schema['properties'])
        self.assertEqual(schema['required'],['intention','operation'])
        self.w.inbox('Please sit down.','schema-source-1',12)
        o=self.w.observe(13)
        with patch.object(brain,'_complete',return_value={'operation':{'action':'wait'},'inputInterpretations':[],'intention':{}}) as call:
            d=brain.resident_choose(self.cfg,o)
        schema=call.call_args.args[0]['response_format']['json_schema']['schema']
        self.assertEqual(schema['required'],['inputInterpretations','intention','operation'])
        self.assertEqual(d['action'],'wait')
