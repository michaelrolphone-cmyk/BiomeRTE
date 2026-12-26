import json,tempfile,unittest,time,threading,copy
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
        self.assertEqual(wm.view(mind,1)['sharedIntentions'][0]['description'],'Sit down to rest')
        self.assertEqual(wm.view(mind,1),wm.view(mind,2))
        op=w.begin(decision,14,resident=True);wm.link_operation(mind,ident,op,'two','sit')
        w.tick(100);self.assertEqual(w.s['posture'],'sitting');self.assertTrue(w.s['lastOutcome']['ok'])
        result=wm.view(mind,1)['sharedIntentions'][0]['outcomes'][-1]
        self.assertEqual(result['operation'],op);self.assertEqual(result['confidence'],'observed')
        with w.db:w.persist()
        w2=world.World(Path(self.tmp.name)/'room.sqlite',101,portrait=True,silk=True)
        try:
            self.assertEqual(wm.view(w2.s['residentMind'],1)['sharedIntentions'][0]['id'],ident)
            self.assertEqual(wm.view(w2.s['residentMind'],1)['sharedIntentions'][0]['outcomes'][-1]['operation'],op)
        finally:w2.db.close()

    def test_no_interpretation_does_not_block_action_or_lose_event(self):
        w=self.w;mid=w.inbox('Please sit down.','uninterpreted-1',10);o=w.observe(11)
        d={'action':'sit','target':'','inputInterpretations':[{'messageId':mid+100,'kind':'request','meaning':'Invented'}]}
        mind=w.s.setdefault('residentMind',{});self.assertIsNone(wm.apply(mind,d,o,1,'ignored',11))
        w.acknowledge_room_observation(o['incomingMessages'])
        later=w.observe(12);c=brain.resident_context(later)
        self.assertIsNone(c['ownerRequests']['current']);self.assertIn(mid,c['ownerRequests']['uninterpretedIds'])
        self.assertIn(mid,[m['id'] for k in ('incomingMessages','conversation','inputEvents','ownerInputHistory') for m in c.get(k,[])])
        w.begin(d,12,resident=True);w.tick(40)
        self.assertEqual(w.s['posture'],'sitting')

    def test_independent_intentions_revision_retirement_and_outcomes(self):
        mind={};o={'incomingMessages':[{'id':1,'from':'owner','text':'Try resting.','time':10}]}
        a=wm.apply(mind,{'intention':{'description':'Rest','sourceMessageIds':[1]}},o,1,'a',10)
        b=wm.apply(mind,{'intention':{'description':'Explore the room'}},o,2,'b',10)
        self.assertNotEqual(a,b)
        self.assertIsNone(wm.apply(mind,{},o,1,'c',11))
        self.assertEqual(wm.apply(mind,{'intention':{'id':a,'description':'Rest by sitting'}},o,3,'d',12),a)
        self.assertIn(b,[i['id'] for i in wm.view(mind,2)['sharedIntentions']])
        wm.link_operation(mind,a,'op','d','sit')
        event={'kind':'action result','operation':'op','action':'sit','confidence':'observed failure','observation':'busy','at':13}
        wm.record_outcome(mind,event)
        self.assertEqual(wm.view(mind,1)['sharedIntentions'][0]['outcomes'][0]['observation'],'busy')
        self.assertEqual(wm.view(mind,2)['sharedIntentions'][1]['outcomes'],[])
        self.assertIsNone(wm.apply(mind,{'retireIntentions':[a]},o,1,'e',14))
        self.assertIn(b,[i['id'] for i in wm.view(mind,2)['sharedIntentions']])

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
            bundle=kwargs['refresh']();kwargs['on_dispatch'](bundle);observation=bundle['observation']
            calls.append(observation)
            if len(calls)>1:stop.set();return {'action':'wait','target':''}
            return {'action':'sit','target':'','intent':'Sit to rest','expectedEffect':'I might gain energy.',
                    'continuityNote':'I am curious about the lamp.',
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
        own=wm.view(w.s['residentMind'],1)['sharedIntentions'][0]
        self.assertEqual(own['description'],'Sit down to rest')
        self.assertTrue(any(r.get('operation') for r in own['outcomes']))
        self.assertEqual(w.s['readThrough'],mid)
        self.assertEqual(context['residentMind']['continuityNote'],'I am curious about the lamp.')
        import resident_experience
        groups=resident_experience.paired_review(w.db,0,100000)['events']
        paired=next(g['records'] for g in groups if g['reference']=='operation:'+own['outcomes'][0]['operation'])
        dispatch=next(r for r in paired if r['kind']=='decision and dispatch result')
        settled=next(r for r in paired if r['kind']=='action result')
        self.assertEqual(dispatch['expectedEffect'],'I might gain energy.')
        self.assertEqual(dispatch['intentionId'],own['id'])
        self.assertEqual(dispatch['outcome'],'started')
        self.assertNotIn('expectedEffect',settled)
        self.assertEqual(settled['physicalEffect']['changes']['posture']['after'],'sitting')
        service.cycle.ready.assert_not_called()
        service.cycle.record.assert_not_called()

    def test_unexecuted_action_retains_independent_note_and_evidence(self):
        w=self.w
        stop=threading.Event();service=SimpleNamespace(world=w,data=Path(self.tmp.name),
            cycle=Mock(),brain={},stop=stop,epoch=1,fabric=[],eye_revision=None,
            display=lambda now:None)
        calls=[]
        def model(config,observation,**kwargs):
            bundle=kwargs['refresh']();kwargs['on_dispatch'](bundle);observation=bundle['observation']
            calls.append(observation)
            if len(calls)>1:stop.set();return {'action':'wait','target':''}
            return {'action':'look','target':'unavailable-test-object','intent':'Inspect an object',
                    'note':{'op':'save','title':'Test learning','kind':'skill','body':'Different objects have different affordances.'}}
        with patch.object(brain,'resident_parallel_capacity',return_value=1),patch.object(brain,'choose',side_effect=model):
            worker=threading.Thread(target=brain.loop,args=(service,),daemon=True)
            worker.start();worker.join(6);stop.set();worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertTrue(w.vault.search('Test learning'))
        self.assertTrue(any('not executed' in n['note'] for n in w.vault.search('Experience')))
        self.assertNotEqual((w.s.get('activity') or {}).get('action'),'look')

    def test_body_only_incidental_note_survives_selected_action(self):
        w=self.w
        stop=threading.Event();service=SimpleNamespace(world=w,data=Path(self.tmp.name),
            cycle=Mock(),brain={},stop=stop,epoch=1,fabric=[],eye_revision=None,
            display=lambda now:None)
        calls=[];body='I saw the brush on the vanity. Next I can try to move it.'
        def model(config,observation,**kwargs):
            bundle=kwargs['refresh']();kwargs['on_dispatch'](bundle);observation=bundle['observation']
            calls.append(observation)
            if len(calls)>1:stop.set();return {'action':'wait','target':''}
            return {'action':'sit','target':'','note':{'kind':'skill','body':body}}
        with patch.object(brain,'resident_parallel_capacity',return_value=1),patch.object(brain,'choose',side_effect=model):
            worker=threading.Thread(target=brain.loop,args=(service,),daemon=True)
            worker.start();worker.join(6);stop.set();worker.join(3)
        self.assertFalse(worker.is_alive())
        notes=w.vault.search('brush')
        self.assertTrue(any(n['note']==body and n['kind']=='skill' and n['title'] for n in notes))
        self.assertTrue(any(x.get('action')=='sit' and x.get('result')=='started' for x in w.s['residentMind']['decisions']))
    def test_notebook_action_is_independent_of_physical_activity(self):
        w=self.w
        stop=threading.Event();service=SimpleNamespace(world=w,data=Path(self.tmp.name),
            cycle=Mock(),brain={},stop=stop,epoch=1,fabric=[],eye_revision=None,
            display=lambda now:None)
        calls=[]
        def model(config,observation,**kwargs):
            bundle=kwargs['refresh']();kwargs['on_dispatch'](bundle);observation=bundle['observation']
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

    def test_latest_request_and_model_owned_correction_are_informational(self):
        mind={}
        first={'inputEvents':[{'id':1,'from':'owner','text':'Inspect the book.','time':1}]}
        a=wm.apply(mind,{'inputInterpretations':[{'messageId':1,'kind':'request','meaning':'Inspect the book.'}],
                         'intention':{'description':'Inspect the book','sourceMessageIds':[1]}},first,1,'old',2)
        self.assertEqual(wm.request_view(mind,first)['current']['goal'],'Inspect the book.')
        second={'inputEvents':[{'id':1,'from':'owner','text':'Inspect the book.','time':1},
                               {'id':2,'from':'coach','text':'Correction: inspect the lamp instead.','time':3}],
                'residentMind':copy.deepcopy(mind)}
        b=wm.apply(mind,{'inputInterpretations':[{'messageId':2,'kind':'correction','meaning':'Correction to the earlier request.',
                         'revisesMessageIds':[1],'requestMeaning':'Inspect the lamp instead.'}],
                         'intention':{'description':'Inspect a lamp'}},second,2,'new',4)
        view=wm.request_view(mind,second)
        self.assertEqual(view['current']['goal'],'Inspect the book.')
        self.assertEqual(view['interpretations'][0]['from'],'coach')
        self.assertEqual(view['interpretations'][0]['requestMeaning'],'Inspect the lamp instead.')
        self.assertEqual(wm.get(mind)['intentions'][b]['description'],'Inspect a lamp')
        self.assertNotEqual(a,b)
        self.assertIsNone(wm.apply(mind,{},second,1,'unrelated',5))
        self.assertEqual(wm.view(mind,1),wm.view(mind,4))
        self.assertNotIn('lanes',wm.get(mind))
        # The model remains free to explicitly revisit any shared intention.
        self.assertEqual(wm.apply(mind,{'intention':{'id':a}},second,4,'revisit',6),a)

    def test_concurrent_stale_interpretation_does_not_overwrite_newer_snapshot(self):
        mind={};source={'inputEvents':[{'id':1,'from':'owner','text':'Inspect the book.','time':1}]}
        i=wm.apply(mind,{'inputInterpretations':[{'messageId':1,'kind':'request','meaning':'Inspect the book.'}],
                         'intention':{'description':'Inspect book'}},source,1,'initial',2)
        older=dict(source,residentMind=copy.deepcopy(mind))
        wm.apply(mind,{'inputInterpretations':[{'messageId':1,'kind':'request','meaning':'Inspect book from the other side.'}],
                       'intention':{'id':i,'description':'Inspect book from the other side.'}},older,2,'newer',3)
        wm.apply(mind,{'inputInterpretations':[{'messageId':1,'kind':'request','meaning':'Inspect the book.'}],
                       'intention':{'id':i,'description':'Inspect the book.'}},older,1,'late',4)
        self.assertEqual(wm.request_view(mind,source)['current']['goal'],'Inspect book from the other side.')
        self.assertEqual(wm.view(mind,1)['sharedIntentions'][0]['description'],'Inspect book from the other side.')
        self.assertTrue(wm.get(mind)['interpretationHistory'])
        self.assertTrue(wm.get(mind)['intentionHistory'])

    def test_direct_request_reports_do_not_depend_on_kind_or_bind_slot(self):
        mind={}
        initial={'inputEvents':[{'id':1,'from':'owner','text':'Please sit down.','time':1}]}
        self.assertIsNone(wm.apply(mind,{'currentRequest':{'messageId':1,'request':'Sit down.'},
                        'inputInterpretations':[{'messageId':1,'kind':'conversation','meaning':'Asked me to sit.'}]},initial,1,'first',2))
        self.assertEqual(wm.request_view(mind,initial)['current']['goal'],'Sit down.')
        self.assertEqual(wm.request_view(mind,initial)['unreportedRequestIds'],[])
        second={'inputEvents':[{'id':1,'from':'owner','text':'Please sit down.','time':1},
                               {'id':2,'from':'owner','text':'Actually stand up.','time':3}],
                'residentMind':copy.deepcopy(mind)}
        self.assertIsNone(wm.apply(mind,{'currentRequest':{'messageId':2,'request':'Stand up.'}},second,2,'second',4))
        self.assertEqual(wm.request_view(mind,second)['current']['goal'],'Stand up.')
        third={'inputEvents':[{'id':3,'from':'owner','text':'Nice work.','time':5}],
               'residentMind':copy.deepcopy(mind)}
        wm.apply(mind,{'currentRequest':{'messageId':3,'request':None}},third,3,'remark',6)
        self.assertEqual(wm.request_view(mind,third)['current']['goal'],'Stand up.')
        self.assertEqual(wm.request_view(mind,third)['unreportedRequestIds'],[])
        # A late observation cannot overwrite a newer report, and unrelated
        # intent selection remains independent of either input.
        wm.apply(mind,{'currentRequest':{'messageId':2,'request':'Stand up by the bed.'}},dict(second,residentMind=copy.deepcopy(mind)),4,'revision',7)
        wm.apply(mind,{'currentRequest':{'messageId':2,'request':'Old stand instruction.'}},second,1,'late',8)
        self.assertEqual(wm.request_view(mind,second)['current']['goal'],'Stand up by the bed.')
        self.assertTrue(wm.get(mind)['requestHistory'])

    def test_later_model_interpretation_corrects_misclassified_greeting_without_erasing_request(self):
        mind={}
        source={'inputEvents':[{'id':1,'from':'owner','text':'Please sit down.','time':1},{'id':2,'from':'owner','text':'Hello!','time':2}]}
        wm.apply(mind,{'currentRequest':{'messageId':1,'request':'Sit down.'}},source,1,'real',3)
        wm.apply(mind,{'currentRequest':{'messageId':2,'request':'Hello!'}},dict(source,residentMind=copy.deepcopy(mind)),2,'mistaken',4)
        self.assertEqual(wm.request_view(mind,source)['current']['goal'],'Hello!')
        fresh=dict(source,residentMind=copy.deepcopy(mind))
        wm.apply(mind,{'inputInterpretations':[{'messageId':2,'kind':'conversation','meaning':'A greeting'}]},fresh,3,'revision',5)
        self.assertEqual(wm.request_view(mind,source)['current']['goal'],'Sit down.')
        self.assertEqual(wm.get(mind)['requestReports']['2']['request'],'Hello!')
        # Older observations do not overwrite a later cross-field interpretation.
        wm.apply(mind,{'currentRequest':{'messageId':2,'request':'Hello again'}},fresh,1,'late',6)
        self.assertEqual(wm.request_view(mind,source)['current']['goal'],'Sit down.')
        fresh=dict(source,residentMind=copy.deepcopy(mind))
        wm.apply(mind,{'currentRequest':{'messageId':2,'request':'Actually a new activity'}},fresh,2,'new',7)
        self.assertEqual(wm.request_view(mind,source)['current']['goal'],'Actually a new activity')
    def test_direct_report_and_later_clarification_merge_without_category_requirement(self):
        for categorical in (False,True):
            with self.subTest(categorical=categorical):
                mind={}
                first={'inputEvents':[{'id':1,'from':'owner','text':'Inspect book.','time':1}]}
                decision={'currentRequest':{'messageId':1,'request':'Inspect book.'}}
                if categorical:decision['inputInterpretations']=[{'messageId':1,'kind':'request','meaning':'Inspect book.'}]
                wm.apply(mind,decision,first,1,'original',2)
                correction={'inputEvents':[{'id':1,'from':'owner','text':'Inspect book.','time':1},
                    {'id':2,'from':'owner','text':'Correction: inspect lamp.','time':3}],
                    'residentMind':copy.deepcopy(mind)}
                wm.apply(mind,{'inputInterpretations':[{'messageId':2,'kind':'correction','meaning':'Inspect lamp.',
                    'revisesMessageIds':[1],'requestMeaning':'Inspect lamp.'}]},correction,2,'clarified',4)
                self.assertEqual(wm.request_view(mind,correction)['current']['goal'],'Inspect lamp.')
                self.assertEqual(wm.request_view(mind,correction)['current']['ids'],[1,2])
                self.assertEqual(wm.get(mind)['requestReports']['1']['request'],'Inspect book.')
                wm.apply(mind,{'currentRequest':{'messageId':1,'request':'Inspect book.'}},correction,3,'old-report',5)
                self.assertEqual(wm.request_view(mind,correction)['current']['goal'],'Inspect lamp.')

    def test_native_schema_contains_optional_interpretation_and_intention(self):
        o=self.w.observe(11)
        with patch.object(brain,'_complete',return_value={'operation':{'action':'wait'}}) as call:
            brain.resident_choose(self.cfg,o)
        schema=call.call_args.args[0]['response_format']['json_schema']['schema']
        self.assertIn('inputInterpretations',schema['properties'])
        self.assertIn('intention',schema['properties'])
        self.assertEqual(schema['required'],['operation'])
        self.w.inbox('Please sit down.','schema-source-1',12)
        o=self.w.observe(13)
        with patch.object(brain,'_complete',return_value={'operation':{'action':'wait'},'inputInterpretations':[],'intention':{}}) as call:
            d=brain.resident_choose(self.cfg,o)
        schema=call.call_args.args[0]['response_format']['json_schema']['schema']
        self.assertEqual(schema['required'],['operation'])
        self.assertIn('currentRequest',schema['properties'])
        self.assertEqual(d['action'],'wait')
