"""Run owner request, native receipt, bridge input and readback together."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import brain
import phone_control as android
import phone_tasks as tasks
from world import World

APP='com.zhiliaoapp.musically'
CLOCK='com.google.android.deskclock'


def node(label,x=500,y=500,**fields):
    return dict(label=label,x=x,y=y,**fields)


class Directed(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home=Path(folder.name)
        self.w=World(self.home/'room.sqlite',0,portrait=True)
        self.addCleanup(self.w.db.close)
        self.w.s['phoneHeld']=True
        self.time=1
        self.screen(package=android.ROOM)

    def screen(self,*nodes,package=APP,**extra):
        self.time+=2
        self.ui=dict(view=format(self.time,'064x'),device='play',apps=[APP,CLOCK,android.PLAY,android.ROOM],
                     package=package,internet=True,nodes=list(nodes),canReplace=True,**extra)
        self.assertIsNone(self.w.handset(self.ui,self.time)['command'])

    def read(self,msg):
        self.w.inbox(msg,'owner-request-'+str(self.time),self.time)
        uid=self.w.begin(dict(action='read'),self.time)
        self.time+=3
        self.w.phone(self.time)
        self.w.ack(dict(id=uid,ok=True),self.time)

    def decide(self,answer=None):
        with patch.object(brain,'_complete',side_effect=AssertionError('unexpected inference')
                          if answer is None else None,return_value=answer):
            return brain.choose(dict(brain.read_config(self.home),slot=False),self.w.observe(self.time))

    def act(self,verb,answer=None):
        d=self.decide(answer)
        self.assertEqual(d['target'],verb)
        uid=self.w.begin(dict(d,view=self.ui['view']),self.time)
        self.time+=3
        cmd=self.w.handset(self.ui,self.time)['command']
        self.assertIsNotNone(cmd,self.w.s['phoneTask']['step'])
        self.assertEqual(cmd['id'],uid)
        self.assertIsNone(self.w.handset(self.ui,self.time)['command'])
        self.w.ack(dict(id=uid,ok=True),self.time)
        return cmd['input']

    def test_reviewed_named_control_reaches_world_bridge_with_package_binding(self):
        import purpose
        self.read("Reply to your friend")
        request=self.w.s['readThrough'];goal="Reply to your friend"
        parent=node("Messages",700,930,clickable=True,bounds=[600,897,800,962])
        child=node("Messages",700,944)
        canvas=node("Content canvas",500,481,clickable=True,bounds=[0,0,1000,962])
        self.screen(parent,child,canvas)
        g=dict(purpose.fresh(),goal=goal,assignment=dict(goal=goal,ids=[request]),ids=[request],
               incoming=[],phase='plan',instructions=[goal],tests=["Verified reply"])
        self.w.s['purpose']=g
        t=self.w.s['phoneTask']=tasks.fresh(self.time,goal,package=APP,request=request)
        t.update(mode='general',directed=True,authorityIds=[request],device='play',assignmentKey=purpose.assignment_key(g))
        cfg=dict(brain.read_config(self.home),slot=False,vision=False)
        observed=self.w.observe(self.time)
        plan=dict(change='continue',goal=goal,tests=["Verified reply"],steps=[],checks=[],
                  result='proceed',gap='',next='phone',operation='phone/tap',controlIndex=0,
                  operationInput={'x':700,'y':944})
        review=dict(approve=True,condition="Navigate to Messages",operation='phone/tap',controlIndex=1)
        with patch.object(brain,'_complete',side_effect=[plan,review]):
            p,ok,why=brain.deliberate(cfg,observed,None,None)
        self.assertTrue(ok,why)
        purpose.apply(self.w.s,p,why,self.time)
        # This is a real World+bridge entry-point test, not a model-only
        # replay. Change just the screen reference; the named target stays.
        self.screen(parent,child,canvas)
        self.assertEqual(self.act('tap'),{'x':700,'y':930})
        self.screen(node("Message list",500,80))
        self.assertIsNone(self.w.s.get('activity'))

    def test_direct_loop_focus_type_send_verify_one_call_per_action(self):
        import purpose
        for pkg in (APP,'org.example.chat'):
            self.w.s['phoneHeld']=True
            if self.w.s.get('activity'):self.fail('Previous test action still active')
            self.screen(package=pkg)
            self.read('Text Friend A.')
            request=self.w.s['readThrough'];goal='Text Friend A.'
            criteria=['Verify actual outgoing message for the intended friend']
            scope=dict(package=pkg,mode='exact',label='Friend A',thread=tasks.label_hash('Friend A'))
            self.w.s['purpose']=dict(purpose.fresh(),goal=goal,assignment=dict(goal=goal,ids=[request]),ids=[request],
                 incoming=[],phase='plan',targetPackage=pkg,recipientScope=scope,completionCriteria=criteria,tests=criteria,
                 requiredEffects={'message':goal},effectAuthority={'message':goal})
            t=self.w.s['phoneTask']=tasks.fresh(self.time,goal,package=pkg,request=request)
            t.update(mode='general',directed=True,authorityIds=[request],effectAuthority={'message':goal},device='play',
                     recipientScope=scope,assignmentKey=purpose.assignment_key(self.w.s['purpose']))
            cfg=dict(brain.read_config(self.home),slot=False,vision=False)
            header=node('Friend A',300,80)
            field=node('Message...',330,820,editable=True,focused=False,clickable=True,bounds=[100,790,700,870],showingHint=True,editorState='empty',textUnits=0)
            send=node('Send',930,840,clickable=True,bounds=[865,790,980,880])
            self.screen(header,field,send,package=pkg)
            def choose_and_dispatch(choice,value):
                current=self.w.device.current(self.time);task=self.w.s['phoneTask']
                obs=self.w.observe(self.time)
                with patch.object(brain,'_complete',return_value=dict(choice=choice,input=value,intent='Perform current direct step',criteria=[],checks=[])) as calls:
                    d=brain.direct_turn(cfg,obs,current,task)
                    self.assertEqual(calls.call_count,1)
                d['view']=android.decision_view(current,current,d)
                d['_verifiedConversation']=tasks.verified_composer_conversation(task,scope,current)
                purpose.begin_direct(self.w.s,d,current)
                uid=self.w.begin(d,self.time)
                self.time+=3
                cmd=self.w.handset(self.ui,self.time)['command']
                self.assertIsNotNone(cmd)
                self.assertEqual(cmd['id'],uid)
                self.w.ack(dict(id=uid,ok=True),self.time)
                return cmd
            self.assertEqual(choose_and_dispatch('tap #1: Message... [editable field]',{} )['input'],{'x':330,'y':820})
            field=dict(field,focused=True)
            self.screen(header,field,send,package=pkg)
            message='Hi! What have you been enjoying lately?'
            self.assertEqual(choose_and_dispatch('type text in focused editor',{'text':message})['input'],{'text':message})
            typed=dict(field,label=message,showingHint=False,editorState='text',textUnits=len(message))
            self.screen(header,typed,send,package=pkg)
            self.assertEqual(tasks.composer_state(t,self.w.device.current(self.time),goal)['status'],'bound')
            self.assertIsNotNone(tasks.verified_composer_conversation(t,scope,self.w.device.current(self.time)))
            self.assertEqual(choose_and_dispatch('tap #2: Send',{})['input'],{'x':930,'y':840})
            self.screen(header,node(message,720,500),field,send,package=pkg)
            self.assertIn('pendingSubmission',t)
            self.assertFalse(self.w.s['purpose']['verified'])
            actual=self.w.device.current(self.time)
            turn=dict(kind='text',region='timeline',author='self',attribution='visual_inference',evidence='grouping',support='screen_and_label',content=message,x=720,y=500)
            conv=dict(surface='thread',thread='Friend A',threadLabelObserved=True,order='top_to_bottom',items=[turn],latestTurn=turn)
            self.assertTrue(tasks.resolve_submission(t,actual,conv))
            purpose.observe_phone(self.w.s,t)
            self.assertEqual(self.w.s['purpose']['verified'],{'message':1})
            purpose.complete_direct(self.w.s,dict(checks=[dict(passed=True,evidence='Actual new outgoing message visible')]),self.time)
            self.assertEqual(self.w.s['purpose']['phase'],'done')

    def test_general_retrying_editor_keeps_draft_recovery_observation(self):
        import purpose
        self.read('Reply to your friend')
        request=self.w.s['readThrough']
        goal='Reply to your friend'
        self.w.s['purpose']=dict(purpose.fresh(),goal=goal,assignment=dict(goal=goal,ids=[request]),
                                 ids=[request],incoming=[],phase='plan')
        self.screen(node('Friend A',300,80),node('Old draft',400,800,editable=True,focused=True),
                    node('Send',900,800))
        t=self.w.s['phoneTask']=tasks.fresh(self.time,goal,package=APP,request=request)
        t.update(mode='general',directed=True,authorityIds=[request],device='play')
        tasks.block(t,self.time,'Replanning after no progress')
        t['retryAt']=self.time+100
        obs=self.w.observe(self.time)
        self.assertIn('phone',obs['available'])
        self.assertEqual(obs['phoneTask']['mode'],'general')
        self.assertEqual(obs['composerState']['status'],'unbound')
        self.assertIn('replace',obs['composerState']['recoveryVerbs'])
        self.assertIn('delete',obs['composerState']['recoveryVerbs'])
        self.assertNotIn('tap',obs['composerState']['recoveryVerbs'])

    def test_open_installed_clock_without_model(self):
        self.read('Open the clock')
        self.assertEqual(self.act('open'),{'package':CLOCK})
        self.screen(package=CLOCK)
        self.assertEqual(self.w.s['phoneTask']['status'],'done')

    def test_profile_editor_requires_typed_value_and_real_readback(self):
        self.read('Open TikTok on your phone and set your user name and profile up. I already logged it in for you')
        self.assertEqual(self.w.s['phoneTask']['profile']['fields'],['username','bio'])
        self.act('open')
        self.screen(node('Profile',900,930),node('For You',440,119))
        self.assertEqual(self.act('tap'),dict(x=900,y=930))
        self.screen(node('Edit profile',420,300),node('Profile',900,930,selected=True))
        self.act('tap')
        labels=[node('Edit photo or Avatar',500,350),node('Name',230,548),
                node('Username',230,624),node('Bio',230,922)]
        self.screen(*labels)
        self.assertEqual(self.act('tap'),dict(x=230,y=624))
        self.screen(node('Username',500,70),node('previous',editable=True,focused=True),node('Save',900,70))
        self.assertEqual(self.act('replace',{'value':'test_persona'}),{'text':'test_persona'})
        self.screen(node('Username',500,70),node('test_persona',editable=True,focused=True),node('Save',900,70))
        self.act('tap')
        self.screen(node('Change username?',500,200),node('Confirm'),node('test_persona'))
        self.act('tap')
        self.screen(*labels,node('@test_persona',680,624))
        self.assertEqual(self.w.s['phoneTask']['profile']['verified'],['username'])
        self.assertEqual(self.act('tap'),dict(x=230,y=922))
        self.screen(node('Bio',500,70),node('Add bio',editable=True,focused=True,textUnits=0),node('Save',900,70))
        self.act('type',{'value':'A simulated character.'})
        self.screen(node('Bio',500,70),node('A simulated character.',editable=True,focused=True),node('Save',900,70))
        self.act('tap')
        self.screen(*labels,node('A simulated character.',680,922))
        self.assertEqual(self.w.s['phoneTask']['status'],'done')
        self.assertNotIn('test_persona',json.dumps(self.w.s['phoneTask']))

    def test_search_only_completes_on_results_and_enter_ignores_unrelated_controls(self):
        self.read('Search TikTok for birds')
        self.act('open')
        self.screen(node('Search',940,100),node('Follow',910,106))
        self.act('tap')
        self.screen(node('Search',350,90,editable=True,focused=True))
        self.act('type')
        self.screen(node('birds',350,90,editable=True,focused=True),node('Like'),node('Post'))
        self.act('enter')
        self.screen(node('Home'),node('birds',300,60))
        self.assertRaises(ValueError,self.w.begin,dict(action='phone_result',target='complete',
                          task={'evidence':'Home'}),self.time)
        self.screen(node('Top'),node('Users'),node('Videos'),node('birds',300,60))
        self.w.begin(self.decide(),self.time)
        self.w.tick(self.time+2)
        self.assertEqual(self.w.s['phoneTask']['status'],'done')

    def test_owner_directive_is_not_a_model_field_or_a_search_term(self):
        self.read('Search TikTok for how to post')
        self.act('open')
        self.screen(node('Post'))
        self.assertRaises(ValueError,self.w.begin,dict(action='phone',target='tap',view=self.ui['view'],input=dict(x=500,y=500),
                          task={'directed':True,'goal':'Post this'}),self.time)
        self.assertIsNone(self.w.s['activity'])
        self.assertNotIn('phoneApproval',self.w.snapshot(self.time))

    def test_directed_follow_keeps_view_binding_and_interruption(self):
        video=[node('Home',100,930),node('For You',530,100,selected=True),
               node('@creator',200,730),node('Follow',910,375)]
        self.screen(*video)
        self.read('Follow this creator on TikTok')
        self.screen(*video)
        self.w.begin(dict(action='phone',target='tap',view=self.ui['view'],input=dict(x=910,y=375)),self.time)
        self.assertFalse(self.w.s['activity']['approval'])
        self.w.inbox('Stop now','stop-command',self.time+.1)
        self.assertIsNone(self.w.handset(self.ui,self.time+3)['command'])

    def test_previously_requested_free_install_needs_no_second_room_tap(self):
        self.read('Please install the news app from Google Play')
        self.screen(node('Install'),package=android.PLAY)
        self.w.begin(dict(action='phone',target='tap',view=self.ui['view'],input=dict(x=500,y=500)),self.time)
        self.assertFalse(self.w.s['activity']['approval'])
        self.screen(node('Buy'),package=android.PLAY)
        self.assertIn('changed',self.w.s['last'])

    def test_no_launch_only_completion_for_scroll(self):
        self.read('Scroll TikTok')
        self.act('open')
        self.screen(node('Home',150,920),node('For You',500,90))
        self.assertRaises(ValueError,self.w.begin,dict(action='phone_result',target='complete',
                          task={'evidence':'Home'}),self.time)
        self.act('swipe')
        self.screen(node('Home',150,920),node('For You',500,90),node('Different video'))
        self.w.begin(self.decide(),self.time)
        self.w.tick(self.time+2)
        self.assertEqual(self.w.s['phoneTask']['status'],'done')

    def test_tiktok_profile_setup_does_not_need_contacts(self):
        self.read('Set up your TikTok username and profile')
        self.screen(node('Allow TikTok to access your contacts?',500,100),
                    node("Don't allow",500,840),node('Allow',500,740),
                    package='com.google.android.permissioncontroller')
        self.assertEqual(self.act('tap'),{'x':500,'y':840})

    def test_needed_android_camera_permission_does_not_need_a_second_room_prompt(self):
        self.read('Record a video on TikTok')
        self.screen(node('Allow TikTok to take pictures and record video?',500,100),
                    node('Only this time',500,780),node('While using the app',500,680),
                    package='com.google.android.permissioncontroller')
        self.assertEqual(self.act('tap'),{'x':500,'y':780})

    def test_pausing_does_not_use_up_the_navigation_timeout(self):
        self.read('Open TikTok')
        self.w.pause(True,self.time+1)
        self.w.pause(False,self.time+601)
        self.w.tick(self.time+602)
        self.assertEqual(self.w.s['phoneTask']['status'],'active')

    def test_legacy_timed_out_objective_recovers_from_fresh_controls(self):
        self.read('Open TikTok and set your user name and profile up')
        self.w.s['phoneTask']=tasks.fresh(self.time,'Use Android',request=self.w.s['readThrough'])
        t=self.w.s['phoneTask']
        t['device']='play'
        tasks.block(t,self.time,'No recent progress. Check the phone and resume when ready.')
        self.screen(node('Profile',900,930,clickable=True),node('Profile',900,944))
        self.assertEqual(t['status'],'active')
        self.assertEqual(self.act('tap'),{'x':900,'y':930})

    def test_profile_confirmation_cannot_authorize_unrelated_post(self):
        self.read('Set up your TikTok username')
        self.screen(node('Post'))
        self.assertRaises(ValueError,self.w.begin,dict(action='phone',target='tap',view=self.ui['view'],input=dict(x=500,y=500),
                          note={'invalid':True}),self.time)
        self.assertIsNone(self.w.s['activity'])
        self.assertNotIn('phoneApproval',self.w.snapshot(self.time))
