import json,sqlite3,unittest,contextlib
from types import SimpleNamespace
from unittest.mock import patch
import brain,purpose,phone_tasks as tasks,world,phone_control as android

class Itinerary(unittest.TestCase):
    def build(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.execute('create table messages(id integer, sender text, body text)')
        db.executemany('insert into messages values(?,?,?)',[(1,'owner','Ask your friend a question. Watch her video then reply about it.'),(2,'owner','Find more people.'),(3,'owner','Tell your friend why you like her. Ask your new friend something personal.')])
        g=dict(purpose.fresh(),goal='Check messages',ids=[1,3],assignment=dict(goal='Check messages',ids=[1]),phase='act',
               later=[dict(purpose.fresh(),ids=[2],goal='Find more people.',assignment=dict(goal='Find more people.',ids=[2]))],
               opportunity=dict(goal='Practice winking',next='express',steps=['Wink'],tests=['Expression observed']))
        t=dict(tasks.fresh(0,'Check messages',request=3),mode='general',status='blocked',retryAt=100)
        s=dict(purpose=g,phoneTask=t,readThrough=3,activity=None,time=1)
        specs=[dict(source_id=3,clause='Tell your friend why you like her.',priority=3,criteria=['A relevant delivered message'],effects=['message'],authorizedEffects=['message']),
               dict(source_id=3,clause='Ask your new friend something personal.',priority=2,criteria=['New friend receives a genuine question'],effects=['message'],authorizedEffects=['message']),
               dict(source_id=1,clause='Watch her video then reply about it.',priority=1,criteria=['Actual video viewed','Relevant message sent'],effects=['media_view','message'],authorizedEffects=['message'],mediaSource='shared'),
               dict(source_id=2,clause='Find more people.',priority=0,criteria=['New reciprocal connection'])]
        return db,s,specs

    def test_live_shape_no_crash_and_personal_opportunity_kept(self):
        db,s,specs=self.build()
        w=SimpleNamespace(s=s,latest=lambda:3)
        self.assertFalse(brain.routine_allowed(w))
        self.assertEqual(s['purpose']['opportunity']['next'],'express')
        self.assertEqual(s['purpose']['assignment']['goal'],'Check messages')

    def test_recovery_preserves_exact_instruction_scopes_and_no_new_messages(self):
        db,s,specs=self.build()
        self.assertTrue(purpose.restore_owner_itinerary(s,db,specs,3,10))
        g=s['purpose'];self.assertEqual(g['goal'],specs[0]['clause'])
        self.assertEqual([x['goal'] for x in g['later']],[x['clause'] for x in specs[1:]])
        self.assertEqual(g['requiredEffects'],{'message':specs[0]['clause']})
        self.assertEqual(s['phoneTask']['authorityIds'],[3])
        fake=SimpleNamespace(db=db,s=s)
        self.assertEqual(world.World.phone_instruction(fake,s['phoneTask']),specs[0]['clause'])
        self.assertEqual(db.execute('select count(*) from messages').fetchone()[0],3)
        self.assertEqual(s['itineraryArchives'][0]['assignment']['goal'],'Check messages')
        # Same source message yields distinct scopes and distinct exact controller bindings.
        first_key=purpose.assignment_key(g)
        g['verified']['message']=1
        purpose.advance(s,g,11,'resident')
        self.assertEqual(s['purpose']['goal'],specs[1]['clause'])
        self.assertNotEqual(first_key,purpose.assignment_key(s['purpose']))
        self.assertEqual(s['itineraryResults'][first_key]['verified'],{'message':1})
        self.assertFalse(s['purpose']['verified'])
        self.assertEqual(world.World.phone_instruction(fake,s['phoneTask']),specs[1]['clause'])

    def test_blocked_work_yields_without_losing_receipts_or_resending(self):
        db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose'];g['verified']['message']=1
        s['phoneTask'].update(status='blocked',retryAt=80)
        self.assertTrue(purpose.itinerary_tick(s,20,True))
        self.assertEqual(s['purpose']['goal'],specs[1]['clause'])
        parked=s['purpose']['later'][-1]
        self.assertEqual(parked['goal'],specs[0]['clause'])
        self.assertEqual(parked['verified'],{'message':1})
        self.assertEqual(parked['scheduler']['notBefore'],80)
        self.assertFalse(s['purpose']['verified'])
        s['phoneTask']['pendingSubmission']={'id':'uncertain'}
        self.assertFalse(purpose.itinerary_tick(s,300,True))
        s['phoneTask'].pop('pendingSubmission')
        s['purpose']['opportunity']={'personalChoice':True,'next':'express'}
        self.assertFalse(purpose.itinerary_tick(s,300,True))

    def test_active_draft_and_approved_action_get_safe_completion_boundary(self):
        db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose'];t=s['phoneTask']
        t.update(status='active',updated=195,staleComposer={'key':'malformed'})
        g['phase']='plan'
        self.assertFalse(purpose.itinerary_tick(s,200,True))
        self.assertIs(s['purpose'],g)
        t.pop('staleComposer');g['phase']='act'
        self.assertFalse(purpose.itinerary_tick(s,200,True))
        g['phase']='plan';t['draftObservation']={'key':'exact'}
        self.assertFalse(purpose.itinerary_tick(s,220,True))
        # Itinerary cannot monopolize the phone without progress.
        self.assertTrue(purpose.itinerary_tick(s,400,True))
        self.assertEqual(s['purpose']['goal'],specs[1]['clause'])
        self.assertEqual(s['purpose']['later'][-1]['parkedController']['draftObservation'],{'key':'exact'})

    def test_media_provenance_multiple_frames_and_no_unverified_credit(self):
        db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose']['later'][1]
        c=dict(surface='thread',thread='Friend',items=[dict(region='timeline',author='other',kind='attachment',evidence='sender_avatar',x=350,y=500,content='video')])
        anchor=purpose.received_media_anchor(c,dict(action='phone',target='tap',input=dict(x=350,y=500)),'com.example.chat','op')
        self.assertTrue(anchor)
        g['mediaAnchor']=anchor
        ui=dict(package='com.example.chat');t={'lastObservedChange':{'operation':'wrong'}}
        a=dict(video=True,identity='Creator clip',detail='A dance begins')
        b=dict(video=True,identity='Creator clip',detail='The dancer turns')
        self.assertFalse(purpose.media_observation(g,t,ui,'media','f1',a,1))
        t['lastObservedChange']['operation']='op'
        self.assertFalse(purpose.media_observation(g,t,ui,'media','f1',a,1))
        self.assertFalse(purpose.media_observation(g,t,ui,'media','f1',b,3))
        self.assertFalse(purpose.media_observation(g,t,ui,'media','f2',dict(b,identity='Other clip'),3))
        result=purpose.media_observation(g,t,ui,'media','f3',b,4)
        self.assertEqual(result['kind'],'media_view')
        self.assertFalse(g['verified'])  # only a caller with the verified effect can write a receipt
        self.assertIn('media_view',purpose.missing_results(g))

    def test_bind_resolved_app_does_not_requeue_or_change_verified_history(self):
        db,s,specs=self.build()
        purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose'];g['verified']['message']=1
        goals=[x['goal'] for x in [g,*g['later']]]
        old_task=s['phoneTask']['id']
        self.assertTrue(purpose.bind_itinerary_destination(s,db,'com.example.chat',1,'Ask your friend a question.',3,goals,['com.example.chat']))
        self.assertEqual([x['goal'] for x in [g,*g['later']]],goals)
        self.assertEqual(g['verified'],{'message':1})
        self.assertEqual(s['phoneTask']['id'],old_task)
        self.assertEqual(s['phoneTask']['package'],'com.example.chat')
        self.assertTrue(all(x['targetPackage']=='com.example.chat' for x in [g,*g['later']]))
        self.assertEqual(db.execute('select count(*) from messages').fetchone()[0],3)
        with self.assertRaises(ValueError):purpose.bind_itinerary_destination(s,db,'com.example.notinstalled',1,'Ask your friend a question.',3,goals,['com.example.chat'])

    def test_app_open_uses_exact_destination_not_incidental_control_index(self):
        db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose'];g['targetPackage']='org.example.chat';t=s['phoneTask'];t['package']='org.example.chat'
        ui=dict(package='org.example.launcher',nodes=[dict(label='Unrelated preview',x=400,y=500,editable=False,focused=False)],
                apps=['org.example.chat','org.example.launcher'],catalog=[],device='play',sensitive=False,physical=False,
                internet=True,blocked='',canReplace=False,canCompose=False)
        obs=dict(purpose=dict(g,instructions=[g['goal']]),available=dict(phone=['open','back','type']),phoneTask=t,android=ui,phoneHeld=True,ownerReadThrough=3)
        cfg=dict(model='local',slot=False,vision=False,personality='')
        proposed=dict(change='continue',goal=g['goal'],tests=g['tests'],steps=['Open the installed messaging app'],
                      checks=[],result='proceed',gap='',next='phone',operation='phone/open',operationInput=dict(package='org.example.chat'),controlIndex=0)
        reviewed=dict(approve=True,condition='Open installed app',operation='phone/open',controlIndex=-1)
        with patch.object(brain,'_complete',side_effect=[proposed.copy(),reviewed]):
            result,ok,reason=brain.deliberate(cfg,obs,None,None)
        self.assertTrue(ok,reason)
        self.assertEqual(result['checkedInput'],dict(package='org.example.chat'))
        bad=dict(proposed,operation='phone/type',operationInput={},controlIndex=-1)
        with patch.object(brain,'_complete',return_value=bad):
            _,ok,reason=brain.deliberate(cfg,obs,None,None)
        self.assertFalse(ok)
        self.assertIn('foreground',reason)

    def test_personal_choice_reuses_outer_nonreentrant_model_admission(self):
        db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose'];g['scheduler']['personalWindow']=True
        original=json.loads(json.dumps(g))
        obs=dict(purpose=dict(g,instructions=[g['goal']]),available=dict(express=['wink'],wait=[]))
        cfg=dict(model='local',slot=True,vision=False,personality='')
        plan=dict(change='continue',goal=g['goal'],tests=g['tests'],steps=['Choose a short personal activity'],
                  checks=[],result='proceed',gap='',next='personal_time')
        chosen=dict(goal='Practice winking',next='express',step='Wink',test='Visible expression')
        admission={'running':False,'count':0}
        @contextlib.contextmanager
        def slot():
            self.assertFalse(admission['running'],'nested exclusive model admission')
            admission['running']=True;admission['count']+=1
            try:yield 'admitted-local'
            finally:admission['running']=False
        def access(config):
            self.assertFalse(admission['running'],'attempt to reacquire exclusive model admission')
            return slot(),{'Content-Type':'application/json'}
        with patch.object(brain,'model_access',side_effect=access),patch.object(brain,'_complete',side_effect=[plan,chosen,dict(approve=True,condition='Expression available')]) as infer:
            result,ok,reason=brain.deliberate(cfg,obs,None,None)
        self.assertTrue(ok,reason)
        self.assertTrue(result['personalChoice'])
        self.assertEqual(result['next'],'express')
        self.assertEqual(admission,{'running':False,'count':1})
        self.assertEqual(infer.call_count,3)
        self.assertTrue(all(call.args[0]['model']=='admitted-local' for call in infer.call_args_list))
        self.assertEqual(g,original)

    def test_acquisition_is_app_neutral_and_does_not_expose_task_or_accept_preview(self):
        for target in ('example.chat','example.reader'):
            db,s,specs=self.build()
            purpose.restore_owner_itinerary(s,db,specs,3,10)
            g=s['purpose'];g['targetPackage']=target;t=s['phoneTask'];t['package']=target
            ui=dict(package='example.launcher',nodes=[dict(label='Unrelated message preview',x=400,y=500,editable=True,focused=False)],
                    apps=[target,'example.launcher','example.other'],catalog=[],device='play',sensitive=False,physical=False,
                    internet=True,blocked='',canReplace=False,canCompose=False)
            obs=dict(purpose=dict(g,instructions=[g['goal']]),available=dict(phone=['open','back','recent','tap','type']),phoneTask=t,android=ui,phoneHeld=True,ownerReadThrough=3,
                     externalConversation={'surface':'thread','thread':'Wrong preview'})
            cfg=dict(model='local',slot=False,vision=False,personality='')
            proposal=dict(operation='phone/open',controlIndex=-1,operationInput={'package':target})
            review=dict(approve=True,condition='Navigate to installed app',operation='phone/open',controlIndex=-1)
            with patch.object(brain,'_complete',side_effect=[proposal,review]) as model:
                plan,ok,reason=brain.deliberate(cfg,obs,None,None)
                body=json.loads(model.call_args_list[0].args[0]['messages'][1]['content'])
                self.assertFalse(body['device']['foregroundMatches'])
                self.assertNotIn('purpose',body)
                self.assertNotIn('externalConversation',body)
                self.assertNotIn('phone/type',body['operationOptions'])
            self.assertTrue(ok,reason)
            self.assertEqual(plan['goal'],g['assignment']['goal'])
            self.assertEqual(plan['tests'],g['completionCriteria'])
            self.assertEqual(plan['checkedInput'],{'package':target})
            self.assertEqual(plan['checks'],[])
            self.assertEqual(g['verified'],{})
            wrong=dict(proposal,operationInput={'package':'example.other'})
            with patch.object(brain,'_complete',return_value=wrong) as model:
                _,ok,reason=brain.deliberate(cfg,obs,None,None)
            self.assertFalse(ok);self.assertIn('exact requested',reason);self.assertEqual(model.call_count,1)
            with patch.object(brain,'_complete') as model:
                self.assertIsNone(brain.acquire_app(cfg,dict(obs,android=dict(ui,package=target)),None))
                model.assert_not_called()

    def test_failed_navigation_exposes_exact_unused_direct_capability(self):
        for target in ('example.chat','example.reader'):
            db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
            g=s['purpose'];g['targetPackage']=target;t=s['phoneTask'];t['package']=target
            t['history']=['recent · no visible change · example.launcher']
            ui=dict(package='example.launcher',nodes=[dict(label='Unrelated preview',x=400,y=500,editable=False)],
                    apps=[target,'example.launcher'],catalog=[],device='play',sensitive=False,physical=False,
                    internet=True,blocked='',canReplace=False,canCompose=False)
            obs=dict(purpose=dict(g,instructions=[g['goal']]),available=dict(phone=['open','back','recent','tap','type']),
                     phoneTask=t,android=ui,phoneHeld=True,ownerReadThrough=3)
            cfg=dict(model='local',slot=False,vision=False,personality='')
            choice=dict(operation='phone/open',controlIndex=-1,operationInput={'package':target})
            with patch.object(brain,'_complete',side_effect=[choice,dict(approve=True,condition='Open exact installed app',operation='phone/open',controlIndex=-1)]) as model:
                plan,ok,reason=brain.deliberate(cfg,obs,None,None)
                body=model.call_args_list[0].args[0]
                state=json.loads(body['messages'][1]['content'])
                self.assertEqual(state['operationOptions'],['phone/open'])
                self.assertEqual(state['directCapability'],choice)
                self.assertEqual(state['device']['controls'],[])
                self.assertEqual(body['response_format']['json_schema']['schema']['properties']['operationInput']['properties']['package']['enum'],[target])
            self.assertTrue(ok,reason);self.assertEqual(plan['checkedInput'],{'package':target})
            self.assertEqual(g['verified'],{})
            # A failed direct route reopens the other general nav controls.
            t['history'].append('open · no visible change · example.launcher')
            with patch.object(brain,'_complete',side_effect=[dict(operation='phone/recent',controlIndex=-1,operationInput={}),dict(approve=True,condition='Inspect recent',operation='phone/recent',controlIndex=-1)]) as model:
                _,ok,reason=brain.deliberate(cfg,obs,None,None)
                state=json.loads(model.call_args_list[0].args[0]['messages'][1]['content'])
                self.assertIn('phone/recent',state['operationOptions'])
            self.assertTrue(ok,reason)

    def test_recipient_identity_is_independent_of_plan_and_prevents_wrong_thread(self):
        for pkg in ('example.chat','example.messages'):
            db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
            g=s['purpose'];goals=[g,*g['later']]
            for item in goals:item['targetPackage']=pkg
            s['phoneTask']['package']=pkg
            exact,other=goals[:2]
            actual_quote=exact['assignment']['goal'];other_quote=other['assignment']['goal']
            configs=[dict(source_id=3,clause=actual_quote,mode='exact',label='Existing friend',package=pkg,evidence='observed header'),
                     dict(source_id=3,clause=other_quote,mode='distinct',exclude=['Existing friend'],package=pkg,evidence='observed header')]
            count=db.execute('select count(*) from messages').fetchone()[0]
            before=[x['assignment'] for x in goals]
            self.assertTrue(purpose.bind_itinerary_recipients(s,db,configs,3,11))
            self.assertEqual(before,[x['assignment'] for x in goals])
            self.assertEqual(db.execute('select count(*) from messages').fetchone()[0],count)
            def ui(name):
                return dict(package=pkg,view='same',nodes=[dict(label=name,x=300,y=88,editable=False,focused=False),
                      dict(label='Message',x=300,y=800,editable=True,focused=True),
                      dict(label='Send',x=920,y=850,editable=False,focused=False)])
            def conv(name):
                return dict(surface='thread',thread=name,threadLabelObserved=True,items=[dict(region='timeline',author='other',
                  attribution='visual_inference',kind='text',content='Hello!')])
            old=ui('Existing friend');other_ui=ui('Different friend')
            scope=exact['recipientScope'];distinct=other['recipientScope']
            self.assertEqual(tasks.recipient_context(scope,old,conv('Existing friend'))['status'],'matched')
            incomplete=dict(surface='inbox',threadLabelObserved=False)
            self.assertEqual(tasks.recipient_context(scope,old,incomplete)['status'],'matched_header')
            self.assertFalse(tasks.recipient_guard(scope,old,incomplete,'type',{'text':'hello'}))
            self.assertTrue(tasks.recipient_guard(scope,old,incomplete,'tap',{'x':920,'y':850}))
            self.assertTrue(tasks.recipient_guard(scope,old,incomplete,'enter',{}))
            self.assertEqual(tasks.recipient_context(distinct,old,conv('Existing friend'))['status'],'excluded')
            self.assertTrue(tasks.recipient_guard(distinct,old,conv('Existing friend'),'type',{'text':'hi'}))
            self.assertTrue(tasks.recipient_guard(distinct,old,conv('Existing friend'),'tap',{'x':300,'y':800}))
            self.assertTrue(tasks.recipient_guard(distinct,old,conv('Existing friend'),'tap',{'x':920,'y':850}))
            self.assertFalse(tasks.recipient_guard(distinct,old,conv('Existing friend'),'back',{}))
            self.assertTrue(tasks.recipient_guard(scope,other_ui,conv('Different friend'),'type',{'text':'hi'}))
            candidate=tasks.candidate_recipient(distinct,other_ui,conv('Different friend'))
            self.assertTrue(candidate)
            self.assertIsNone(tasks.candidate_recipient(distinct,old,conv('Existing friend')))
            # Only exact independent semantic evidence can bind a candidate.
            cfg=dict(model='local',slot=False,vision=False)
            with patch.object(brain,'_complete',return_value=dict(matches=True,index=0,quote='Hello!')):
                verified=brain.verify_recipient(cfg,distinct,other_ui,conv('Different friend'),None)
            self.assertEqual(verified['thread'],tasks.label_hash('Different friend'))
            with patch.object(brain,'_complete',return_value=dict(matches=True,index=0,quote='Invented')):
                self.assertIsNone(brain.verify_recipient(cfg,distinct,other_ui,conv('Different friend'),None))
            purpose.outcome(s,'message',True,target=tasks.label_hash('Different friend'),operation='wrong')
            self.assertFalse(g['verified'])
            purpose.outcome(s,'message',True,target=tasks.label_hash('Existing friend'),operation='right')
            self.assertEqual(g['verified']['message'],1)
            purpose.advance(s,g,12,'resident')
            self.assertEqual(s['purpose']['recipientScope']['mode'],'distinct')
            self.assertEqual(s['phoneTask']['recipientScope']['exclude'][0]['thread'],tasks.label_hash('Existing friend'))

    def test_explicit_owner_named_recipient_survives_new_assignment(self):
        for name in ['Current Friend','Another Contact']:
            prior=dict(mode='exact',package='example.chat',thread=tasks.label_hash(name),label=name,source_id=3,clause='Previous request')
            clause='Text '+name.lower()+' and ask a personal question'
            scope=purpose.explicitly_named_recipient(prior,clause,7)
            self.assertEqual(scope['thread'],prior['thread'])
            self.assertEqual(scope['source_id'],7)
            self.assertEqual(scope['clause'],clause)
            self.assertIsNone(purpose.explicitly_named_recipient(prior,'Text someone else',7))
            self.assertIsNone(purpose.explicitly_named_recipient(prior,'Text '+name+'s',7))

    def test_named_owner_reference_transfers_when_excerpt_omits_name(self):
        db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose'];g['recipientScope']=dict(mode='exact',package='example.chat',thread=tasks.label_hash('Existing Friend'),
                label='Existing Friend',source_id=3,clause=g['goal'])
        g['targetPackage']='example.chat';g['incoming']=[7]
        clause='Text Existing Friend and ask her a personal question'
        plan=dict(change='interrupt',goal='ask her a personal question',checkedOperation='phone/back',next='phone',
                  checks=[],tests=['Actual response'],steps=['Navigate'],gap='',result='proceed',
                  _recipientSource=dict(index=0,clause=clause))
        purpose.apply(s,plan,'Navigate',11)
        self.assertEqual(s['purpose']['recipientScope']['label'],'Existing Friend')
        self.assertEqual(s['purpose']['recipientScope']['clause'],clause)
        self.assertEqual(s['purpose']['recipientScope']['source_id'],7)
        self.assertEqual(s['purpose']['targetPackage'],'example.chat')

    def test_admit_exact_named_instruction_preserves_old_outcomes(self):
        db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose'];g['recipientScope']=dict(mode='exact',package='example.chat',thread=tasks.label_hash('Existing Friend'),
                                               label='Existing Friend',source_id=3,clause=g['goal'])
        g['targetPackage']='example.chat';g['verified']['message']=1
        original=[x['assignment'] for x in [g,*g['later']]]
        text='Text Existing Friend and ask her a personal question'
        db.execute('insert into messages values(4,?,?)',('owner',text))
        g['incoming']=[4];s['readThrough']=4
        self.assertTrue(purpose.admit_explicit_recipient_assignment(s,db,4,text,['Actual delivered personal question'],12))
        current=s['purpose']
        self.assertEqual(current['assignment'],dict(goal=text,ids=[4]))
        self.assertEqual(current['recipientScope']['thread'],tasks.label_hash('Existing Friend'))
        self.assertEqual(current['requiredEffects'],{'message':text})
        self.assertFalse(current['verified'])
        self.assertEqual([x['assignment'] for x in current['later']],original[1:]+original[:1])
        self.assertEqual(current['later'][-1]['verified'],{'message':1})
        self.assertEqual(db.execute('select count(*) from messages').fetchone()[0],4)
        self.assertEqual(s['phoneTask']['request'],4)
        self.assertFalse(current['incoming'])

    def test_refuse_recovery_after_new_owner_instruction_or_uncertain_send(self):
        db,s,specs=self.build()
        s['phoneTask']['pendingSubmission']={'operation':'pending'}
        with self.assertRaises(ValueError):purpose.restore_owner_itinerary(s,db,specs,3,10)
        s['phoneTask'].pop('pendingSubmission')
        db.execute("insert into messages values(4,'owner','new instruction')")
        with self.assertRaises(ValueError):purpose.restore_owner_itinerary(s,db,specs,3,10)

if __name__=='__main__':unittest.main()
