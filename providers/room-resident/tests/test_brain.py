import io
import json
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from threading import Lock, RLock
from types import SimpleNamespace
import tempfile

import brain


class ModelTest(unittest.TestCase):
    def test_only_local_inference_with_action_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            cfg = brain.read_config(data)
            obs = {'available':{'walk':['bed'],'wait':[]},'unread':True}
            decision = {'action':'walk','target':'bed','intent':'rest'}
            reply = {'model':cfg['model'],'choices':[{'message':{'content':json.dumps(decision)}}]}
            with patch.object(brain,'SHARE',data), patch.object(brain.LOCAL,'open',
                    return_value=io.BytesIO(json.dumps(reply).encode())) as call:
                self.assertEqual(brain.choose(cfg,obs,b'eyes',b'photo'),decision)
                request = call.call_args.args[0]
            self.assertEqual(request.full_url, 'http://127.0.0.1:1234/v1/chat/completions')
            payload = json.loads(request.data)
            self.assertEqual(payload['response_format']['json_schema']['schema']['properties']['action']['enum'], ['walk','wait'])
            self.assertEqual([v['type'] for v in payload['messages'][1]['content']],['text','image_url','image_url'])
            self.assertNotIn('tools',payload)
            self.assertIsNone(brain.LocalOnly().redirect_request(None,None,None,None,None,None))


