import base64,json,sqlite3,unittest
from types import SimpleNamespace
from unittest.mock import patch
import brain,purpose,phone_tasks as tasks,phone_control as android

def node(label,y=100,editable=False,focused=False,x=300):
    return dict(label=label,x=x,y=y,editable=editable,focused=focused)

def screen(pkg,nodes):
    return dict(package=pkg,nodes=nodes,device='play',sensitive=False,physical=False,
                blocked='',apps=[pkg],catalog=[],internet=True,canReplace=True,canCompose=False)

class GeneralAndroid(unittest.TestCase):
    def test_corrupt_legacy_assignment_recovers_actual_latest_owner_not_tactic(self):
        db=sqlite3.connect(':memory:')
        db.execute('create table messages(id integer, sender text, body text)')
        db.executemany('insert into messages values(?,?,?)',[(1,'owner','Make a calendar'),(3,'owner','Reply to my friend in the chat app')])
        g=dict(purpose.fresh(),goal='Check whether the old draft was sent',ids=[1,3],
               requiredEffects={'like':'Make a calendar'},later=[dict(goal='Old guess')],phase='act')
        w=SimpleNamespace(db=db,s={'purpose':g})
        purpose.recover_assignment(w,g)
        self.assertEqual(g['goal'],'Reply to my friend in the chat app')
        self.assertEqual(g['assignment']['ids'],[3])
        self.assertFalse(g.get('requiredEffects'))
        self.assertEqual(g['contextIds'],[1])
        self.assertEqual(g['legacyRecovery']['later'][0]['goal'],'Old guess')

    def test_refinement_and_plan_do_not_overwrite_assignment(self):
        s={'purpose':dict(purpose.fresh(),incoming=[1])}
        p=dict(change='replace',goal='Talk to my friend',tests=['Conversation'],steps=['Find conversation'],checks=[],next='phone',gap='',result='proceed')
        purpose.apply(s,p,'',1)
        g=s['purpose'];g['incoming']=[2]
        p.update(change='refine',goal='Check a draft',steps=['Inspect conversation'])
        purpose.apply(s,p,'',2)
        self.assertEqual(g['assignment']['goal'],'Talk to my friend')
        self.assertEqual(g['goal'],'Talk to my friend')
        self.assertEqual(g['ids'],[1,2])

    def test_optional_helper_parks_without_losing_owner_or_issuing_input(self):
        for pkg in ('com.example.chat','org.example.journal'):
            g=dict(purpose.fresh(),ids=[7],goal='Reply to the friend',assignment=dict(goal='Reply to the friend',ids=[7]))
            t=tasks.fresh(0,'Browse',package=pkg,request=7);t.update(routine=dict(kind='browse'),mode='tiktok')
            s=dict(purpose=g,phoneTask=t,readThrough=7)
            u=screen(pkg,[node('Friend')])
            self.assertTrue(tasks.generalize(s,u,1,7,'Reply to the friend'))
            live=s['phoneTask']
            self.assertEqual(live['mode'],'general')
            self.assertEqual(live['request'],7)
            self.assertFalse(live.get('routine'))
            self.assertIn('message',g['requiredEffects'])
            self.assertEqual(s['parkedPhoneTasks'][0]['id'],t['id'])
            self.assertIsNone(tasks.next_step(live,u))

    def test_uncertain_shortcut_is_not_replayed_or_discarded(self):
        for key in ('acted','submitted'):
            t=tasks.fresh(0,'prior effect');t['routine']={key:True}
            self.assertFalse(tasks.may_generalize(t))

    def test_general_submission_requires_new_noneditable_copy_same_destination(self):
        for pkg in ('com.example.chat','org.example.messages'):
            def u(*n):return screen(pkg,list(n))
            t={}
            draft=u(node('Friend A'),node('Message',800,True,True),node('Send',850,x=930))
            a=dict(target='type',input={'text':'What are your interests?'})
            tasks.prepare_observation(t,a,draft)
            typed=u(node('Friend A'),node('What are your interests?',800,True,True),node('Send',850,x=930))
            tasks.inspect_observation(t,dict(id='1',deviceObservation=a['deviceObservation']),typed)
            self.assertIn('draftObservation',t);self.assertNotIn('observedEffect',t)
            send=dict(target='tap',input=dict(x=930,y=850))
            tasks.prepare_observation(t,send,typed)
            proof=dict(id='2',deviceObservation=send['deviceObservation'])
            tasks.inspect_observation(t,proof,typed)
            self.assertNotIn('observedEffect',t)
            wrong=u(node('Different friend'),node('What are your interests?',500),node('Message',800,True,True))
            fresh=dict(t)
            tasks.inspect_observation(fresh,proof,wrong)
            self.assertNotIn('observedEffect',fresh)
            verified=u(node('Friend A'),node('What are your interests?',500),node('Message',800,True,True))
            tasks.inspect_observation(t,proof,verified)
            self.assertEqual(t['observedEffect']['kind'],'message')
            self.assertEqual(t['observedEffect']['operation'],'2')

    def test_authorized_general_send_still_blocks_unrelated_purchase(self):
        pkg='com.example.chat'
        t=tasks.fresh(0,'Reply',package=pkg,request=1);t.update(directed=True,mode='general',device='play')
        u=screen(pkg,[node('Send',650,x=910),node('Buy',700,x=910)])
        def tap(y):return dict(target='tap',input=dict(x=910,y=y))
        self.assertTrue(android.instructed(u,tap(650),t,'Text your friend'))
        self.assertFalse(android.instructed(u,tap(650),t,'Read your calendar'))
        self.assertFalse(android.instructed(u,tap(700),t,'Text your friend'))

    def test_planner_sees_phone_screenshot_and_shortcuts_do_not_steal_controls(self):
        pkg='com.example.chat'
        g=dict(purpose.fresh(),goal='Reply to friend',assignment=dict(goal='Reply to friend',ids=[7]),ids=[7],instructions=['Reply to friend'],incoming=[],tests=['Reply delivered'])
        obs=dict(purpose=g,available=dict(phone=['tap','type','swipe','enter','back'],phone_result=['complete'],wait=[]),
                 phoneTask=dict(request=7,status='active',mode='general'),phoneHeld=True,
                 android=screen(pkg,[node('Friend A'),node('Message',800,True,True)]),
                 routine=True,routineParkable=True)
        p=dict(change='continue',goal='Click an intermediate button',tests=['Reply delivered'],steps=['Tap the message field'],checks=[],result='proceed',gap='',next='phone')
        with patch.object(brain,'_complete',side_effect=[p,dict(approve=True,condition='Screen')]) as call:
            proposed,ok,_=brain.deliberate(dict(model='local',slot=False,vision=True),obs,None,None,b'fake_png')
        self.assertTrue(ok);self.assertEqual(proposed['goal'],'Reply to friend')
        body=call.call_args_list[0].args[0]
        opts=body['response_format']['json_schema']['schema']['properties']['next']['enum']
        self.assertIn('phone',opts);self.assertIn('device_routine',opts);self.assertNotIn('phone_result',opts)
        self.assertIn('image_url',json.dumps(body['messages']))
        self.assertIn('Friend A',json.dumps(body['messages']))

    def test_checked_general_phone_action_cannot_be_replaced_by_feed_helper(self):
        pkg='com.example.chat'
        purpose_view=dict(phase='act',next='phone',goal='Reply to friend',assignment=dict(goal='Reply to friend',ids=[7]),instructions=['Reply to friend'],steps=['Send the draft'],tests=['Reply delivered'])
        u=screen(pkg,[node('Friend A'),node('Draft',800,True,True),node('Send',850,x=930)])
        obs=dict(purpose=purpose_view,phoneTask=dict(request=7,status='active',mode='general',requestText='Reply to friend'),
                 feedChoice=dict(controls=['like'],item='old clip'),available=dict(phone=['tap','type','back']),
                 android=u,phoneHeld=True,ownerReadThrough=7)
        result=dict(action='phone',target='tap',intent='Send draft',text='',input=dict(x=930,y=850))
        with patch.object(tasks,'next_step',side_effect=AssertionError('forced shortcut')),patch.object(brain,'_complete',return_value=result) as call:
            selected=brain.choose(dict(model='local',slot=False,vision=True,personality=''),obs,screen=b'fake_png')
        self.assertEqual(selected,result)
        self.assertIn('image_url',json.dumps(call.call_args.args[0]['messages']))

    def test_general_context_does_not_inject_obsolete_tactic(self):
        source=dict(phoneTask=dict(mode='general'),appGuidance=['Send the old comment'],
                    memories=[{'note':'Old editor'}],purpose=dict(goal='Reply to friend',experiences=['Old result']))
        scoped=brain.general_device_context(source)
        self.assertNotIn('appGuidance',scoped)
        self.assertNotIn('memories',scoped)
        self.assertNotIn('experiences',scoped['purpose'])
        self.assertEqual(scoped['purpose']['goal'],'Reply to friend')
        self.assertIn('appGuidance',source)
        self.assertIn('experiences',source['purpose'])

    def test_stale_composer_cannot_override_current_conversation(self):
        t=dict(mode='general',request=7)
        ui=screen('org.example.chat',[node('Other thread'),node('Old unrelated draft',800,True,True),node('Send',850,x=930)])
        send=dict(target='tap',input=dict(x=930,y=850))
        self.assertTrue(tasks.stale_submission(t,send,ui,'Reply to your friend'))
        self.assertFalse(tasks.stale_submission(t,dict(target='back',input={}),ui,'Reply to your friend'))
        t['typedInAssignment']=dict(package=ui['package'],request=7)
        self.assertFalse(tasks.stale_submission(t,send,ui,'Reply to your friend'))

    def test_distinct_public_composer_is_not_private_conversation(self):
        for pkg in ('com.example.video','org.example.community'):
            ui=screen(pkg,[node('A different creator'),dict(label='Add comment...',x=400,y=850,editable=True,focused=True)])
            t=dict(mode='general')
            self.assertTrue(tasks.editor_mismatch(t,ui,'Reply to messages from my friend'))
            self.assertFalse(tasks.editor_mismatch(t,ui,'Comment on the current video and reply to comments'))
            ui['nodes']=[dict(label='Write a message',x=400,y=850,editable=True,focused=True)]
            self.assertFalse(tasks.editor_mismatch(t,ui,'Reply to messages from my friend'))

if __name__=='__main__':unittest.main()
