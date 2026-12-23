import json
import unittest
from unittest.mock import patch
import brain, purpose, resident_feed, phone_tasks, tiktok_feed
import test_tiktok_world as fixtures
from test_tiktok_world import node,APP
from test_resident_feed import clip
from test_comments import drawer

THREAD=['Go back to making friends on tiktok with people into dance and gymnastics',
        'Comment on their videos telling them what you liked about their videos.',
        'I said to go make friends on tiktok','You decide.']


class Purpose(unittest.TestCase):
    setUp=fixtures.TikTokWorld.setUp
    screen=fixtures.TikTokWorld.screen
    read=fixtures.TikTokWorld.read
    run_step=fixtures.TikTokWorld.run_step

    def proposal(self,**overrides):
        return dict(dict(change='replace',goal='Practice balance',steps=['Stand on rug','Balance'],
                  tests=['Stable pose'],checks=[],next='walk',gap='',result='proceed',
                  suggestions=['Try the bench','Then the rug'],later=[]),**overrides)

    def apply(self,**kwargs):
        purpose.apply(self.w.s,self.proposal(**kwargs),'clear path',self.now,self.w.vault)
        return self.w.s['purpose']

    def assign(self):
        self.screen(*clip())
        self.w.s['phoneTask']=None
        for msg in THREAD:
            self.read(msg)
            self.screen(*clip())
        self.apply(goal='Build friendships',next='feed_choice')
        task=phone_tasks.fresh(self.now,'Build friendships',request=self.w.s['purpose']['ids'][0])
        task.update(mode='friendship',directed=True)
        self.w.s['phoneTask']=task
        return task

    def test_overnight(self):
        task=self.assign()
        self.assertNotIn('purpose',self.w.snapshot(self.now))
        self.screen(*drawer('Garbled fragments'))
        obs=self.w.observe(self.now)
        self.assertEqual(obs['purpose']['instructions'],THREAD)
        self.assertEqual(phone_tasks.next_step(obs['phoneTask'],obs['android'])['target'],'back')
        with self.assertRaises(ValueError):
            self.w.begin(dict(action='phone',target='type',input=dict(text='More'),view=self.ui['view']),self.now)
        with self.assertRaises(ValueError):
            phone_tasks.valid_result(task,dict(target='complete'),self.ui)

    def test_followthrough(self):
        task=self.assign()
        choice=resident_feed.pending(self.w,self.now)
        obs=self.w.observe(self.now)
        obs['available'].pop('text',None)
        obs.update(feedChoice=choice)
        with patch.object(brain,'_complete',return_value=dict(like=True,follow=True,comment='That’s a clean turn!',reason='Dance')) as call:
            d=brain.choose(dict(model='local',slot=False,vision=False),obs)
        ctx=json.loads(call.call_args.args[0]['messages'][1]['content'])
        self.assertEqual(ctx['purpose']['instructions'],THREAD)
        resident_feed.apply_choice(self.w,self.now,choice,d['choice'])
        self.assertFalse(purpose.context(self.w)['verified'])
        self.run_step('tap')
        self.screen(*clip(liked=True))
        self.run_step()
        self.assertEqual(purpose.context(self.w)['verified'],{'like':1})
        self.run_step('tap')
        self.screen(*clip(liked=True,followed=True))
        self.run_step()
        self.run_step('tap')
        self.screen(*drawer())
        comment=self.run_step('type')['text']
        self.assertEqual(comment,"That's a clean turn!")
        self.screen(*drawer(comment))
        self.run_step('tap')
        self.assertNotIn('comment',purpose.context(self.w)['verified'])
        self.screen(*drawer(),node(comment,200,555))
        self.run_step()
        self.assertIs(self.w.s['phoneTask'],task)
        self.assertEqual(purpose.context(self.w)['verified'],dict(like=1,follow=1,comment=1))
        self.screen(*clip('second'))
        self.assertTrue(resident_feed.pending(self.w,self.now))
        self.read('Stop now')
        self.apply(change='cancel')
        self.assertIsNone(purpose.context(self.w))
        self.assertIsNone(resident_feed.pending(self.w,self.now))

    def test_mirror_and_wrong_draft(self):
        r=dict(kind='comment',text='Nice spin!',typed=True,drawer=True)
        def step(body):
            fields=[node('\u200e1,163 comments'),node(body,522,332,editable=True,focused=True,clickable=True),
                    node(body,498,905,editable=True),node('Send',901,341)]
            return tiktok_feed.step(r,dict(package=APP,nodes=fields))
        self.assertEqual(step('Nice spin!')['target'],'tap')
        self.assertNotIn('target',step('Someone else'))

    def test_new_goal_cannot_reuse_the_old_controller(self):
        old=self.assign()
        self.read('A little balance practice would be nice')
        self.assertFalse(brain.routine_allowed(self.w))
        g=self.apply()
        self.assertEqual(old['status'],'cancelled')
        self.assertEqual(purpose.context(self.w)['instructions'],['A little balance practice would be nice'])
        self.assertEqual(g['next'],'walk')

    def test_interruption_and_sequence_survive_restart(self):
        self.assign()
        self.read('Practice balance, then stretch')
        self.apply(later=[dict(goal='Stretch',suggestions=[])])
        self.screen(*clip())
        self.read('First check the clock')
        g=self.apply(change='interrupt',goal='Check clock')
        self.assertEqual([a['goal'] for a in g['later']],['Practice balance','Stretch'])
        self.w.persist()
        self.w.db.commit()
        w=fixtures.World(self.folder/'room.sqlite',self.now,portrait=True)
        self.addCleanup(w.db.close)
        self.assertEqual(purpose.context(w)['later'],['Practice balance','Stretch'])
        purpose.apply(w.s,self.proposal(change='continue',result='finish'),'',self.now)
        self.assertEqual(w.s['purpose']['phase'],'plan')
        self.assertEqual(w.s['purpose']['goal'],'Practice balance')
        self.assertEqual(w.s['purpose']['history'][-1]['goal'],'Check clock')
        self.assertEqual(w.s['purpose']['later'][0]['goal'],'Stretch')

    def test_revise_without_rewriting_suggestions_then_recall(self):
        self.assign()
        self.read('Practice balance')
        g=self.apply()
        purpose.finished(self.w.s,dict(action='walk',target='bench'),'blocked')
        p=self.proposal(change='continue')
        self.assertIn('different',purpose.validate(g,p,['walk'],None))
        self.apply(change='continue',suggestions=[],steps=['Try rug'],result='revise',gap='Bench blocked')
        self.assertEqual(g['suggestions'],['Try the bench','Then the rug'])
        purpose.finished(self.w.s,dict(action='pose',target='Balance'),None)
        self.apply(change='continue',result='finish',checks=[dict(passed=True,evidence='Stable pose')])
        self.assertIsNone(purpose.context(self.w))
        self.screen(*clip())
        self.read('Balance practice again')
        history=purpose.context(self.w)['experiences']
        self.assertIn('Bench blocked',str(history))
        self.assertIn('pose Balance',str(history))
        self.assertIn('verified',str(history))
        self.assertFalse(brain.routine_allowed(self.w))

    def test_receipt_missing_frame_and_partial_evidence(self):
        self.assign()
        g=self.w.s['purpose']
        g['tests']=['Subject visible','In focus']
        self.w.s['last']='Capture accepted'
        purpose.finished(self.w.s,dict(action='photo',target='rear',id='a'*32),None)
        self.assertEqual(g['phase'],'plan')
        p=self.proposal(change='continue',result='finish',checks=[dict(passed=True,evidence='visible')])
        self.assertTrue(purpose.validate(g,p,[],b'photo'))
        p['checks'].append(dict(passed=True,evidence='clear'))
        g['media']['status']='ready'
        self.assertTrue(purpose.validate(g,p,[],None))
        g['media']['status']='queued'
        self.assertTrue(purpose.validate(g,p,[],b'preview'))
        g['media']['status']='ready'
        self.assertIsNone(purpose.validate(g,p,[],b'photo'))

    def test_review_can_veto_and_sees_output(self):
        self.assign()
        obs=self.w.observe(self.now)
        g=obs['purpose']
        g.update(attempts=1,tests=['Face visible'],media=dict(status='ready'))
        p=self.proposal(change='continue',result='finish',checks=[dict(passed=True,evidence='visible')])
        with patch.object(brain,'_complete',side_effect=[p,dict(approve=False,condition='Blank wall')]) as call:
            result=brain.deliberate(dict(model='local',slot=False),obs,None,b'frame')
        self.assertFalse(result[1])
        self.assertEqual(call.call_count,2)
        for req in call.call_args_list:
            self.assertEqual(req.args[0]['messages'][1]['content'][-1]['type'],'image_url')

    def test_feedback_reopens_but_cancellation_does_not(self):
        self.assign()
        self.apply(change='continue',result='finish')
        self.read('That missed my point')
        g=self.apply(change='refine',gap='wrong subject')
        self.assertEqual(g['attempts'],0)
        self.assertEqual(purpose.context(self.w)['instructions'][-1],'That missed my point')
        self.apply(change='cancel')
        purpose.read(self.w.s,99)
        self.assertTrue(purpose.validate(self.w.s['purpose'],self.proposal(change='refine'),['walk'],None))

    def test_aside_and_append(self):
        self.assign()
        self.read('How are you?')
        g=self.apply(change='aside')
        self.assertEqual(g['goal'],'Build friendships')
        self.apply(change='append',later=[dict(goal='Practice',suggestions=['Stretch'])])
        self.assertEqual(g['later'][0]['goal'],'Practice')
        self.assertEqual(g['goal'],'Build friendships')

    def test_general_phone_conversation_does_not_replace_controller(self):
        t=self.assign()
        t.update(mode='general',directed=True)
        g=self.w.s['purpose']
        assignment=json.loads(json.dumps(g['assignment']))
        self.read('I like TikTok and enjoy watching dance videos.')
        self.assertIs(self.w.s['phoneTask'],t)
        self.assertEqual(g['assignment'],assignment)
        newest=self.w.owner_read()
        self.assertIn(newest,g['incoming'])
        self.assertTrue(purpose.consume_dialogue(self.w.s,newest))
        self.assertEqual(g['assignment'],assignment)
        self.assertIs(self.w.s['phoneTask'],t)

    def test_reply_gets_a_turn_despite_repeated_rejections(self):
        self.w.s['phoneTask']=None
        self.read('Any progress?')
        g=self.w.s['purpose']
        purpose.rejected(self.w.s,dict(action='look'),'Missing evidence')
        before=json.loads(json.dumps(g))
        svc=self.service
        svc.data=self.folder
        svc.eye_revision=None
        svc.display=lambda now:None
        svc.stop=fixtures.Mock()
        svc.stop.wait.side_effect=[False,True]
        with patch.object(brain.time,'time',return_value=self.now),patch.object(brain,'SHARE',self.folder), \
                patch.object(brain,'_complete',side_effect=[dict(text='I finished it.',feedFeedback=''),
                                                          dict(intent='report',excerpt='Any progress?'),
                                                          dict(requested_report='assignment',draft_claims_result=True,draft_recipient='owner')]) as infer:
            brain.loop(svc)
        self.assertEqual(infer.call_count,3)
        evidence=json.loads(infer.call_args_list[2].args[0]['messages'][1]['content'])
        self.assertNotIn('confirmedResults',evidence)
        self.assertEqual(evidence['draft'],'I finished it.')
        a=self.w.s['activity']
        self.assertEqual(a['text'],'I haven’t verified the result yet.')
        self.assertEqual(a['action'],'text')
        self.now+=5
        self.w.phone(self.now)
        self.w.ack(dict(id=a['id'],ok=True,text=a['text']),self.now)
        self.assertEqual(before,g)
        self.assertFalse(brain.reply_due(self.w.observe(self.now)))

    def test_clarification_preserves_controller_and_discards_obsolete_preview(self):
        t=self.assign()
        self.read('Try a different approach.')
        g=self.w.s['purpose']
        g.update(media=dict(id='old'),condition='obsolete')
        obs,frame=brain.planning_scope(self.w.observe(self.now),b'old')
        self.assertIsNone(frame)
        self.assertNotIn('media',obs['purpose'])
        self.assertNotIn('condition',obs['purpose'])
        self.assertIn('media',g)
        self.apply(change='refine',next='look')
        self.assertEqual(t['status'],'active')
        self.assertIs(t,self.w.s['phoneTask'])

    def test_bad_completion_extraction_cannot_block_or_cancel_work(self):
        self.assign()
        self.read('I said keep trying.')
        obs=self.w.observe(self.now)
        report=dict(settled=True,quote='I said keep trying.',more=True)
        with patch.object(brain,'_complete',side_effect=[report,self.proposal(change='cancel'),
                          dict(stop=False,quote='')]) as call:
            p,ok,reason=brain.deliberate(dict(model='local',slot=False),obs,None,None)
        self.assertFalse(ok)
        self.assertIn('withdrawal',reason)
        self.assertEqual(call.call_count,3)
        self.assertIsNone(purpose.owner_report(obs['purpose'],dict(report,speechAct='instruction',more=False)))

    def test_rejected_plan_never_reaches_actuator(self):
        self.w.s['phoneTask']=None
        self.read('Let’s do something for balance. Do not reply.')
        svc=self.service
        svc.data=self.folder
        svc.eye_revision=None
        svc.display=lambda now:None
        svc.stop=fixtures.Mock()
        svc.stop.wait.side_effect=[False,True]
        with patch.object(brain.time,'time',return_value=self.now),patch.object(brain,'SHARE',self.folder), \
                patch.object(brain,'_complete',side_effect=[self.proposal(),dict(approve=False,condition='Obstruction')]) as infer:
            brain.loop(svc)
        self.assertEqual(infer.call_count,2)
        self.assertIsNone(self.w.s['activity'])
        self.assertEqual(self.w.s['purpose']['gap'],'Obstruction')
        svc.cycle.record.assert_not_called()

    def test_physical_routine_does_not_grant_device_control(self):
        self.assign()
        self.apply(change='continue',next='routine')
        self.assertFalse(brain.routine_allowed(self.w))
        self.w.s['purpose']['next']='device_routine'
        self.assertTrue(brain.routine_allowed(self.w))

    def test_measured_support_is_distinct_from_home(self):
        w=fixtures.World(self.folder/'layout.sqlite',self.now,portrait=True,silk=True)
        self.addCleanup(w.db.close)
        self.assertEqual(w.observe(self.now)['placement']['vanity_mirror']['on'],'vanity')
        w.s['objects']['vanity_mirror']=[.2,.586,1.65,0]
        result=w.observe(self.now)['placement']['vanity_mirror']
        self.assertEqual(result['original'],'vanity')
        self.assertNotEqual(result['on'],'vanity')

    def test_unattributed_work_and_invented_suggestion(self):
        g=dict(purpose.fresh(),incoming=['Try the bench. Then stretch your back.'])
        p=self.proposal(goal='Try the bench',later=[dict(goal='Review old selfie',suggestions=[])])
        self.assertTrue(purpose.validate(g,p,['walk'],None))
        p['later'][0]['goal']='stretch your back'
        self.assertIsNone(purpose.validate(g,p,['walk'],None))
        self.assertEqual(p['suggestions'],['Try the bench'])

    def test_repeat_compares_inputs_instead_of_wording(self):
        s=dict(purpose=dict(purpose.fresh(),phase='act'),last='receipt',x=0)
        for action,target in [('photo','rear'),('walk','rug'),('move_object','brush')]:
            d=dict(action=action,target=target,intent='first')
            a=dict(d)
            purpose.guard(s,d,a)
            purpose.finished(s,a,'failed')
            s['purpose']['phase']='act'
            s['clock']=23
            with self.assertRaises(ValueError):
                purpose.guard(s,dict(d,intent='another explanation'),{})
            purpose.guard(dict(s,x=1),d,{})
            purpose.guard(s,dict(d,target='other'),{})

    def test_blank_result_requires_revision(self):
        g=dict(purpose.fresh(),media=dict(status='ready'),goal='Portrait',tests=['Face visible'])
        p=self.proposal(change='continue',next='photo',checks=[dict(passed=False,evidence='No subject')])
        self.assertTrue(purpose.validate(g,p,['photo'],b'frame'))
        p.update(result='revise',gap='No subject, change viewpoint')
        self.assertIsNone(purpose.validate(g,p,['photo'],b'frame'))

    def test_slow_review_cannot_starve_the_goal(self):
        task=self.assign()
        g=self.w.s['purpose']
        g['phase']='plan'
        version=brain.task_version(self.w)
        self.now+=300
        self.w.tick(self.now)
        self.assertEqual(brain.task_version(self.w),version)
        self.apply(change='continue',next='phone')
        self.assertEqual(task['updated'],self.now)
        self.w.tick(self.now+181)
        self.assertEqual(task['status'],'blocked')

    def test_whole_assignment_cannot_be_queued_twice(self):
        message='Prepare the room'
        p=self.proposal(later=[dict(goal=message,suggestions=[])])
        g=dict(purpose.fresh(),incoming=[message])
        self.assertIsNone(purpose.validate(g,p,['walk'],None))
        self.assertFalse(p['later'])
        p=self.proposal(change='append',later=[dict(goal=message,suggestions=[])])
        g.update(goal='Organize music')
        self.assertIsNone(purpose.validate(g,p,['walk'],None))
        self.assertEqual(len(p['later']),1)

    def test_wait_needs_new_evidence(self):
        g=dict(purpose.fresh(),next='wait')
        plan=self.proposal(change='continue',next='wait')
        self.assertTrue(purpose.validate(g,plan,['walk','wait'],None))
        g['media']=dict(status='rendering')
        self.assertIsNone(purpose.validate(g,plan,['walk','wait'],None))

    def test_actuator_uses_measured_state_without_obsolete_images(self):
        obs=dict(purpose=dict(phase='act',next='look',goal='Observe',condition='old guess'),
                 available=dict(look=['rug'],wait=[]),conversation=[dict(text='old request')],
                 placement=dict(item=dict(on='rug',original='shelf')))
        with patch.object(brain,'_complete',return_value=dict(action='look',target='rug')) as model:
            brain.choose(dict(model='local',slot=False,vision=True,personality=''),obs,b'eyes',b'photo')
        context=json.loads(model.call_args.args[0]['messages'][1]['content'])
        self.assertEqual(context['measuredSupportsNow'],dict(item='rug'))
        self.assertNotIn('conversation',context)
        self.assertNotIn('old guess',str(context))

    def test_owner_handled_without_attempt_and_new_assignment(self):
        self.assign()
        s=self.w.s
        g=s['purpose']
        g['goal']='Set up the room'
        g['attempts']=0
        self.read('I took care of the room. Practice balance now.')
        obs=self.w.observe(self.now)
        report=dict(settled=True,quote='I took care of the room.',more=True)
        with patch.object(brain,'_complete',side_effect=[report,dict(form='report',
                completedWords='took care of',wholeOutcome=True)]) as call:
            p,approved,reason=brain.deliberate(dict(model='local',slot=False),obs,None,b'unrelated')
        self.assertEqual(call.call_count,2)
        self.assertTrue(approved)
        purpose.apply(s,p,reason,self.now,self.w.vault)
        view=purpose.context(self.w)
        self.assertEqual(view['incoming'],['Practice balance now.'])
        self.assertEqual(view['history'][-1]['by'],'owner')
        self.assertNotIn('goal',view)
        self.assertEqual(view['instructions'],[])
        self.apply()
        self.assertEqual(purpose.context(self.w)['instructions'],['Practice balance now.'])

    def test_owner_confirmation_handoff_retires_only_prior_effect(self):
        for app,first,new in [('org.chat','Send a greeting to Kai','find new friends and comment on their work'),
                              ('org.mail','Email the invoice','review other inbox items')]:
            utterance='Now that the first task is done, '+new
            g=dict(purpose.fresh(),goal=first,assignment=dict(goal=first,ids=[9]),ids=[9],incoming=[10],
                   targetPackage=app,later=[dict(purpose.fresh(),goal='Existing queued task',ids=[7])])
            pending=dict(request=9,operation='sent-op',key='exact-draft',package=app,cleared=True,newLabel=True)
            t=dict(id='old',request=9,goal=first,status='active',mode='general',package=app,device='play',
                   pendingSubmission=pending.copy(),uncertainSubmission=dict(key='exact-draft',package=app))
            state=dict(purpose=g,phoneTask=t,activity=None)
            report=dict(speechAct='instruction',settled=True,quote='Now that the first task is done',more=True,
                        assignmentRelation='new_now',newGoal=new,binding='general',laterGoals=[],workKind='android',sameApp=True)
            observed=dict(g,incoming=[utterance])
            proposal=purpose.owner_report(observed,report)
            self.assertEqual(proposal['handoff']['goal'],new)
            purpose.apply(state,proposal,'Owner confirmed completion',10)
            actual=state['purpose']
            self.assertEqual(actual['assignment'],dict(goal=new,ids=[10]))
            self.assertEqual([i['goal'] for i in actual['later']],['Existing queued task'])
            self.assertEqual(actual['verified'],{})
            self.assertEqual(actual['history'][-1]['by'],'owner')
            self.assertEqual(state['phoneTask']['request'],10)
            self.assertNotIn('pendingSubmission',state['phoneTask'])
            old=next(iter(state['itineraryResults'].values()))
            self.assertEqual(old['ownerCompletion']['pendingSubmission'],pending)
            self.assertEqual(old['by'],'owner')
            self.assertEqual(old['verified'],{})
            self.assertFalse(purpose.corroborated(report['quote'],dict(form='request',completedWords='',wholeOutcome=False)))

    def test_settlement_preserves_queue_and_new_phone_controller(self):
        g=dict(purpose.fresh(),goal='First',ids=[1],incoming=[2],later=[dict(purpose.fresh(),goal='Second',ids=[1])])
        s=dict(purpose=g,phoneTask=dict(status='active',request=2))
        purpose.apply(s,dict(change='settled',index=0,remainder='New work'),'',10)
        self.assertEqual(s['purpose']['goal'],'Second')
        self.assertEqual(s['phoneTask']['status'],'active')
        self.assertEqual(s['purpose']['incoming'],[2])

    def test_owner_only_retires_stale_retry_without_claiming_success(self):
        g=dict(purpose.fresh(),goal='First',ids=[1],incoming=[2])
        s=dict(purpose=g,phoneTask=dict(status='blocked',request=1,proof={'id':3}))
        purpose.apply(s,dict(change='settled',index=0,remainder=''),'',10)
        self.assertEqual(s['purpose']['phase'],'done')
        self.assertEqual(s['purpose']['ids'],[])
        self.assertEqual(s['phoneTask']['status'],'cancelled')
        self.assertNotIn('proof',s['phoneTask'])
        self.assertFalse(s['purpose']['verified'])

    def test_unattributed_or_partial_report_does_not_close(self):
        g=dict(incoming=['I only did the first part.'])
        self.assertIsNone(purpose.owner_report(g,dict(settled=False)))
        with self.assertRaises(ValueError):
            purpose.owner_report(g,dict(settled=True,quote='I finished it',more=False))

    def test_followup_cannot_be_redefined_as_an_incidental_check(self):
        obs=dict(available=dict(look=['rug']),purpose=dict(purpose.fresh(),incoming=['Practice a dance.']))
        with patch.object(brain,'_complete',side_effect=[self.proposal(goal='Check the rug',next='look'),
                dict(approve=False,condition='Unrelated')]) as call:
            proposal,ok,_=brain.deliberate(dict(model='local',slot=False),obs,None,None)
        self.assertFalse(ok)
        self.assertEqual(proposal['goal'],'Practice a dance.')
        self.assertIn('Automatic adjustments',call.call_args.args[0]['messages'][0]['content'])

    def test_recover_followup_without_reopening_completed_goal(self):
        g=dict(purpose.fresh(),ids=[7],goal='Inspect sleeve',excerpts={'7':'Play music'},
               history=[dict(goal='Prepare the room',by='owner')],phase='act',next='look')
        self.w.s['purpose']=g
        purpose.restore(self.w)
        self.assertEqual(g['goal'],'Play music')
        self.assertEqual(g['phase'],'plan')
        self.assertNotIn('next',g)
        self.assertEqual(g['history'][0]['by'],'owner')

    def test_invented_prerequisite_cannot_displace_requested_sequence(self):
        g=dict(purpose.fresh(),incoming=['Practice first. Record a video.'])
        p=self.proposal(goal='Check outfit',later=[dict(goal='Record a video.',suggestions=[])])
        self.assertTrue(purpose.validate(g,p,['walk'],None))
        p['goal']='Practice first.'
        self.assertIsNone(purpose.validate(g,p,['walk'],None))

    def test_resume_original_followup_after_false_precondition(self):
        g=dict(purpose.fresh(),ids=[7],goal='Inspect sleeve',excerpts={'7':'Stay here. Play music.'},
               later=[dict(purpose.fresh(),ids=[7],goal='Play music.')],phase='act',next='look')
        self.w.s['purpose']=g
        purpose.restore(self.w)
        self.assertEqual(g['goal'],'Stay here. Play music.')
        self.assertEqual(g['later'],[])
        self.assertEqual(g['phase'],'plan')

    def test_retry_does_not_invalidate_intake_but_results_do(self):
        t=self.assign()
        self.read('Try another way.')
        before=brain.intake_version(self.w)
        t['updated']+=3
        purpose.record(self.w.s,'Checking again')
        self.assertEqual(before,brain.intake_version(self.w))
        purpose.outcome(self.w.s,'example',True)
        self.assertNotEqual(before,brain.intake_version(self.w))

    def test_refinement_keeps_owner_text_without_invented_queue(self):
        self.assign()
        self.read('Try a different approach.')
        proposal=self.proposal(change='refine',later=[dict(goal='Clean up',suggestions=[])])
        with patch.object(brain,'_complete',side_effect=[dict(settled=False),proposal,dict(approve=True,condition='Ready')]):
            p,ok,_=brain.deliberate(dict(model='local',slot=False),self.w.observe(self.now),None,None)
        self.assertTrue(ok)
        self.assertEqual(p['later'],[])
        purpose.apply(self.w.s,p,'Ready',self.now)
        self.assertIn('Try a different approach.',purpose.context(self.w)['instructions'])

    def test_stalled_navigation_preserves_cursor_and_limits_recovery(self):
        ui=self.ui
        item=tiktok_feed._video(ui['nodes'])
        self.assertTrue(item)
        r=dict(kind='browse',tab='For You',watched=[item],seen=1)
        first=tiktok_feed.recovery(r,ui,1)
        self.assertEqual(first['target'],'swipe')
        r.update(first['after'])
        self.assertIsNone(tiktok_feed.recovery(r,ui,1))
        gestures=[first['input']]
        self.assertIsNone(tiktok_feed.recovery(r,ui,2))
        for attempt in (3,4):
            move=tiktok_feed.recovery(r,ui,attempt)
            self.assertNotIn(move['input'],gestures)
            gestures.append(move['input'])
            r.update(move['after'])
        self.assertIsNone(tiktok_feed.recovery(r,ui,4))
        self.assertEqual(r['watched'],[item])
        self.assertEqual(r['seen'],1)
        self.assertIsNone(tiktok_feed.recovery(dict(r,submitted=True),ui,5))

    def test_device_observation_cannot_target_furniture_and_can_change_scope(self):
        goal=dict(purpose.fresh(),ids=[6],goal='Use the phone',next='wait',attempts=1,tests=['Open'])
        obs=dict(available=dict(look=['closet'],video=['front'],wait=[]),purpose=goal,
                 ownerReadThrough=6,phoneHeld=True,phoneTask=dict(request=6,status='retrying',retryAt=99))
        with patch.object(brain,'_complete',return_value=self.proposal(change='continue',next='room_tools')) as infer:
            p,ok,_=brain.deliberate(dict(model='local',slot=False),obs,None,None)
        self.assertTrue(ok)
        self.assertEqual(p,dict(change='room_tools'))
        offered=infer.call_args.args[0]['response_format']['json_schema']['schema']['properties']
        self.assertEqual(set(offered['next']['enum']),{'room_tools'})
        self.assertNotIn('finish',offered['result']['enum'])
        self.assertNotIn('pendingRetry',goal)
        normal,_=brain.planning_scope(dict(obs,roomTools=True),None)
        self.assertFalse(normal.get('deviceFocus'))
        self.assertIn('look',normal['available'])

    def test_retry_deadlines_never_refresh_evidence_or_erase_the_assignment(self):
        task=self.assign()
        g=self.w.s['purpose']
        g.update(phase='plan',next='wait',waited=True,later=[dict(purpose.fresh(),goal='Later')])
        original=json.loads(json.dumps(g))
        for i in range(100):
            phone_tasks.block(task,self.now+i*300,'Unchanged screen')
            purpose.observe_phone(self.w.s,task)
            obs=self.w.observe(self.now)
            obs['retryCount']=task['retryCount']
            self.assertTrue(brain.stalled(obs))
            self.assertTrue(purpose.validate(dict(obs['purpose'],pendingRetry=task['retryAt']),
                            self.proposal(change='continue',next='wait'),['wait','walk'],None))
        if 'phone' in obs['available']:
            plan=self.proposal(change='continue',next='phone',goal='Wrong intermediate step')
            with patch.object(brain,'_complete',side_effect=[plan,dict(approve=True,condition='Screen available')]) as infer:
                p,ok,_=brain.deliberate(dict(model='local',slot=False),obs,None,None)
            allowed=infer.call_args_list[0].args[0]['response_format']['json_schema']['schema']['properties']['next']['enum']
            self.assertIn('phone',allowed)
            self.assertTrue(ok)
            self.assertEqual(p['goal'],original['goal'])
            self.assertEqual(g['assignment'],original['assignment'])
            self.assertEqual(g['later'],original['later'])
            return
        plan=dict(next='sit',goal='Take a breather',step='Sit down',test='Seated')
        with patch.object(brain,'_complete',side_effect=[plan,dict(approve=True,condition='Space')]) as infer:
            p,ok,_=brain.deliberate(dict(model='local',slot=False),obs,None,None)
        allowed=infer.call_args_list[0].args[0]['response_format']['json_schema']['schema']['properties']['next']['enum']
        self.assertFalse(set(allowed)&{'wait','phone','phone_result','text'})
        self.assertTrue(ok)
        self.assertEqual(p['change'],'independent')
        purpose.apply(self.w.s,p,'Space',self.now)
        self.assertEqual(purpose.context(self.w)['next'],'sit')
        self.w.begin(dict(action='sit',target=''),self.now)
        self.w.tick(self.now+100)
        self.assertEqual(g['phase'],'plan')
        self.assertEqual(g['independent'][-1]['action'],'sit')
        self.assertFalse(g['independent'][-1]['failed'])
        self.assertEqual(self.w.s['posture'],'sitting')
        for key in ('goal','ids','later','tests','verified','attempts'):
            self.assertEqual(g[key],original[key])
        self.assertIs(self.w.s['phoneTask'],task)
        self.assertEqual(task['status'],'blocked')
        self.assertFalse(brain.stalled(dict(obs,purpose=dict(g,incoming=['New message']))))
        self.assertFalse(brain.stalled(dict(obs,phoneTask=dict(status='active'))))

    def test_stalled_shortcut_keeps_its_cursor_and_cannot_grant_discovery(self):
        self.w.s['phoneTask']=None
        self.read('Make friends on TikTok.')
        self.screen(*clip())
        t=fixtures.TikTokWorld.start(self,'browse',count=5)
        t['routine']['seen']=2
        for i in range(3):phone_tasks.block(t,self.now,'Unchanged screen')
        self.assertIsNone(resident_feed.pending(self.w,self.now))
        self.apply(goal='Meet people',next='wait')
        g=self.w.s['purpose']
        g.update(phase='plan',waited=True)
        choice=resident_feed.pending(self.w,self.now)
        self.assertIsNotNone(choice)
        self.assertNotIn('phone',self.w.choices(self.now))
        self.assertTrue(resident_feed.apply_choice(self.w,self.now,choice,dict(like=True)))
        self.assertTrue(brain.routine_allowed(self.w))
        self.run_step('tap')
        self.screen(*clip(liked=True))
        self.run_step()
        self.assertIs(t,self.w.s['phoneTask'])
        self.assertEqual(t['routine']['seen'],2)
        self.assertEqual(g['verified'],dict(like=1))
        self.assertIsNone(resident_feed.pending(self.w,self.now))
        self.screen(*clip('new'))
        g['closed']='cancelled'
        self.assertIsNone(resident_feed.pending(self.w,self.now))

    def test_failed_independent_action_preserves_owner_evidence_and_yields_to_message(self):
        self.assign()
        g=self.w.s['purpose']
        p=self.proposal(change='independent')
        purpose.apply(self.w.s,p,'space',self.now)
        purpose.rejected(self.w.s,dict(action='walk'),'blocked')
        self.assertTrue(g['independent'][-1]['failed'])
        self.assertEqual(g['goal'],'Build friendships')
        purpose.apply(self.w.s,p,'space',self.now)
        purpose.read(self.w.s,1000)
        self.assertNotIn('opportunity',g)
        self.assertEqual(g['incoming'],[1000])

    def test_imperative_does_not_settle_or_strip_the_owner_message(self):
        self.assign()
        message='Compare the layouts and choose one. The second looks good.'
        self.read(message)
        obs=self.w.observe(self.now)
        first=dict(settled=True,speechAct='completed outcome',quote='Compare the layouts and choose one.',more=True)
        second=dict(form='request',completedWords='',wholeOutcome=False)
        with patch.object(brain,'_complete',side_effect=[first,second,self.proposal(change='refine'),
                   dict(approve=True,condition='Ready')]) as infer:
            p,ok,_=brain.deliberate(dict(model='local',slot=False),obs,None,None)
        self.assertTrue(ok)
        state=json.loads(infer.call_args_list[2].args[0]['messages'][1]['content'])
        self.assertEqual(state['purpose']['incoming'],[message])
        self.assertNotIn('history',state['purpose'])
        self.assertEqual(p['change'],'refine')
        self.assertFalse(purpose.corroborated(first['quote'],dict(form='report',completedWords='completed',wholeOutcome=True)))

    def test_unexplained_remainder_cannot_close_the_assignment(self):
        g=dict(incoming=['Review and send. The first draft looks good.'])
        with self.assertRaises(ValueError):
            purpose.owner_report(g,dict(settled=True,speechAct='completed outcome',
                                         quote='Review and send.',more=False))

    def test_interrupted_navigation_preserves_cursor_but_can_reenter_app(self):
        t=fixtures.TikTokWorld.start(self,'browse',count=5)
        t['routine'].update(opened=True,routesTried=['launch','swipe-one'],watched=['one'],seen=1)
        phone_tasks.block(t,self.now,'Waiting')
        phone_tasks.interrupt(t,self.now)
        self.assertEqual(t['routine']['routesTried'],['swipe-one'])
        self.assertEqual(t['routine']['watched'],['one'])
        self.now=t['retryAt']
        self.screen(package=brain.android.ROOM)
        self.run_step('open')

    def test_existing_clip_context_survives_unstructured_followup(self):
        self.w.s['phoneTask']=None
        self.screen(*clip())
        target=resident_feed.options(self.ui)['item']
        self.read('Please consider this one too.')
        g=self.apply()
        self.assertEqual(g['targets'][str(self.w.owner_read())],target)
        self.assertNotIn('targets',purpose.context(self.w))

    def test_different_clip_cannot_inherit_owner_direction(self):
        self.w.s['phoneTask']=None
        self.screen(*clip())
        self.read('Please consider this one too.')
        self.apply(binding='current_item')
        self.screen(*clip())
        self.assertIsNotNone(resident_feed.pending(self.w,self.now))
        self.screen(*clip('different'))
        self.assertIsNone(resident_feed.pending(self.w,self.now))
        self.assertTrue(brain.stalled(dict(purpose=dict(purpose.fresh(),missingTarget=True))))

    def test_closed_path_survives_retry_and_restart_without_blocking_other_controls(self):
        task=self.assign()
        first=self.w.device.current(self.now)
        other=dict(first,package='example.other')
        a=dict(action='phone',target='back',input={})
        b=dict(action='phone',target='home',input={})
        def edge(before,action,after):
            task['proof']=dict(before=phone_tasks.fingerprint(before),at=self.now-2,
                               key=phone_tasks.input_key(action,before),verb=action['target'])
            self.assertTrue(phone_tasks.inspect(task,after,self.now))
        edge(first,a,other)
        edge(other,b,first)
        self.assertNotIn('avoidRoute',task)
        phone_tasks.block(task,self.now,'No outcome')
        task=json.loads(json.dumps(task))
        self.w.s['phoneTask']=task
        phone_tasks.resume(task,self.now+50)
        edge(first,a,other)
        edge(other,b,first)
        self.assertTrue(phone_tasks.repeats_route(task,a,first))
        self.assertFalse(phone_tasks.repeats_route(task,b,first))
        self.assertFalse(phone_tasks.repeats_route(task,a,other))
        self.assertEqual(self.w.observe(self.now)['phoneTask']['cycle'],['back','home'])
        self.assertNotIn('example.other',json.dumps(task['routeHistory']))
        edge(first,b,other)
        self.assertNotIn('avoidRoute',task)
        self.assertEqual(self.w.s['purpose']['verified'],{})

    def test_same_screen_alternate_control_and_bounded_history(self):
        task=self.assign()
        ui=self.w.device.current(self.now)
        view=phone_tasks.fingerprint(ui)
        a=dict(action='phone',target='swipe',input=dict(x=400,y=700,x2=400,y2=200))
        for i in range(100):
            phone_tasks.observe_route(task,dict(before=view,verb='swipe',key=phone_tasks.input_key(a,ui)),view)
        self.assertEqual(len(task['routeHistory']),12)
        self.assertTrue(phone_tasks.repeats_route(task,a,ui))
        self.assertFalse(phone_tasks.repeats_route(task,dict(a,input=dict(a['input'],x2=750)),ui))
        self.assertFalse(phone_tasks.repeats_route(dict(task,routine={'kind':'browse'}),a,ui))

    def test_planner_and_reviewer_see_the_same_failed_path(self):
        t=self.assign()
        g=self.w.s['purpose']
        g.update(phase='plan',next='phone')
        obs=self.w.observe(self.now)
        obs['phoneTask'].update(cycle=['back','home'],recent=['back returned to start'])
        plan=self.proposal(change='continue',next='phone')
        with patch.object(brain,'_complete',side_effect=[plan,dict(approve=True,condition='Different control')]) as infer:
            _,ok,_=brain.deliberate(dict(model='local',slot=False),obs,None,None)
        self.assertTrue(ok)
        self.assertEqual(infer.call_count,2)
        for call in infer.call_args_list:
            body=call.args[0]
            self.assertIn('closedPath',json.dumps(body['messages']))
            self.assertIn('back returned to start',json.dumps(body['messages']))
        self.assertNotIn('wait',infer.call_args_list[0].args[0]['response_format']['json_schema']['schema']['properties']['next']['enum'])

    def test_alternating_failed_alternatives_leave_owner_work_open(self):
        task=self.assign()
        g=self.w.s['purpose']
        for action in ('sit','walk','sit'):
            purpose.record_independent(g,self.proposal(next=action),self.now,'Unavailable',True)
        original=json.loads(json.dumps(g))
        obs=dict(purpose=g,available=dict(sit=[],walk=[],pose=['balance'],wait=[]))
        p=dict(next='pose',goal='Practice balance',step='Try balance',test='Stable pose')
        with patch.object(brain,'_complete',side_effect=[p,dict(approve=True,condition='Free space')]) as infer:
            _,ok,_=brain.independent_plan(dict(model='local',slot=False),obs,None)
        self.assertTrue(ok)
        body=infer.call_args_list[0].args[0]
        self.assertEqual(body['response_format']['json_schema']['schema']['properties']['next']['enum'],['pose'])
        self.assertIn(g['goal'],json.dumps(body['messages']))
        self.assertEqual(g,original)
        self.assertIs(self.w.s['phoneTask'],task)

    def test_parked_goal_guides_recall_even_with_recent_distractors(self):
        t=self.assign()
        original=self.w.s['purpose']['assignment']['goal']
        self.w.s['purpose']['goal']='Improve pirouettes' # corrupted transient hypothesis
        phone_tasks.block(t,self.now,'Unavailable')
        with patch.object(self.w.vault,'recall',return_value=[]) as recall:
            self.w.observe(self.now)
        self.assertIn(original,recall.call_args.args[0])
        self.assertNotIn('pirouettes',recall.call_args.args[0])
        self.assertEqual(t['status'],'blocked')

    def test_review_distinguishes_movement_names_from_real_observations(self):
        self.assign()
        g=self.w.s['purpose']
        obs=dict(purpose=g,available=dict(explore=['pose'],express=['wink'],wait=[]))
        selected=dict(next='explore',goal='Inspect feed',step='Name pose scroll_feed',test='A new clip')
        with patch.object(brain,'_complete',side_effect=[selected,dict(approve=False,condition='No device')]) as infer:
            _,ok,_=brain.independent_plan(dict(model='local',slot=False),obs,None)
        self.assertFalse(ok)
        review=json.loads(infer.call_args_list[-1].args[0]['messages'][1]['content'])
        self.assertNotIn('pending',review)
        self.assertEqual(list(review['available']),['explore'])
        self.assertIn('physically',review['effects']['explore'])
        self.assertIn('No phone access',review['scope'])
        self.assertEqual(g['verified'],{})

    def test_item_citation_cannot_authorize_another_item(self):
        g=dict(specificTarget=True,instructions=['Save interesting articles','Share this one'])
        output=dict(share='M2',save='none')
        with patch.object(brain,'_complete',side_effect=[output,dict(share='M2',save='M1')]):
            effects=brain.infer_effects(dict(model='local',slot=False),g,dict(save='Saved',share='Sent'),None)
        self.assertEqual(effects,dict(share='Share this one',standing_save='Save interesting articles'))

    def test_semantic_effect_contract_generalizes_across_apps(self):
        config=dict(model='local',slot=False)
        for capability,words in [('archive','File this in my old work'),('star','Mark that song as a favorite')]:
            g=dict(purpose.fresh(),instructions=[words])
            with patch.object(brain,'_complete',return_value={capability:'M1','share':'Imaginary clause'}):
                g['requiredEffects']=brain.infer_effects(config,g,{capability:'Changed visibly','share':'Sent'},None)
            self.assertEqual(g['requiredEffects'],{capability:words})
            g.update(attempts=1,tests=['Entry changed'])
            proposal=self.proposal(change='continue',result='finish',checks=[dict(passed=True,evidence='Opened the right page')])
            self.assertIn('Missing app evidence',purpose.validate(g,proposal,['phone'],None))
            for _ in range(2):
                purpose.outcome(dict(purpose=g),capability,True,source='app',target='record',operation='gesture')
            self.assertEqual(g['verified'],{capability:1})
            self.assertIsNone(purpose.validate(g,proposal,['phone'],None))

    def test_followup_does_not_hide_affordance_or_grant_other_effects(self):
        t=self.assign()
        g=self.w.s['purpose']
        t.update(package=APP,mode='tiktok',routine=dict(kind='browse',tab='For You',package=APP,seen=3))
        g.update(phase='plan',requiredEffects=dict(like='Like what you enjoy',comment='Comment on their videos'),
                 effectScope=dict(ids=g['ids'][:],package=APP))
        self.assertNotEqual(self.w.owner_read(),t['request'])
        for i in range(2):phone_tasks.block(t,self.now,'Stalled')
        choice=resident_feed.pending(self.w,self.now)
        self.assertEqual(set(choice['controls']),{'like','comment'})
        self.assertEqual(t['routine']['seen'],3)
        self.assertNotIn('phone',self.w.s.get('activity') or {})
        self.assertFalse(self.w.s['activity'])
        self.assertTrue(resident_feed.apply_choice(self.w,self.now,choice,dict(follow=True,like=False,comment='')))
        self.assertIs(self.w.s['phoneTask'],t)
        self.assertEqual(g['verified'],{})
        self.screen(*clip('second'))
        g['incoming']=[999]
        self.assertIsNone(resident_feed.pending(self.w,self.now))
        g.update(incoming=[],requiredEffects={})
        self.assertIsNone(resident_feed.pending(self.w,self.now))

    def test_preexisting_state_and_unconfirmed_input_cannot_credit_the_resident(self):
        self.assign()
        g=self.w.s['purpose']
        seen=resident_feed.pending(self.w,self.now)
        resident_feed.apply_choice(self.w,self.now,seen,dict(like=True))
        self.screen(*clip(liked=True))
        self.run_step()
        self.assertFalse(g['verified'])
        self.assertFalse(g['receipts'][-1]['verified'])
        self.assertNotIn('receipts',purpose.context(self.w))

    def test_owner_status_uses_only_effects_even_with_confident_false_draft(self):
        for counts in ({},{'like':1}):
            with patch.object(brain,'_infer',side_effect=[dict(intent='report',excerpt='How did that go?'),
                                                        dict(requested_report='assignment',draft_claims_result=True,draft_recipient='owner')]):
                answer=brain.check_message('local',{},None,dict(verified=counts),dict(status='done'),
                                           'How did that go?','I liked and commented.')
            self.assertNotIn('comment',answer)
            self.assertEqual('like' in answer,bool(counts))

    def test_only_newly_observable_effect_returns_for_consideration(self):
        t=self.assign()
        g=self.w.s['purpose']
        t.update(package=APP,mode='friendship')
        item=resident_feed.options(self.ui)['item']
        g.update(boundItem=item,phase='plan',requiredEffects=dict(like='React',comment='Discuss'),
                 effectScope=dict(ids=g['ids'][:],package=APP))
        self.screen(*(n for n in clip() if n['label']!='Like'))
        first=resident_feed.pending(self.w,self.now)
        self.assertEqual(first['controls'],['comment'])
        resident_feed.apply_choice(self.w,self.now,first,dict(comment=''))
        self.assertIsNone(resident_feed.pending(self.w,self.now))
        self.screen(*clip())
        self.assertEqual(resident_feed.pending(self.w,self.now)['controls'],['like'])
        self.w.s['attemptedEffects']={item:['like']}
        self.assertIsNone(resident_feed.pending(self.w,self.now))

    def test_retry_timer_cannot_invalidate_review_of_a_live_alternative(self):
        t=self.assign()
        g=self.w.s['purpose']
        g.update(phase='plan')
        t.update(package=APP,viewer=True,device='play',mode='tiktok',
                 routine=dict(package=APP,kind='browse',count=5,seen=3,tab='For You',switched=True))
        phone_tasks.block(t,self.now,'editor open')
        version=brain.task_version(self.w)
        self.now+=300
        self.screen(*drawer(focused=False)[:-1])
        self.assertEqual(version,brain.task_version(self.w))
        obs=self.w.observe(self.now)
        obs.update(recoveryOption=tiktok_feed.panel_option(t['routine'],self.ui),targetChanged=True)
        with patch.object(brain,'_complete',side_effect=[self.proposal(change='continue',next='device_routine'),
                          dict(approve=True,condition='no draft')]) as infer:
            _,ok,_=brain.deliberate(dict(model='local',slot=False),obs,None,None)
        self.assertTrue(ok)
        for call in infer.call_args_list:
            self.assertIn(obs['recoveryOption'],str(call.args[0]['messages']))
        self.screen(*clip())
        self.assertEqual(t['status'],'active')
        self.assertFalse(g['verified'])

    def test_old_navigation_yields_during_target_resolution(self):
        t=self.assign()
        g=self.w.s['purpose']
        t.update(viewer=True,device='play',package=APP,routine=dict(kind='browse',tab='For You',package=APP,switched=True))
        item=resident_feed.options(self.ui)['item']
        g.update(boundItem=item,phase='plan')
        self.assertFalse(brain.quick_work(self.w,self.now))
        g.update(effectScope=dict(ids=g['ids'][:],package=APP,version=3),requiredEffects={},standingEffects={'comment':'Discuss other items'})
        other=clip('green')
        for n in other:n.pop('selected',None)
        self.screen(*other)
        self.assertEqual(resident_feed.pending(self.w,self.now)['controls'],['comment'])
        self.screen(*other,node('Following',255,100,selected=True))
        self.assertIsNone(resident_feed.pending(self.w,self.now))
        t['routine'].pop('switched')
        self.screen(*other)
        self.assertIsNone(resident_feed.pending(self.w,self.now))

    def test_viewer_retry_with_new_owner_request_yields_to_current_capability(self):
        t=self.assign()
        g=self.w.s['purpose']
        t.update(viewer=True,package=APP,routine=dict(kind='browse',tab='For You',package=APP,seen=3))
        for i in range(2):phone_tasks.block(t,self.now,'Navigation failed')
        item=resident_feed.options(self.ui)['item']
        g.update(boundItem=item,phase='plan',effectScope=dict(ids=g['ids'][:],package=APP),
                 requiredEffects=dict(like='Positive reaction',comment='Comment on this'),
                 standingEffects=dict(comment='Discuss other suitable items'))
        self.w.s['reviewedClips']=[item]
        choice=resident_feed.pending(self.w,self.now)
        self.assertEqual(choice['controls'],['like','comment'])
        self.assertFalse(brain.quick_work(self.w,self.now))
        self.assertTrue(resident_feed.apply_choice(self.w,self.now,choice,dict(like=True)))
        self.run_step('tap')
        self.screen(*clip(liked=True))
        self.run_step()
        self.assertEqual(g['targetVerified'],{'like':1})
        self.assertIs(self.w.s['phoneTask'],t)
        self.screen(*clip('another'))
        self.assertEqual(resident_feed.pending(self.w,self.now)['controls'],['comment'])
        purpose.outcome(self.w.s,'comment',True,target='another',operation='other')
        self.assertEqual(purpose.missing_results(purpose.context(self.w)),['comment'])

    def test_other_app_credits_foreground_observation_once(self):
        t=self.assign()
        g=self.w.s['purpose']
        t.update(kind='open',package='org.example.editor',proof=dict(id='one',verb='open',before='launcher',at=self.now))
        self.assertEqual(list(brain.app_capabilities(t)),['open'])
        self.assertFalse(g['verified'])
        ui=dict(self.w.device.current(self.now),package='org.example.editor')
        self.assertTrue(phone_tasks.inspect(t,ui,self.now))
        for i in range(2):purpose.observe_phone(self.w.s,t)
        self.assertEqual(g['verified'],dict(open=1))