class AppearanceTest(unittest.TestCase):
    def setUp(self):
        self.cfg=dict(model='local',slot=False,vision=True,personality='')
        self.look=dict(outfit='Pink',hair='HairLoose',makeup='coral',expression='Joy')
        self.measured=dict(clothingFit=dict(status='adjusting',millimetres={'waist':dict(at=[-18,0],prefer=[0,0])}),
                           hairFit=dict(status='measured',style='HairLoose',leftFront=10,leftBack=40,
                                        rightFront=25,rightBack=25))
        self.obs=dict(self.look,**self.measured,available=dict(wait=[]),portrait=True,silk=True)
        world=SimpleNamespace(lock=RLock(),s=dict(self.look),appearance=Mock(return_value=self.measured))
        self.service=SimpleNamespace(world=world,brain={},epoch=7,fabric=[])

    def payload(self,call):
        system,user=call.args[0]['messages']
        self.assertIn('presentable',system['content'])
        self.assertIn('Stale',system['content'])
        content=user['content']
        observation=json.loads(content if isinstance(content,str) else content[0]['text'])
        for key,value in self.look.items():
            self.assertEqual(observation[key],value)
        return observation

    def test_appearance_retained_in_read_and_focused_phone_and_profile_retry(self):
        read=dict(self.obs,unread=True,available={'read':[],'wait':[]})
        phone=dict(self.obs,available={'phone':['type'],'wait':[]},previousError='Retry',
                   conversation=[dict(id=1,**{'from':'owner'},text='private message')],
                   android=dict(package='com.zhiliaoapp.musically',nodes=[]),
                   phoneTask=dict(status='active',request=1,requestText='Choose a username.'))
        with patch.object(brain.tasks,'next_step',return_value=None),patch.object(brain,'_complete',
                side_effect=[dict(action='wait'),dict(value='test_name')]) as infer:
            self.assertEqual(brain.choose(self.cfg,read)['action'],'read')
            brain.choose(self.cfg,phone,screen=b'screen')
            phone['phoneTask'].update(mode='profile_setup',profile=dict(fields=['username'],verified=[],draft=True))
            phone['android']['nodes']=[dict(label='',editable=True,focused=True,hint='username')]
            action=brain.choose(self.cfg,phone)
        self.assertEqual(action['input'],dict(text='test_name'))
        step,profile=[self.payload(call) for call in infer.call_args_list]
        for data in (step,profile):
            self.assertEqual(data['clothingFit'],self.measured['clothingFit'])
            self.assertEqual(data['hairFit'],self.measured['hairFit'])
        self.assertEqual(set(step['available']),{'phone','wait'})
        self.assertTrue(profile['previousRejected'])
        self.assertNotIn('conversation',profile)
        self.assertNotIn('android',profile)

    def test_slot_delay_and_pose_retry_refresh_fit_and_hair_at_each_inference(self):
        self.obs.update(available={'pose':['custom']},fitMotion={'id':'expired'})
        stale=dict(clothingFit=dict(status='stale',lastKnownMillimetres={'waist':{'at':[-18,0]}}),
                   hairFit=dict(status='unavailable'))
        self.obs.update(stale)
        self.service.world.appearance.side_effect=[self.measured,stale]
        pose=dict(action='pose',target='custom',intent='Private intent',text='')
        with patch.object(brain,'_complete',side_effect=[pose,dict(edits=[dict(joint='Head',angles=[0,0,8])])]) as infer:
            brain.choose(self.cfg,self.obs,b'eyes',service=self.service)
        main,retry=[self.payload(call) for call in infer.call_args_list]
        self.assertNotIn('fitMotion',main)
        self.assertEqual(main['clothingFit'],self.measured['clothingFit'])
        self.assertEqual(main['hairFit'],self.measured['hairFit'])
        self.assertEqual(retry['clothingFit'],stale['clothingFit'])
        self.assertEqual(retry['hairFit'],stale['hairFit'])
        counts=self.service.brain['appearance']
        self.assertEqual((counts['count'],counts['completed'],counts['measuredFit'],counts['measuredHair']),(2,2,1,1))
        self.assertEqual(counts['last']['kind'],'articulation')
        self.assertEqual(counts['last']['regions'],0)
        self.assertNotIn('Private intent',json.dumps(counts))

    def test_sensor_refresh_leaves_world_free_and_uses_new_style_before_thinking(self):
        w=self.service.world
        w.lock=Lock()
        self.obs.update(clothingFit={'status':'stale'},hairFit={'status':'unavailable'})
        self.look=dict(outfit='Berry',hair='HairBraid',makeup='berry',expression='Rest')
        hair=dict(self.measured['hairFit'],style='HairBraid')
        def refresh():
            self.assertTrue(w.lock.acquire(blocking=False))
            try:
                w.appearance.assert_not_called()
                w.s.update(self.look,makeupStrokes=[{},{}])
                w.appearance.return_value=dict(self.measured,hairFit=hair)
            finally:
                w.lock.release()
        self.service.sense_ready=Mock(side_effect=refresh)
        with patch.object(brain,'_complete',return_value=dict(action='wait')) as model:
            brain.choose(self.cfg,self.obs,service=self.service)
        self.service.sense_ready.assert_called_once_with()
        prompt=self.payload(model.call_args)
        self.assertEqual(prompt['hairFit'],hair)
        self.assertEqual(prompt['clothingFit'],self.measured['clothingFit'])
        self.assertEqual(prompt['makeupStrokeCount'],2)
        self.assertEqual(prompt['outfitDescription'],brain.performance.WARDROBE['Berry'])

    def test_sensor_timeout_keeps_only_last_known_readings_and_continues(self):
        self.service.sense_ready=Mock(return_value=False)
        stale=dict(clothingFit=dict(status='stale',ageSeconds=7,lastKnownMillimetres={'waist':{'at':[-10,0]}}),
                   hairFit=dict(status='unavailable',ageSeconds=7,lastMeasured=self.measured['hairFit']))
        self.service.world.appearance.return_value=stale
        with patch.object(brain,'_complete',return_value=dict(action='wait')) as model:
            brain.choose(self.cfg,self.obs,service=self.service)
        self.service.sense_ready.assert_called_once_with()
        model.assert_called_once()
        prompt=self.payload(model.call_args)
        guide=model.call_args.args[0]['messages'][0]['content']
        for field in ('lastKnownMillimetres','lastMeasured','ageSeconds'):
            self.assertIn(field,guide)
        for field in stale:
            self.assertEqual(prompt[field],stale[field])
        counts=self.service.brain['appearance']
        self.assertEqual((counts['completed'],counts['measuredFit'],counts['measuredHair']),(1,0,0))

    def test_failed_model_request_and_background_motion_do_not_cancel_other_work(self):
        self.service.world.s['silk']=True
        self.service.world.comfort_turn=Mock(return_value=True)
        with patch.object(brain,'_complete',side_effect=TimeoutError),self.assertRaises(TimeoutError):
            brain.choose(self.cfg,self.obs,service=self.service)
        counts=self.service.brain['appearance']
        self.assertEqual((counts['count'],counts['completed']),(1,0))
        self.assertTrue(counts['last']['adjusting'])
        self.service.stop=Mock()
        self.service.stop.wait.side_effect=[False,True]
        with patch.object(brain,'routine_turn') as routine:
            brain.shortcuts(self.service)
        routine.assert_called_once()
        self.service.world.comfort_turn.assert_called_once()
        self.assertEqual(self.service.epoch,7)

    def test_reach_and_inference_can_start_on_the_same_world_tick(self):
        from world import World
        with tempfile.TemporaryDirectory() as folder:
            data=Path(folder)
            w=World(data/'room.sqlite',92.,silk=True)
            try:
                for now in range(96,101):
                    w.tick(now)
                    self.assertTrue(w.fit.report(w.s,dict(clock=w.s['clock'],actionId='',held=False,
                                    outfit=w.s['outfit'],offsets={'left_strap':[-25,12]}),now))
                svc=SimpleNamespace(world=w,data=data,cycle=Mock(),brain={},stop=Mock(),epoch=4,
                                    fabric=[],eye_revision=None)
                svc.stop.wait.side_effect=[False,True]
                svc.stop.is_set.return_value=False
                step=dict(action='walk',target='rug',intent='Practice',text='')
                w.s['purpose']=dict(brain.purpose.fresh(),phase='act',next='walk',goal='Practice')
                with patch.object(brain,'SHARE',data),patch.object(brain.time,'time',return_value=100.), \
                        patch('thought_budget.measure',return_value=(16384,1000)), \
                        patch.object(brain,'_complete',return_value=step) as model:
                    brain.loop(svc)
                model.assert_called_once()
                self.assertTrue(svc.brain['appearance']['last']['adjusting'])
                self.assertEqual(svc.epoch,4)
                self.assertEqual(w.fit.motion['target'],'left_strap')
                self.assertEqual(w.s['activity']['action'],'walk')
                # Autonomous physical actions are recorded by their real world receipt, not a legacy BPMN token.
                svc.cycle.record.assert_not_called()
                svc.cycle.ready.assert_not_called()
                self.assertIsNotNone(w.s['activity'])
            finally:
                w.db.close()


