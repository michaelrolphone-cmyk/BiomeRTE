import copy
import json
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock
import unittest
from pathlib import Path
from unittest.mock import patch
import brain
import phone_control as android
import phone_tasks as tasks
import purpose
from world import World

def node(label,x=500,y=500,**kw):
    return dict(label=label,x=x,y=y,**kw)

class OpenResident(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.w=World(Path(d.name)/'room.sqlite',0,portrait=True)
        self.addCleanup(self.w.db.close)
        self.w.autonomous_resident=True
        self.w.s['phoneHeld']=True
        self.now=2
        self.screen('org.example.social',node('Like',700,800,clickable=True),node('Feed',200,900))
        g=dict(purpose.fresh(),goal='Make friends',assignment=dict(goal='Make friends',ids=[1]),ids=[1],
               scheduler=dict(exclusive=True),phase='plan',requiredEffects={'message':'make friends'})
        self.w.s['purpose']=g
        self.w.s['phoneTask']=dict(tasks.fresh(self.now,'Old message',package='org.example.social',request=1),mode='general',directed=True,
            pendingSubmission=dict(operation='old-send',key='old-hash',request=1,package='org.example.social'),
            uncertainSubmission=dict(key='old-hash',package='org.example.social'))
    def screen(self,pkg,*nodes,**extra):
        self.now+=2
        self.ui=dict(view=format(self.now,'064x'),device='play',apps=['org.example.social','org.example.art',android.ROOM],
                     package=pkg,internet=True,nodes=list(nodes),canReplace=True,**extra)
        self.assertIsNone(self.w.handset(self.ui,self.now)['command'])
    def test_all_real_room_and_app_choices_available_despite_active_goal_and_pending(self):
        o=self.w.observe(self.now)
        self.assertIn('phone',o['available'])
        self.assertIn('walk',o['available'])
        self.assertIn('pose',o['available'])
        self.assertIn('memory',o['available'])
        with patch.object(brain,'_complete',return_value=dict(action='walk',target='bed',intent='Rest and reflect',text='',goals=['Make friends','Rest'])) as infer:
            d=brain.choose(dict(model='local',slot=False,vision=False,personality=''),o,autonomous=True)
        self.assertEqual(infer.call_count,1)
        body=infer.call_args.args[0]
        self.assertEqual(body['reasoning_effort'],'minimal')
        self.assertNotIn('max_tokens',body)
        actions=[a for v in body['response_format']['json_schema']['schema']['properties']['operation']['oneOf'] for a in v['properties']['action']['enum']]
        self.assertIn('phone',actions);self.assertIn('pose',actions);self.assertIn('walk',actions)
        self.assertNotIn('Do not start another goal',body['messages'][0]['content'])
        self.assertNotIn('approved next step',body['messages'][0]['content'])
        self.assertEqual(d['action'],'walk')
        self.w.begin(d,self.now,resident=True)
        self.assertEqual(self.w.s['activity']['action'],'walk')
        self.assertTrue(self.w.s['phoneTask']['pendingSubmission'])
    def test_non_owner_social_action_reaches_real_bridge_and_archives_uncertain_feedback(self):
        d=dict(action='phone',target='tap',view=self.ui['view'],input=dict(x=700,y=800),intent='I enjoyed that',text='')
        uid=self.w.begin(d,self.now,resident=True)
        self.now+=2
        cmd=self.w.handset(self.ui,self.now)['command']
        self.assertEqual(cmd['id'],uid)
        self.assertEqual(cmd['input'],{'x':700,'y':800})
        self.assertNotIn('pendingSubmission',self.w.s['phoneTask'])
        self.assertTrue(self.w.s['phoneTask']['residentAutonomous'])
        self.assertEqual(self.w.s['residentSubmissionHistory'][0]['operation'],'old-send')
        self.w.ack(dict(id=uid,ok=True),self.now)
        self.screen('org.example.social',node('Unlike',700,800,clickable=True))
        self.assertFalse(self.w.s['activity'])
        self.assertTrue(any(x.get('operation')==uid for x in self.w.s['residentMind']['observations']))
    def test_owner_messages_and_goals_are_advisory_and_never_destroyed(self):
        self.w.s['purpose']['incoming']=[2,3]
        purpose.resident_intake(self.w.s)
        mind=self.w.s['residentMind']
        self.assertEqual(mind['ownerInputs'],[2,3])
        self.assertIn('Make friends',mind['goals'])
        self.assertEqual(self.w.s['purpose']['assignment']['ids'],[1])
        self.assertNotIn('checkedOperation',self.w.s['purpose'])
    def test_private_room_and_external_app_destinations_are_distinct(self):
        o=self.w.observe(self.now)
        cfg=dict(model='local',slot=False,vision=False,personality='')
        with patch.object(brain,'_complete',return_value=dict(action='room_message',target='Room chat',intent='Say hello',text='Hello')):
            self.assertEqual(brain.choose(cfg,o,autonomous=True)['action'],'text')
        with patch.object(brain,'_complete',return_value=dict(action='room_message',target='Friend on another app',intent='Chat',text='Hi')):
            with self.assertRaisesRegex(ValueError,'external friends'):
                brain.choose(cfg,o,autonomous=True)
        self.assertIn('room_message',brain.resident_context(o)['available'])
        self.assertIn('phone',brain.resident_context(o)['available'])
        self.assertNotIn('text',brain.resident_context(o)['available'])

    def test_parallel_decisions_attempt_the_world_and_conflicts_return_feedback(self):
        self.w.s['residentMind']=dict(goals=['Explore the room','Practice a pose','Make friends','Try a new app'])
        with self.w.db:
            self.w.db.execute("INSERT INTO messages(sender,body,stamp) VALUES('owner','Please read this',?)",(self.now,))
        stop=threading.Event();release=threading.Event();entered=threading.Event();topics=[];guard=threading.Lock()
        service=SimpleNamespace(world=self.w,data=Path('/tmp'),
            cycle=Mock(),brain={},stop=stop,epoch=1,fabric=[],eye_revision=None,display=lambda now:None)
        def decide(config,obs,**kwargs):
            bundle=kwargs['refresh']();kwargs['on_dispatch'](bundle);obs=bundle['observation']
            with guard:
                topics.append(obs['thoughtLane'])
                if len(topics)>=4:entered.set()
            release.wait(5)
            return dict(action='walk',target='bed',intent='Try lane '+str(obs['thoughtLane']),text='')
        with patch.object(brain,'resident_parallel_capacity',return_value=4),patch.object(brain,'choose',side_effect=decide):
            worker=threading.Thread(target=brain.loop,args=(service,),daemon=True);worker.start()
            try:
                self.assertTrue(entered.wait(6),'Four decisions must be in flight before any returns')
                self.assertEqual(len(set(topics[:4])),4)
                self.assertEqual(len(service.brain['threads']),4)
                self.assertEqual({t['slot'] for t in service.brain['threads']},set(topics[:4]))
                self.assertTrue(all(t['status']=='thinking' for t in service.brain['threads']))
                self.assertEqual(service.brain['threads'][0]['depth'],'quick')
                self.assertFalse(service.brain['threads'][0]['reasoning'])
                self.assertTrue(all(t['reasoning'] for t in service.brain['threads'][1:]))
                self.assertEqual([t['depth'] for t in service.brain['threads']],['quick','reflect','critical','deep'])
                self.assertEqual(self.w.s['readThrough'],0)
                release.set()
                for _ in range(60):
                    with self.w.lock:history=list(self.w.s.get('residentMind',{}).get('decisions',[]))
                    if len(history)>=4:break
                    time.sleep(.05)
                self.assertGreaterEqual(len(history),4)
                self.assertEqual(self.w.s['readThrough'],1)
                self.assertEqual(self.w.s['residentMind']['ownerInputs'],[1])
                self.assertTrue(any(x.get('result')=='started' for x in history))
                self.assertTrue(any(x.get('result')=='not executed' and 'currently' in x.get('feedback','') for x in history))
            finally:
                release.set();stop.set();worker.join(5)

    def test_incoming_room_messages_are_perceived_without_read_action(self):
        with self.w.db:
            self.w.db.execute("INSERT INTO messages(sender,body,stamp) VALUES('owner','A new thought',?)",(self.now,))
            self.w.db.execute("INSERT INTO messages(sender,body,stamp) VALUES('coach','Something else',?)",(self.now,))
        o=self.w.observe(self.now)
        self.assertEqual([m['text'] for m in o['incomingMessages']],['A new thought','Something else'])
        self.assertNotIn('read',o['available'])
        with patch.object(brain,'_complete',return_value=dict(action='walk',target='bed',intent='Rest',text='')) as infer:
            brain.choose(dict(model='local',slot=False,vision=False,personality=''),o,autonomous=True)
        body=infer.call_args.args[0]
        content=body['messages'][-1]['content']
        if isinstance(content,list):content=content[0]['text']
        metadata=json.loads(content)['incomingMessages']
        self.assertEqual([m['id'] for m in metadata],[m['id'] for m in o['incomingMessages']])
        self.assertTrue(all(m['channel']=='room' and 'text' not in m for m in metadata))
        received=o['incomingMessages']
        self.assertEqual([m['role'] for m in body['messages'][1:-1]],['user','user'])
        self.assertEqual([m['content'].split('\n',1)[1] for m in body['messages'][1:-1]],[m['text'] for m in received])
        self.assertEqual(self.w.s['readThrough'],0)
        with self.w.db:
            self.w.db.execute("INSERT INTO messages(sender,body,stamp) VALUES('owner','Arrived later',?)",(self.now,))
            self.w.acknowledge_room_observation(received)
            self.assertEqual(self.w.s['readThrough'],2)
            self.assertEqual(self.w.s['residentMind']['ownerInputs'],[1])
            newer=self.w.pending_room_messages()
            self.assertEqual([m['text'] for m in newer],['Arrived later'])
            self.w.acknowledge_room_observation(newer)
            self.w.acknowledge_room_observation(received)
            self.assertEqual(self.w.s['readThrough'],3)
            self.assertEqual(self.w.s['residentMind']['ownerInputs'],[1,3])

    def test_resident_thought_uses_native_context_and_never_retries_without_reasoning(self):
        body=dict(model='local',max_tokens=900,reasoning_effort='minimal',
            response_format=dict(json_schema=dict(name='decision')),
            messages=[dict(role='system',content='You are Sophia.'),dict(role='user',content='Observe')])
        with patch.object(brain,'_complete',return_value={'action':'wait'}) as call:
            self.assertEqual(brain.complete_deliberation(body,{},'resident_decision'),{'action':'wait'})
            self.assertEqual(call.call_count,1)
            self.assertNotIn('max_tokens',call.call_args.args[0])
            self.assertEqual(call.call_args.args[0]['reasoning_effort'],'minimal')
        for error in (brain.TruncatedResponse('actual model context limit'),json.JSONDecodeError('invalid','',0)):
            with patch.object(brain,'_complete',side_effect=error) as call:
                with self.assertRaises(type(error)):
                    brain.complete_deliberation(body,{},'resident_decision')
                self.assertEqual(call.call_count,1)
        self.assertEqual(body['max_tokens'],900)

    def test_android_action_and_receipt_without_phone_held(self):
        self.w.s['phoneHeld']=False
        self.w.s['posture']='lying'
        o=self.w.observe(self.now)
        self.assertIn('phone',o['available'])
        self.assertIn('android',o)
        with patch.object(brain,'_complete',return_value=dict(action='phone',target='tap',intent='Try the control',text='',input={'x':700,'y':800})):
            d=brain.choose(dict(model='local',slot=False,vision=False,personality=''),o,autonomous=True)
        d['view']=self.ui['view']
        uid=self.w.begin(d,self.now,resident=True)
        self.now+=2
        cmd=self.w.handset(self.ui,self.now)['command']
        self.assertEqual(cmd['id'],uid)
        self.assertEqual(cmd['input'],{'x':700,'y':800})
        self.w.ack(dict(id=uid,ok=True),self.now)
        self.assertFalse(self.w.s['phoneHeld'])
        self.assertFalse(self.w.s['activity'])
        self.w.autonomous_resident=False
        self.assertNotIn('phone',self.w.choices(self.now))

    def test_editor_operation_survives_delayed_receipt(self):
        self.screen('org.example.art',node('Neutral editor',editable=True,focused=True,editorState='text',textUnits=14),surface='a'*64)
        d=dict(action='phone',target='type',view=self.ui['view'],input=dict(text='Neutral ✨'),intent='Private editor test',text='')
        uid=self.w.begin(d,self.now,resident=True)
        self.now+=2
        self.assertEqual(self.w.handset(self.ui,self.now)['command']['id'],uid)
        self.now+=180
        self.w.tick(self.now)
        self.assertEqual(self.w.s['activity']['id'],uid)
        self.w.ack(dict(id=uid,ok=False,uncertain=True,error='Transport disconnected; result unknown'),self.now)
        self.assertTrue(self.w.s['lastOutcome']['uncertain'])
        self.assertNotIn('failed',self.w.s['last'])
        self.assertIsNone(self.w.s['activity'])
        self.assertEqual(self.w.s['phoneTask']['proof']['id'],uid)

    def test_resident_depth_modes_and_advisory_suggestions(self):

        self.w.s['residentMind']=dict(focus='Prior shared intent',goals=['A','B','C','D'],
            thoughtSuggestions=[dict(topic='Invent a routine',depth='deep'),dict(topic='Check a question',depth='reflect'),dict(topic='Notice the light',depth='quick')])
        proposals=copy.deepcopy(self.w.s['residentMind']['thoughtSuggestions'])
        plan=brain.resident_attention_plan(proposals,{}, {},4)
        self.assertEqual(plan,[(0,'','quick',None),(1,'Invent a routine','deep',None),(2,'Check a question','reflect',None),(3,'Notice the light','quick',None)])
        self.assertEqual(proposals,[])
        # No completed proposal can restart itself, and the rapid lane remains independent.
        self.assertEqual(brain.resident_attention_plan(proposals,{'one':1,'two':2,'three':3},{'one':'Invent a routine','two':'Check a question','three':'Notice the light'},4),[(0,'','quick',None)])
        self.assertEqual(brain.resident_attention_plan(proposals,{}, {},4),[(0,'','quick',None),(1,'','reflect',None),(2,'','critical',None),(3,'','deep',None)])
        cfg=dict(model='local',slot=False,vision=False,personality='')
        for depth,effort,budget in [('quick','none',0),('reflect','minimal',256),('critical','minimal',768),('deep','low',2048)]:
            o=self.w.observe(self.now);o.update(attention='Independent topic',thinkingDepth=depth,thoughtLane=2)
            with patch.object(brain,'_complete',return_value=dict(action='walk',target='bed',intent='Rest',text='',thoughtSuggestions=[dict(topic='Another idea',depth='deep')])) as infer:
                d=brain.choose(cfg,o,autonomous=True)
            request=infer.call_args.args[0]
            self.assertEqual(request['reasoning_effort'],effort)
            self.assertEqual(request['thinking_budget_tokens'],budget)
            self.assertNotIn('max_tokens',request)
            self.assertEqual(infer.call_count,1)
            self.assertIn('phone',[a for v in request['response_format']['json_schema']['schema']['properties']['operation']['oneOf'] for a in v['properties']['action']['enum']])
            self.assertEqual(d['thoughtSuggestions'][0]['topic'],'Another idea')
            context=request['messages'][1]['content']
            if isinstance(context,list):context=context[0]['text']
            context=json.loads(context)
            self.assertEqual(context['thinkingDepth'],depth)
            self.assertNotIn('focus',context['residentMind'])
            self.assertNotIn('lastDecisionIntent',context['residentMind'])
            self.assertNotIn('attentions',context['residentMind'])
            self.assertNotIn('thoughtSuggestions',context['residentMind'])

    def test_initial_tiers_and_resident_selected_reasoning_budget(self):
        plan=brain.resident_attention_plan([],{}, {},4)
        self.assertEqual([x[2] for x in plan],['quick','reflect','critical','deep'])
        seeded=brain.resident_attention_plan([dict(topic='A',depth='quick'),dict(topic='B',depth='reflect')],{}, {},4,seed_depths=True)
        self.assertEqual([x[2] for x in seeded],['quick','reflect','critical','deep'])
        o=self.w.observe(self.now);o.update(thinkingDepth='critical',thoughtLane=3,requestedReasoningTokens=921)
        with patch.object(brain,'_complete',return_value=dict(action='wait',target='',intent='Think',text='')) as infer:
            brain.choose(dict(model='local',slot=False,vision=False,personality=''),o,autonomous=True)
        self.assertEqual(infer.call_args.args[0]['thinking_budget_tokens'],921)
        self.assertNotIn('max_tokens',infer.call_args.args[0])

    def test_compact_context_preserves_history_in_store_not_in_prompt(self):
        self.w.s['residentMind']=dict(goals=['Find something interesting'],focus='Old expression fixation',
            decisions=[dict(intent='Repeating old plan',action='express') for _ in range(30)],
            observations=[dict(action='express',observation='Face adjusted') for _ in range(12)])
        o=self.w.observe(self.now);o.update(attention='Learn something new',thinkingDepth='quick',thoughtLane=1)
        persona='A playful, curious persona.'
        with patch.object(brain,'_complete',return_value=dict(operation=dict(action='phone',target='tap',input=dict(x=700,y=800)),intent='See the result')) as infer:
            d=brain.choose(dict(model='local',slot=False,vision=False,personality=persona),o,autonomous=True)
        self.assertEqual(d['action'],'phone')
        self.assertEqual(d['input'],{'x':700,'y':800})
        req=infer.call_args.args[0]
        self.assertIn(persona,req['messages'][0]['content'])
        self.assertNotIn('Quietly notice your outfit',req['messages'][0]['content'])
        self.assertNotIn('Pelvis, Spine, Chest',req['messages'][0]['content'])
        self.assertLess(len(req['messages'][0]['content']),1800)
        payload=json.loads(req['messages'][1]['content'])
        self.assertNotIn('decisions',payload['residentMind'])
        self.assertNotIn('focus',payload['residentMind'])
        self.assertEqual(len(payload['actionFeedback']),1)
        self.assertEqual(payload['actionFeedback'][0]['count'],12)
        self.assertEqual(len(self.w.s['residentMind']['decisions']),30)
        self.assertIn('Find something interesting',payload['residentMind']['goals'])
        self.assertEqual(infer.call_count,1)

    def test_action_variants_separate_native_arguments(self):
        import resident_interface
        o=brain.resident_context(self.w.observe(self.now))
        # This fixture otherwise has the basic portrait rig rather than
        # the deployed Silk rig; exercise its actual exposed expression shape.
        o['available']['express']=['Joy','custom'];o['lipRig']=True
        spec=resident_interface.schema(o['available'],o)
        variants=spec['properties']['operation']['oneOf']
        self.assertEqual({a for v in variants for a in v['properties']['action']['enum']},set(o['available']))
        expr=next(v for v in variants if v['properties']['action']['enum']==['express'])
        self.assertIn('faceChannels',expr['properties'])
        self.assertNotIn('text',expr['properties'])
        self.assertNotIn('note',expr['properties'])
        self.assertNotIn('makeupLayers',expr['properties'])
        tap=next(v for v in variants if v['properties']['action']['enum']==['phone'] and 'tap' in v['properties']['target']['enum'])
        self.assertNotIn('text',tap['properties'])
        self.assertEqual(set(tap['properties']['input']['properties']),{'x','y'})
        msg=next(v for v in variants if v['properties']['action']['enum']==['room_message'])
        self.assertEqual(set(msg['required']),{'action','text'})
        self.assertNotIn('target',msg['properties'])
        self.assertEqual(resident_interface.decode(dict(operation=dict(action='room_message',text='Hello')))['text'],'Hello')
        expr=resident_interface.decode(dict(operation=dict(action='express',target='custom',faceChannels=[dict(channel='smileR',value=.3)])))
        self.assertEqual(expr['faceChannels'],{'smileR':.3})

    def test_real_payment_and_private_device_boundary(self):
        self.screen('org.example.social',node('Buy now',700,800,clickable=True))
        with self.assertRaises(ValueError):
            self.w.begin(dict(action='phone',target='tap',view=self.ui['view'],input=dict(x=700,y=800),intent='Buy',text=''),self.now,resident=True)
        self.assertFalse(self.w.s['activity'])
        # Separate content creation/interaction is not an owner-word matching whitelist.
        for label in ('Send','Post','Follow','Comment','Like'):
            self.assertTrue(android.resident_effect_safe(dict(package='org.example.social',nodes=[node(label,700,800)],physical=False,sensitive=False),'tap',dict(x=700,y=800)))
        self.assertFalse(android.resident_effect_safe(dict(package='org.example.art',nodes=[node('Send',700,800)],physical=True,sensitive=False),'tap',dict(x=700,y=800)))

if __name__=='__main__':unittest.main()
