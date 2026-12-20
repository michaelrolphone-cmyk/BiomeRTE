import io
import json
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from threading import RLock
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
                side_effect=[dict(action='read'),dict(action='wait'),dict(value='test_name')]) as infer:
            brain.choose(self.cfg,read)
            brain.choose(self.cfg,phone,screen=b'screen')
            phone['phoneTask'].update(mode='profile_setup',profile=dict(fields=['username'],verified=[],draft=True))
            phone['android']['nodes']=[dict(label='',editable=True,focused=True,hint='username')]
            action=brain.choose(self.cfg,phone)
        self.assertEqual(action['input'],dict(text='test_name'))
        request,step,profile=[self.payload(call) for call in infer.call_args_list]
        for data in (request,step,profile):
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
                step=dict(action='walk',target='rug',intent='Practice',text='')
                with patch.object(brain,'SHARE',data),patch.object(brain.time,'time',return_value=100.), \
                        patch.object(brain,'_complete',return_value=step) as model:
                    brain.loop(svc)
                model.assert_called_once()
                self.assertTrue(svc.brain['appearance']['last']['adjusting'])
                self.assertEqual(svc.epoch,4)
                self.assertEqual(w.fit.motion['target'],'left_strap')
                self.assertEqual(w.s['activity']['action'],'walk')
                svc.cycle.record.assert_called_once_with(w.s['activity'])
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