class CoachTest(unittest.TestCase):
    def setUp(self):
        self.config=dict(model='local',slot=False,vision=False,personality='')
        self.owner={'id':7,'from':'owner','text':'Check my phone task.'}
        self.coach={'id':8,'from':'coach','text':'Practice tree for 8 seconds'}
        self.obs=dict(available={'practice':['tree'],'dance':['Steps'],'remove':[],'text':[]},
                      last='read',lastOutcome=dict(action='read',ok=True),readThrough=8,
                      ownerReadThrough=7,conversation=[self.owner,self.coach])

    def test_coaching_starts_practice_only_after_read_and_preserves_speaker(self):
        step=brain.choose({},self.obs)
        self.assertEqual((step['action'],step['target'],step['seconds']),('practice','tree',8))
        self.assertIn('Routine Coach',step['intent'])
        self.assertIsNone(brain.directed_movement(dict(self.obs,readThrough=7)))
        self.assertIsNone(brain.directed_movement(dict(self.obs,unread=True)))
        self.coach['text']='Perform Steps'
        self.assertEqual(brain.choose({},self.obs)['action'],'dance')
        self.coach['text']='Remove makeup'
        self.assertIsNone(brain.directed_movement(self.obs))

    def test_chat_and_pose_correction_use_the_actual_sender(self):
        self.coach['text']='Owner: tilt your head'
        self.obs.update(available={'pose':['custom']},portrait=True)
        pose=dict(action='pose',target='custom',intent='Tilt my head',text='')
        with patch.object(brain,'_complete',side_effect=[pose,dict(edits=[dict(joint='Head',angles=[0,0,8])])]) as infer:
            brain.choose(self.config,self.obs)
        chat,retry=[call.args[0]['messages'] for call in infer.call_args_list]
        self.assertIn('Routine Coach',chat[0]['content'])
        self.assertEqual(json.loads(chat[1]['content'])['conversation'],[self.owner,self.coach])
        self.assertEqual(json.loads(retry[1]['content'])['recentRequest'],
                         {'from':'coach','text':self.coach['text']})

    def test_coach_does_not_redirect_an_active_phone_task(self):
        self.obs['available'].update(phone=['home'],wait=[])
        self.obs['phoneTask']=dict(status='active',request=7,requestText=self.owner['text'])
        wait=dict(action='wait',target='',intent='Wait for the current app',text='')
        with patch.object(brain,'_complete',return_value=wait) as infer:
            self.assertEqual(brain.choose(self.config,self.obs)['action'],'wait')
        step=json.loads(infer.call_args.args[0]['messages'][1]['content'])
        self.assertEqual(step['conversation'],[self.owner])
        self.assertEqual(self.obs['conversation'],[self.owner,self.coach])

class ReviewRecovery(unittest.TestCase):
    def test_truncation_rechecks_same_proposal_even_when_prefix_is_valid(self):
        import purpose
        def response(reason,approved):
            choice=dict(finish_reason=reason,message=dict(content=json.dumps(dict(approve=approved,condition='Check result'))))
            return io.BytesIO(json.dumps(dict(choices=[choice])).encode())
        body=dict(model='local',max_tokens=100,response_format=dict(json_schema=dict(schema=purpose.CHECK_SCHEMA)))
        with patch.object(brain.LOCAL,'open',side_effect=[response('length',True),response('stop',False)]) as call:
            review=brain._infer(body,{},'Review',dict(proposal={'next':'walk'}),'preflight',None)
        self.assertFalse(review['approve'])
        initial,retry=[json.loads(c.args[0].data) for c in call.call_args_list]
        self.assertEqual(initial['messages'][1],retry['messages'][1])
        self.assertGreater(retry['max_tokens'],initial['max_tokens'])

    def test_malformed_review_has_bounded_recovery_and_no_implicit_approval(self):
        import purpose
        body=dict(model='local',max_tokens=100,response_format=dict(json_schema=dict(schema=purpose.CHECK_SCHEMA)))
        error=json.JSONDecodeError('unfinished','',0)
        with patch.object(brain,'_complete',side_effect=error) as complete:
            with self.assertRaises(json.JSONDecodeError):
                brain._infer(body,{},'Review',{},'preflight',None)
        self.assertEqual(complete.call_count,2)


class CompactPlanTests(unittest.TestCase):
    def fixture(self):
        import copy
        controls=[dict(index=i,label="Control "+str(i),x=i*20,y=700,editable=False,
                       focused=False,clickable=True,selected=(i==7)) for i in range(48)]
        controls[0].update(editable=True,focused=True,hint="Distinct hint")
        goal="Ask the intended friend a personal question"
        purpose_state=dict(goal=goal,assignment=dict(goal=goal,ids=[93]),instructions=[goal],
            constraints=["Keep the conversation natural"],later=["Watch her video","Discover other friends"],
            completionCriteria=["Observed delivery"],tests=["Observed delivery"],recipientScope={"label":"Friend"},
            verified={"message":1},requiredEffects={"message":goal},effectAuthority={"message":goal},
            events=[str(i) for i in range(10)],trace=[{"action":str(i)} for i in range(10)])
        state=dict(purpose=purpose_state,device=dict(controls=controls,package="org.example.chat"),
            navigationControls=controls[1:],proposal=dict(operation="phone/tap",controlIndex=7,operationInput={}),
            externalConversation={"thread":"Friend","items":[{"author":"other","content":"Hello"}]},
            memories=[{"title":"Relevant memory"}],composerState={"status":"unbound","text":"stale"},
            deliveryPending={"key":"receipt"})
        body=dict(model="local",max_tokens=650,response_format={"type":"json_schema","json_schema":{"schema":{"type":"object"}}},
            messages=[dict(role="system",content="Preserve exact assignment."),
                      dict(role="user",content=[dict(type="text",text=json.dumps(state)),
                          dict(type="image_url",image_url={"url":"data:image/jpeg;base64,AAAA"})])])
        return state,body

    def test_compact_plan_keeps_exact_original_and_all_controls(self):
        import copy
        state,body=self.fixture();original=copy.deepcopy(body)
        result=brain._compact_planning(body)
        self.assertEqual(body,original)
        self.assertEqual(result["response_format"],body["response_format"])
        self.assertEqual(result["messages"][1]["content"][1:],body["messages"][1]["content"][1:])
        actual=json.loads(result["messages"][1]["content"][0]["text"])
        self.assertNotIn("navigationControls",actual)
        self.assertEqual(actual["navigationControlIndices"],list(range(1,48)))
        for k,v in state["purpose"].items():
            if k!="tests":self.assertEqual(actual["purpose"][k],v,k)
        for k in ("proposal","externalConversation","memories","composerState","deliveryPending"):
            self.assertEqual(actual[k],state[k],k)
        for old,new in zip(state["device"]["controls"],actual["device"]["controls"]):
            for k,v in old.items():
                self.assertEqual(new.get(k,False) if k in ("editable","focused","clickable") else new.get(k),v,k)
        self.assertLess(len(result["messages"][1]["content"][0]["text"]),len(body["messages"][1]["content"][0]["text"])*.68)
        retry=json.loads(brain._compact_planning(result,retry=True)["messages"][1]["content"][0]["text"])
        self.assertEqual(retry["purpose"]["events"],state["purpose"]["events"][-4:])
        self.assertEqual(retry["purpose"]["trace"],state["purpose"]["trace"][-4:])
        self.assertEqual(retry["purpose"]["later"],state["purpose"]["later"])

    def test_plan_and_review_overflow_retries_once_with_same_evidence(self):
        from urllib.error import HTTPError
        import model_log
        _,body=self.fixture()
        for kind in ("plan","preflight"):
            error=HTTPError("http://local",400,"context overflow",{},None);error.context_overflow=True
            token=model_log.context.set((None,kind))
            try:
                with patch.object(model_log,"complete",side_effect=[error,{"result":"proceed"}]) as call:
                    self.assertEqual(brain._complete(body,{}),{"result":"proceed"})
                self.assertEqual(call.call_count,2)
                first,second=[json.loads(c.args[1].data) for c in call.call_args_list]
                self.assertEqual(first["response_format"],second["response_format"])
                self.assertEqual(first["messages"][1]["content"][1:],second["messages"][1]["content"][1:])
                self.assertEqual(json.loads(second["messages"][1]["content"][0]["text"])["proposal"],{"operation":"phone/tap","controlIndex":7,"operationInput":{}})
                with patch.object(model_log,"complete",side_effect=[error,error]) as call:
                    with self.assertRaises(HTTPError):brain._complete(body,{})
                self.assertEqual(call.call_count,2)
            finally:model_log.context.reset(token)

class SelectiveReasoningTests(unittest.TestCase):
    def body(self,name):
        return dict(model='local',reasoning_effort='none',max_tokens=650,
                    response_format=dict(json_schema=dict(name=name)),
                    messages=[dict(role='system',content='Test guide'),dict(role='user',content='Exact data')])
    def test_only_planning_and_semantic_intake_think(self):
        for name,kind in [('plan','plan'),('owner_report','owner_report'),('ordered_owner_intake','owner_report')]:
            body=self.body(name)
            selected=brain.selective_reasoning_body(body,kind)
            self.assertEqual(selected['reasoning_effort'],'low')
            self.assertEqual(selected['max_tokens'],1162)
            self.assertEqual(selected['messages'][1],body['messages'][1])
            self.assertEqual(body['reasoning_effort'],'none')
        for name,kind in [('conversation_view','conversation_view'),('preflight','preflight'),('owner_dialogue_route','owner_report'),('action','decision')]:
            body=self.body(name)
            self.assertIs(brain.selective_reasoning_body(body,kind),body)
    def test_budget_exhaustion_falls_back_once_without_losing_original_input(self):
        from unittest.mock import patch
        body=self.body('plan')
        with patch.object(brain,'_complete',side_effect=[brain.TruncatedResponse('budget'),{'result':'proceed'}]) as call:
            self.assertEqual(brain.complete_deliberation(body,{},'plan'),{'result':'proceed'})
        self.assertEqual(call.call_args_list[0].args[0]['reasoning_effort'],'low')
        self.assertEqual(call.call_args_list[1].args[0],body)
    def test_rejected_effort_uses_default_thinking_not_global_disable(self):
        from unittest.mock import patch
        from urllib.error import HTTPError
        err=HTTPError('http://local',400,'unsupported',{},None);err.reasoning_rejected=True
        body=self.body('plan')
        with patch.object(brain,'_complete',side_effect=[err,{'result':'proceed'}]) as call:
            self.assertEqual(brain.complete_deliberation(body,{},'plan'),{'result':'proceed'})
        self.assertNotIn('reasoning_effort',call.call_args_list[1].args[0])
        self.assertEqual(call.call_args_list[1].args[0]['max_tokens'],1162)
