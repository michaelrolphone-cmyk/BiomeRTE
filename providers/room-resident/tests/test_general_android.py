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

    def test_general_submission_requires_new_outgoing_turn_same_destination(self):
        question='What are your interests?'
        for pkg in ('com.example.chat','org.example.messages'):
            def u(*n):return screen(pkg,list(n))
            def view(*items,thread='Friend A',order='top_to_bottom'):
                rows=list(items)
                return dict(surface='thread',thread=thread,threadLabelObserved=True,order=order,items=rows,
                            latestTurn=rows[-1] if rows else None)
            def turn(content=question,author='self',kind='text',region='timeline',support='screen_and_label'):
                return dict(kind=kind,region=region,author=author,attribution='visual_inference',evidence='grouping',
                            content=content,x=710,y=500,support=support)
            t=dict(mode='general',request=7,status='active')
            draft=u(node('Friend A'),node('Online',180),node('Message',800,True,True),node('Send',850,x=930))
            a=dict(target='type',input={'text':question})
            tasks.prepare_observation(t,a,draft)
            typed=u(node('Friend A'),node('New video',180),node(question,800,True,True),node('Send',850,x=930))
            tasks.inspect_observation(t,dict(id='1',deviceObservation=a['deviceObservation']),typed)
            self.assertIn('draftObservation',t);self.assertNotIn('observedEffect',t)
            send=dict(target='tap',input=dict(x=930,y=850))
            tasks.prepare_observation(t,send,typed,view())
            proof=dict(id='2',deviceObservation=send['deviceObservation'])
            tasks.inspect_observation(t,proof,typed)
            self.assertNotIn('observedEffect',t)
            self.assertIn('pendingSubmission',t)
            # Appearance of matching text is not itself a delivered message.
            wrong=u(node('Different friend'),node(question,500,x=710),node('Message',800,True,True))
            self.assertFalse(tasks.resolve_submission(t,wrong,view(turn(),thread='Different friend')))
            verified=u(node('Friend A'),node('Changed status',190),node(question,500,x=710),node('Message',800,True,True))
            tasks.refresh_submission(t,verified)
            for item in (turn(author='other'),turn(kind='sticker'),turn(kind='image'),turn(region='accessory'),
                         dict(turn(),attribution='unknown'),turn(author='unknown')):
                self.assertFalse(tasks.resolve_submission(t,verified,view(item)))
            self.assertNotIn('observedEffect',t)
            self.assertTrue(tasks.resolve_submission(t,verified,view(turn())))
            self.assertEqual(t['observedEffect']['kind'],'message')
            self.assertEqual(t['observedEffect']['operation'],'2')
            self.assertNotIn('pendingSubmission',t)
            self.assertFalse(tasks.resolve_submission(t,verified,view(turn()))) # no redisplay increment

    def test_visual_only_delivery_requires_before_observation_and_no_prior_match(self):
        p='org.example.chat';question='What are your interests?'
        def u(*n):return screen(p,list(n))
        def turn(author='self',kind='text',region='timeline',support='screen_only'):
            return dict(kind=kind,region=region,author=author,attribution='visual_inference',evidence='grouping',
                        content=question,x=710,y=500,support=support)
        def v(*items):
            return dict(surface='thread',thread='Friend A',threadLabelObserved=True,order='top_to_bottom',
                        items=list(items),latestTurn=items[-1] if items else None)
        before=u(node('Friend A'),node('Message',800,True,True))
        typed=u(node('Friend A'),node(question,800,True,True),node('Send',850,x=930))
        after=u(node('Friend A'),node('Message',800,True,True))
        def pending(pre):
            t=dict(mode='general',request=7,status='active')
            a=dict(target='type',input={'text':question});tasks.prepare_observation(t,a,before)
            tasks.inspect_observation(t,dict(id='1',deviceObservation=a['deviceObservation']),typed)
            a=dict(target='tap',input=dict(x=930,y=850));tasks.prepare_observation(t,a,typed,pre)
            tasks.inspect_observation(t,dict(id='2',deviceObservation=a['deviceObservation']),after)
            return t
        for pre in (None,v(turn())):
            t=pending(pre)
            self.assertFalse(tasks.resolve_submission(t,after,v(turn())))
        t=pending(v())
        self.assertFalse(tasks.resolve_submission(t,after,v(turn(author='other'))))
        self.assertFalse(tasks.resolve_submission(t,after,v(turn(kind='image'))))
        self.assertTrue(tasks.resolve_submission(t,after,v(turn())))
        t=pending(v())
        # Navigation after an uncertain send cannot qualify a redisplay.
        tasks.prepare_observation(t,dict(target='back',input={}),after)
        self.assertFalse(tasks.resolve_submission(t,after,v(turn())))
        self.assertEqual(t['uncertainSubmission']['key'],tasks.label_hash(question))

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
        p=dict(change='continue',goal='Click an intermediate button',tests=['Reply delivered'],steps=['Tap the message field'],checks=[],result='proceed',gap='',next='phone',operation='phone/tap',controlIndex=1)
        with patch.object(brain,'_complete',side_effect=[p,dict(approve=True,condition='Screen',operation='phone/tap',controlIndex=1)]) as call:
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

    def test_model_typing_contract_has_one_text_field_across_apps(self):
        for pkg,verb,value in (
                  ('com.example.chat','type','How was your day?'),
                  ('org.example.notes','replace','Meeting notes 12/22'),
                  ('org.example.calendar','type','Lunch at noon'),
                  ('com.android.vending','store','Calendar')):
            with self.subTest(pkg=pkg,verb=verb):
                p=dict(phase='act',next='phone',goal='Use current app',
                       assignment=dict(goal='Use current app',ids=[7]),instructions=['Use current app'])
                ui=screen(pkg,[node('Field',800,True,True)])
                obs=dict(purpose=p,phoneTask=dict(request=7,status='active',mode='general',requestText='Use current app'),
                         available=dict(phone=[verb,'back']),android=ui,phoneHeld=True,ownerReadThrough=7)
                raw=dict(action='phone',target=verb,intent='Fill focused field',text=value,input=dict(x=300,y=800))
                with patch.object(brain,'_complete',return_value=raw) as call:
                    action=brain.choose(dict(model='local',slot=False,vision=True,personality=''),obs,screen=b'fake_png')
                payload=call.call_args.args[0]
                schema=payload['response_format']['json_schema']['schema']
                self.assertIn('text',schema['properties'])
                self.assertNotIn('text',schema['properties']['input']['properties'])
                self.assertIn('top-level text field',payload['messages'][0]['content'])
                self.assertNotIn('"input":{"text":',payload['messages'][0]['content'])
                self.assertEqual(raw['text'],value)
                self.assertEqual(action['text'],'')
                self.assertEqual(action['target'],verb)
                self.assertEqual(action['input'],{'text':value})
                self.assertEqual(android.clean_input(verb,action['input'],ui),{'text':value})

    def test_model_typing_rejects_ambiguous_input_without_actuating(self):
        for target,text,input_ in (
                ('type','One',{'text':'Two'}),
                ('type','',{}),
                ('replace','',{}),
                ('store','Maps',{'package':'com.example.maps'}),
                ('tap','Not a tap',{'x':10,'y':20})):
            with self.subTest(target=target,text=text), self.assertRaises(ValueError):
                android.model_action(dict(action='phone',target=target,text=text,input=input_))
        # Literal Unicode and percent signs remain data, not executable input.
        for value in ('It’s a test ✨','Art 🧑‍🎨 café','100%s'):
            a=android.model_action(dict(action='phone',target='type',text=value))
            self.assertEqual(android.clean_input('type',a['input'],screen('com.example.chat',[])),{'text':value})
        self.assertEqual(android.clean_input('type',{'text':'A\x00B\x7f✨'},screen('com.example.chat',[])),{'text':'AB✨'})
        self.assertEqual(android.clean_input('type',{'text':'長✨'*700},screen('com.example.chat',[])),{'text':'長✨'*700})
        for value in ('\x00',):
            with self.assertRaises(ValueError):
                android.clean_input('type',{'text':value},screen('com.example.chat',[]))

    def test_model_input_translation_preserves_existing_actions(self):
        legacy=dict(action='phone',target='type',text='',input={'text':'Existing caller'})
        self.assertEqual(android.model_action(legacy),legacy)
        tap=dict(action='phone',target='tap',text='',input={'x':100,'y':200})
        self.assertEqual(android.model_action(tap),tap)
        for action in (dict(action='text',target='',text='Room reply'),
                       dict(action='phone_result',target='complete',text='',task={'evidence':'Saved'}),
                       dict(action='phone',target='store',text='',input={'package':'com.example.maps'})):
            self.assertEqual(android.model_action(action),action)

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
        self.assertTrue(tasks.stale_submission(t,send,ui,'Reply to your friend'))  # issued input alone proves nothing

    def test_unbound_draft_requires_explicit_replacement_and_readback(self):
        for pkg in ('org.example.chat','com.example.forum','com.example.group'):
            t=dict(mode='general',request=7,status='active')
            def u(text,send=True):
                nodes=[node('Friend A',80),node(text,800,True,True)]
                if send:nodes.append(node('Send',850,x=930))
                return screen(pkg,nodes)
            old=u('Hr')
            tap=dict(target='tap',input=dict(x=930,y=850))
            self.assertEqual(tasks.composer_state(t,old,'Reply to your friend')['status'],'unbound')
            self.assertTrue(tasks.stale_submission(t,tap,old,'Reply to your friend'))
            self.assertTrue(tasks.stale_typing(t,dict(target='type',input={'text':'Hello'}),old,'Reply to your friend'))
            self.assertFalse(tasks.stale_typing(t,dict(target='replace',input={'text':'Hello'}),old,'Reply to your friend'))
            replace=dict(target='replace',input={'text':'Hello'})
            tasks.prepare_observation(t,replace,old)
            self.assertNotIn('composerBinding',t)  # accepted input has no authority
            tasks.inspect_observation(t,dict(id='1',deviceObservation=replace['deviceObservation']),u('HrHello'))
            self.assertTrue(tasks.stale_submission(t,tap,u('HrHello'),'Reply to your friend'))
            self.assertEqual(tasks.composer_state(t,u('HrHello'),'Reply to your friend')['status'],'unbound')
            tasks.prepare_observation(t,replace,u('HrHello'))
            tasks.inspect_observation(t,dict(id='2',deviceObservation=replace['deviceObservation']),u('Hello'))
            self.assertEqual(tasks.composer_state(t,u('Hello'),'Reply to your friend')['status'],'bound')
            self.assertFalse(tasks.stale_submission(t,tap,u('Hello'),'Reply to your friend'))
            self.assertTrue(tasks.stale_typing(t,dict(target='type',input={'text':'Hello'}),u('Hello'),'Reply to your friend'))
            # A valid incremental edit of the bound complete text is allowed,
            # and the newly visible result must exactly match expected append.
            append=dict(target='type',input={'text':' there'})
            self.assertFalse(tasks.stale_typing(t,append,u('Hello'),'Reply to your friend'))
            tasks.prepare_observation(t,append,u('Hello'))
            tasks.inspect_observation(t,dict(id='3',deviceObservation=append['deviceObservation']),u('Hello there'))
            self.assertEqual(tasks.composer_state(t,u('Hello there'),'Reply to your friend')['status'],'bound')
            self.assertFalse(tasks.stale_submission(t,tap,u('Hello there'),'Reply to your friend'))
            other=screen(pkg,[node('Friend B',80),node('Hello there',800,True,True),node('Send',850,x=930)])
            self.assertTrue(tasks.stale_submission(t,tap,other,'Reply to your friend'))

    def test_keyboard_back_does_not_discard_or_authorize_an_unfocused_draft(self):
        for pkg in ('org.example.chat','com.example.other'):
            t=dict(mode='general',request=7,status='active')
            ui=screen(pkg,[node('Partner',80),node('O',800,True,False),node('Send',850,x=930)])
            state=tasks.composer_state(t,ui,'Reply to friend')
            self.assertEqual(state['status'],'unbound')
            self.assertFalse(state['focused'])
            self.assertIn('tap',state['recoveryVerbs'])
            self.assertNotIn('delete',state['recoveryVerbs'])
            self.assertTrue(tasks.stale_submission(t,dict(target='tap',input=dict(x=930,y=850)),ui,'Reply to friend'))
            self.assertFalse(tasks.stale_submission(t,dict(target='tap',input=dict(x=300,y=800)),ui,'Reply to friend'))
            self.assertTrue(tasks.stale_typing(t,dict(target='type',input={'text':'Hello'}),ui,'Reply to friend'))
            tasks.remember_stale_composer(t,ui)
            self.assertEqual(t['staleComposer']['key'],tasks.label_hash('O'))

    def test_editor_tap_uses_real_bounds_not_only_exact_center(self):
        # Live failure: the model chose 483,916 while the actual editable
        # control center was 439,916. Exercise multiple app/layout variants.
        for pkg in ('org.example.chat','com.example.forum','org.example.group'):
            t=dict(mode='general',request=7,status='active')
            for reverse in (False,True):
                x=lambda v:1000-v if reverse else v
                def rect(a,b,c,d):return [min(x(a),x(c)),b,max(x(a),x(c)),d]
                edit=dict(node('O',916,True,False,x=x(439)),bounds=rect(150,885,760,947),clickable=True)
                send=dict(node('Send',916,x=x(894)),bounds=rect(840,885,950,947),clickable=True)
                ui=screen(pkg,[node('Partner',80),edit,send])
                tap=lambda a,b=916:dict(target='tap',input=dict(x=x(a),y=b))
                self.assertIs(android.control(ui,'tap',tap(483)['input']),edit)
                self.assertFalse(tasks.stale_submission(t,tap(483),ui,'Reply to friend'))
                self.assertTrue(tasks.stale_submission(t,tap(894),ui,'Reply to friend'))
                self.assertTrue(tasks.stale_submission(t,tap(870),ui,'Reply to friend'))
                self.assertTrue(tasks.stale_submission(t,tap(800),ui,'Reply to friend'))
                self.assertTrue(tasks.stale_submission(t,tap(760),ui,'Reply to friend'))
                # Overlapping Send geometry must not become editable authority.
                send['bounds']=rect(400,885,950,947)
                self.assertIs(android.control(ui,'tap',tap(483)['input']),send)
                self.assertTrue(tasks.stale_submission(t,tap(483),ui,'Reply to friend'))
                send['bounds']=rect(840,885,950,947)
                # Ambiguous overlap remains blocked even far from a tall
                # editor's center; a non-overlapping field tap is allowed.
                edit['bounds']=rect(150,500,760,947)
                competing=dict(node('Menu',600,x=x(483)),bounds=rect(400,550,540,650),clickable=True)
                ui['nodes'].append(competing)
                self.assertTrue(tasks.stale_submission(t,tap(490,599),ui,'Reply to friend'))
                self.assertFalse(tasks.stale_submission(t,tap(320,599),ui,'Reply to friend'))
                ui['nodes'].remove(competing)
                # An old bridge preserves exact-center safety; no guessed width.
                del edit['bounds']
                self.assertTrue(tasks.stale_submission(t,tap(483),ui,'Reply to friend'))
                self.assertFalse(tasks.stale_submission(t,tap(439),ui,'Reply to friend'))

    def test_empty_hint_same_text_and_unknown_never_confused(self):
        for pkg in ('org.example.chat','com.example.forum','org.example.group'):
            task=dict(mode='general',request=7,status='active')
            send=dict(node('Send a sticker',900,x=930),clickable=True,bounds=[880,870,980,940])
            field=dict(node('Message...',900,True,True,x=333),hint='Message...',bounds=[150,870,770,940])
            def ui(state,**extra):
                data=dict(package=pkg,view='a'*64,device='play',canReplace=True,nodes=[node('Friend A',80),dict(field,editorState=state,**extra),send])
                return android.observation(data)
            blank=ui('empty',showingHint=True,textUnits=0)
            actual=ui('text',showingHint=False,textUnits=10)
            unknown=ui('unknown')
            tap=dict(target='tap',input=dict(x=930,y=900))
            type_=dict(target='type',input=dict(text='What are your interests?'))
            self.assertEqual(tasks.composer_state(task,blank,'Reply to friend')['status'],'empty')
            self.assertEqual(tasks.composer_state(task,actual,'Reply to friend')['status'],'unbound')
            self.assertEqual(tasks.composer_state(task,unknown,'Reply to friend')['status'],'unconfirmed')
            self.assertIn('type',android.targets(blank))
            self.assertNotIn('replace',android.targets(blank))
            self.assertIn('replace',android.targets(actual))
            self.assertNotIn('replace',android.targets(unknown))
            self.assertFalse(tasks.stale_typing(task,type_,blank,'Reply to friend'))
            self.assertTrue(tasks.stale_typing(task,type_,actual,'Reply to friend'))
            self.assertTrue(tasks.stale_typing(task,type_,unknown,'Reply to friend'))
            for u in (blank,actual,unknown):
                self.assertTrue(tasks.stale_submission(task,tap,u,'Reply to friend'))
            for verb in ('replace','delete'):
                self.assertTrue(tasks.stale_typing(task,dict(target=verb,input={}),unknown,'Reply to friend'))
            # A type receipt for the same visible placeholder cannot bind it.
            a=dict(target='type',input=dict(text='Message...'))
            tasks.prepare_observation(task,a,blank)
            proof=dict(id='1',deviceObservation=a['deviceObservation'])
            tasks.inspect_observation(task,proof,blank)
            self.assertNotIn('composerBinding',task)
            tasks.inspect_observation(task,proof,unknown)
            self.assertNotIn('composerBinding',task)
            tasks.inspect_observation(task,proof,actual)
            self.assertIn('composerBinding',task)
            self.assertEqual(tasks.composer_state(task,actual,'Reply to friend')['status'],'bound')

    def test_editor_bounds_validated_on_transport(self):
        base=dict(package='org.example.chat',view='a'*64,nodes=[
            dict(node('O',916,True,False,x=439),bounds=[150,885,760,947]),
            dict(node('Send',916,x=894),bounds=[840,885,950,947],clickable=True)])
        self.assertEqual(android.observation(base)['nodes'][0]['bounds'],[150,885,760,947])
        for bad in ([760,885,150,947],[-1,885,760,947],[150,885,760,False],[0,0,10,10]):
            base['nodes'][0]['bounds']=bad
            self.assertNotIn('bounds',android.observation(base)['nodes'][0])

    def test_placeholder_or_empty_editor_can_be_typed_but_not_assumed_sent(self):
        pkg='org.example.chat';t=dict(mode='general',request=7,status='active')
        u=screen(pkg,[node('Friend A',80),node('Placeholder',800,True,True)])
        self.assertEqual(tasks.composer_state(t,u,'Reply to friend')['status'],'unconfirmed')
        action=dict(target='type',input={'text':'Hi'})
        self.assertFalse(tasks.stale_typing(t,action,u,'Reply to friend'))
        tasks.prepare_observation(t,action,u)
        filled=screen(pkg,[node('Friend A',80),node('Hi',800,True,True),node('Send',850,x=930)])
        tasks.inspect_observation(t,dict(id='1',deviceObservation=action['deviceObservation']),filled)
        self.assertEqual(tasks.composer_state(t,filled,'Reply to friend')['status'],'bound')
        self.assertFalse(tasks.stale_submission(t,dict(target='tap',input=dict(x=930,y=850)),filled,'Reply to friend'))

    def test_recovery_plan_selects_verb_and_actuator_cannot_substitute_send(self):
        pkg='org.example.chat'
        u=screen(pkg,[node('Friend A',80),node('Hr',800,True,True),node('Send',850,x=930)])
        task=dict(request=7,status='active',mode='general',requestText='Reply to friend')
        g=dict(purpose.fresh(),goal='Reply to friend',assignment=dict(goal='Reply to friend',ids=[7]),ids=[7],
               instructions=['Reply to friend'],incoming=[],tests=['Reply delivered'])
        obs=dict(purpose=g,available=dict(phone=['tap','type','replace','back','enter'],wait=[]),
                 phoneTask=task,composerState=tasks.composer_state(task,u,'Reply to friend'),
                 phoneHeld=True,android=u,ownerReadThrough=7)
        proposal=dict(change='continue',goal='Reply to friend',tests=['Reply delivered'],steps=['Rewrite draft'],checks=[],
                      next='phone',gap='',result='proceed',recoveryVerb='replace',operation='phone/replace',controlIndex=-1)
        cfg=dict(model='local',slot=False,vision=True,personality='')
        with patch.object(brain,'_complete',side_effect=[proposal,dict(approve=True,condition='Rewrite',recoveryVerb='replace',operation='phone/replace',controlIndex=-1)]) as call:
            p,ok,c=brain.deliberate(cfg,obs,None,None,b'fake_png')
        self.assertTrue(ok)
        spec=call.call_args_list[0].args[0]['response_format']['json_schema']['schema']
        self.assertNotIn('type',spec['properties']['recoveryVerb']['enum'])
        self.assertNotIn('tap',spec['properties']['recoveryVerb']['enum'])
        self.assertIn('replace',spec['properties']['recoveryVerb']['enum'])
        self.assertEqual(spec['properties']['next']['enum'],['phone'])
        st=dict(purpose=g,phoneTask=task)
        purpose.apply(st,p,c,1)
        obs['purpose']=st['purpose']
        # The actuator may independently choose the wording but not swap the
        # checked replace operation for Send after the reviewer.
        with patch.object(brain,'_complete',return_value=dict(action='phone',target='replace',intent='New reply',text='Nice to meet you')) as call:
            a=brain.choose(cfg,obs,screen=b'fake_png')
        spec=call.call_args.args[0]['response_format']['json_schema']['schema']
        self.assertEqual(spec['properties']['target']['enum'],['replace'])
        self.assertEqual(a['input'],{'text':'Nice to meet you'})
        self.assertEqual(a['target'],'replace')

    def test_plan_operation_and_independent_review_require_agreement(self):
        for pkg in ('org.example.chat','org.example.notes','org.example.calendar'):
            g=dict(purpose.fresh(),goal='Use current app',ids=[7],instructions=['Use current app'],
                   assignment=dict(goal='Use current app',ids=[7]),tests=['Observed result'])
            u=screen(pkg,[node('Thread',80),node('Draft',800,True,True),node('Send',850,x=930)])
            task=dict(request=7,status='active',mode='general',requestText='Use current app')
            obs=dict(purpose=g,available=dict(phone=['tap','type','back'],memory=['recall','save'],wait=[]),
                     phoneTask=task,android=u,phoneHeld=True,ownerReadThrough=7)
            cfg=dict(model='local',slot=False,vision=True,personality='')
            proposal=dict(change='continue',goal='Use current app',steps=['Tap visible control'],
                          tests=['Observed result'],checks=[],result='proceed',gap='',next='phone',
                          operation='phone/tap',controlIndex=2)
            # Historical bug: immediate tap with memory selected.
            mismatch=dict(proposal,next='memory')
            with patch.object(brain,'_complete',return_value=mismatch) as call:
                _,ok,_=brain.deliberate(cfg,obs,None,None,b'frame')
            self.assertFalse(ok)
            self.assertEqual(call.call_count,1)
            # Reviewer must select an operation and control independently; its
            # approval boolean cannot override an inconsistent selection.
            for review in (dict(approve=True,condition='Tap it',operation='memory/recall',controlIndex=-1),
                           dict(approve=True,condition='Tap different control',operation='phone/tap',controlIndex=0)):
                with patch.object(brain,'_complete',side_effect=[proposal.copy(),review]):
                    _,ok,_=brain.deliberate(cfg,obs,None,None,b'frame')
                self.assertFalse(ok)
            review=dict(approve=True,condition='Tap visible control',operation='phone/tap',controlIndex=2)
            with patch.object(brain,'_complete',side_effect=[proposal.copy(),review]):
                p,ok,c=brain.deliberate(cfg,obs,None,None,b'frame')
            self.assertTrue(ok)
            state=dict(purpose=g,phoneTask=task);purpose.apply(state,p,c,1)
            self.assertEqual(state['purpose']['checkedOperation'],'phone/tap')
            obs['purpose']=state['purpose']
            # The exact reviewed named control is now the bound actuator
            # input. No third model call can substitute text or another tap.
            with patch.object(brain,'_complete',return_value=dict(action='phone',target='type',text='Bad')) as call:
                actual=brain.choose(cfg,obs,screen=b'frame')
            call.assert_not_called()
            self.assertEqual((actual['action'],actual['target'],actual['input']),('phone','tap',dict(x=930,y=850)))
            self.assertEqual(state['purpose']['checkedInput'],dict(x=930,y=850))
            changed=screen(pkg,[node('Thread',80),node('Draft',800,True,True),node('Different control',850,x=930)])
            with self.assertRaises(ValueError):brain.choose(cfg,dict(obs,android=changed),screen=b'frame')

    def test_duplicate_visible_label_is_bound_to_unique_clickable_parent(self):
        # Two unrelated apps with the same accessibility-tree pattern.
        for pkg,label in (("org.example.chat","Messages"),("org.example.calendar","Events")):
            parent=dict(node(label,930,x=700),clickable=True,bounds=[600,897,800,962])
            child=node(label,944,x=700)
            different=dict(node("Other",930,x=900),clickable=True,bounds=[800,897,1000,962])
            u=screen(pkg,[parent,child,different])
            self.assertEqual(android.canonical_control_index(u,1),0)
            for index in (0,1):
                raw,bound=android.selected_plan_input("tap",{"x":700,"y":944},u,index)
                self.assertEqual(raw,{})
                self.assertEqual(bound,{"x":700,"y":930})
            with self.assertRaises(ValueError):
                android.selected_plan_input("tap",{"x":900,"y":930},u,0)
            # Same text elsewhere is not the same target.
            other_child=node(label,944,x=900)
            ambiguous=screen(pkg,[parent,child,different,other_child])
            self.assertEqual(android.canonical_control_index(ambiguous,3),3)
            with self.assertRaises(ValueError):
                android.selected_plan_input("tap",{"x":900,"y":944},ambiguous,0)
            # A child inside overlapping actionable regions is ambiguous:
            # no cross-control or submit authority is gained.
            overlay=dict(node("Send",944,x=710),clickable=True,bounds=[690,938,740,953])
            conflict=screen(pkg,[parent,child,overlay])
            self.assertEqual(android.canonical_control_index(conflict,1),1)
            with self.assertRaises(ValueError):
                android.selected_plan_input("tap",{"x":700,"y":944},conflict,0)
            # Native accessible layouts may expose a full-screen clickable
            # canvas behind a smaller navigation control. Its center is
            # elsewhere; it must not invalidate the uniquely nested control.
            canvas=dict(node("Content canvas",481,x=500),clickable=True,bounds=[0,0,1000,962])
            nested=screen(pkg,[parent,child,canvas])
            self.assertEqual(android.canonical_control_index(nested,1),0)
            self.assertEqual(android.selected_plan_input("tap",{"x":700,"y":944},nested,0)[1],
                             {"x":700,"y":930})

    def test_native_actionable_center_with_passive_layout_and_true_conflicts(self):
        # Same native hierarchy structure as the retained measured omission:
        # a clickable control and an inert resource node at its exact center.
        for pkg,label in (('org.example.library','Find'),('org.example.planner','Today')):
            item=dict(node(label,72,x=901),clickable=True,bounds=[801,48,1000,96])
            inert=node('resource-node',72,x=901)
            parent=dict(node('Content canvas',481,x=500),clickable=True,bounds=[0,0,1000,962])
            u=screen(pkg,[item,inert,parent])
            point=dict(x=901,y=72)
            for verb in ('tap','hold'):
                self.assertIs(android.reviewed_control(u,verb,point),item)
                menu=android.direct_action_menu(u,[verb])
                self.assertEqual(menu[f'{verb} #0: {label}']['input'],point)
                result,binding=android.direct_action_input(u,menu[f'{verb} #0: {label}'],{})
                self.assertEqual(result,point)
                self.assertEqual(binding['label'],label)
                for competitor in (dict(inert,clickable=True),
                                   dict(node('Other',80,x=910),clickable=True,bounds=[890,60,930,100])):
                    overlap=screen(pkg,[item,inert,parent,competitor])
                    self.assertIsNone(android.reviewed_control(overlap,verb,point))
                    self.assertNotIn(f'{verb} #0: {label}',android.direct_action_menu(overlap,[verb]))
            submit=dict(node('Send',72,x=901),clickable=True,bounds=[801,48,1000,96])
            self.assertIs(android.control(screen(pkg,[item,inert,submit]),'tap',point),submit)
            self.assertNotIn(f'tap #0: {label}',android.direct_action_menu(screen(pkg,[item,inert,submit]),['tap']))
            self.assertIsNone(android.control(screen(pkg,[item,inert,submit,dict(submit,label='Publish')]),'tap',point))
            self.assertIs(android.control(screen(pkg,[inert]),'tap',point),inert)
            self.assertIsNone(android.control(screen(pkg,[inert,dict(inert,label='other')]),'tap',point))

    def test_focused_editor_center_ignores_passive_node_but_not_interactive_peer(self):
        editor=dict(node('Draft',700,True,True,x=500),clickable=True,bounds=[300,650,700,750])
        inert=node('layout',700,x=500)
        point=dict(x=500,y=700)
        u=screen('org.example.editor',[editor,inert])
        self.assertIs(android.control(u,'tap',point),editor)
        self.assertIsNone(android.control(screen(u['package'],[editor,dict(inert,clickable=True)]),'tap',point))
        submit=dict(inert,label='Send',clickable=True)
        self.assertIs(android.control(screen(u['package'],[editor,inert,submit]),'tap',point),submit)

    def test_empty_prose_list_uses_only_validated_structured_action(self):
        pkg="org.example.chat";goal="Reply to your friend"
        g=dict(purpose.fresh(),goal=goal,ids=[7],instructions=[goal],
               assignment=dict(goal=goal,ids=[7]),tests=["Verified delivered reply"])
        parent=dict(node("Messages",930,x=700),clickable=True,bounds=[600,897,800,962])
        child=node("Messages",944,x=700)
        other=dict(node("Profile",930,x=900),clickable=True,bounds=[800,897,1000,962])
        u=screen(pkg,[parent,child,other]);u["view"]="old"
        task=dict(request=7,status="active",mode="general",requestText=goal)
        obs=dict(purpose=g,available=dict(phone=["tap","back"]),phoneTask=task,android=u,
                 phoneHeld=True,ownerReadThrough=7)
        cfg=dict(model="local",slot=False,vision=False,personality="")
        proposal=dict(change="continue",goal=goal,tests=["Verified delivered reply"],steps=[],checks=[],
                      result="proceed",gap="",next="phone",operation="phone/tap",controlIndex=0,
                      operationInput={"x":700,"y":944})
        review=dict(approve=True,condition="Navigate to Messages",operation="phone/tap",controlIndex=1)
        with patch.object(brain,"_complete",side_effect=[proposal.copy(),review]):
            p,ok,reason=brain.deliberate(cfg,obs,None,None)
        self.assertTrue(ok,reason);self.assertEqual(p["controlIndex"],0)
        self.assertIn("Messages",p["steps"][0]);self.assertEqual(p["checkedInput"],{"x":700,"y":930})
        self.assertEqual(p["operationInput"],{});self.assertNotIn("checkedInputView",p)
        s=dict(purpose=g,phoneTask=task);purpose.apply(s,p,reason,1)
        self.assertEqual(s["purpose"]["assignment"]["goal"],goal)
        # An unrelated frame may animate while the named control remains
        # at exactly the verified position and package.
        changed=dict(u,view="new")
        with patch.object(brain,"_complete",side_effect=AssertionError("already reviewed")):
            actual=brain.choose(cfg,dict(obs,purpose=s["purpose"],android=changed))
        self.assertEqual(actual["input"],{"x":700,"y":930})
        # Changed target identity, package, or a raw coordinate must not be
        # treated as the reviewed named control.
        wrong=dict(changed,package="org.example.other")
        with self.assertRaises(ValueError):brain.choose(cfg,dict(obs,purpose=s["purpose"],android=wrong))
        other_review=dict(review,controlIndex=2)
        with patch.object(brain,"_complete",side_effect=[proposal.copy(),other_review]):
            _,ok,_=brain.deliberate(cfg,obs,None,None)
        self.assertFalse(ok)

    def test_selected_focus_and_keyboard_use_exact_operation_contract(self):
        for pkg in ('org.example.chat','org.example.notes'):
            g=dict(purpose.fresh(),goal='Reply',ids=[7],instructions=['Reply'],assignment=dict(goal='Reply',ids=[7]),tests=['Actual reply'])
            u=screen(pkg,[node('Thread',80),node('Message...',800,True,False)])
            task=dict(request=7,status='active',mode='general',requestText='Reply')
            obs=dict(purpose=g,available=dict(phone=['tap','type','back']),phoneTask=task,android=u,phoneHeld=True,ownerReadThrough=7)
            cfg=dict(model='local',slot=False,vision=False,personality='')
            proposal=dict(change='continue',goal='Reply',steps=['Focus editor'],tests=['Actual reply'],checks=[],
                          result='proceed',gap='',next='phone',operation='phone/tap',controlIndex=1,
                          operationInput={'text':'Draft for later'})
            review=dict(approve=True,condition='Focus editor',operation='phone/tap',controlIndex=1)
            with patch.object(brain,'_complete',side_effect=[proposal,review]) as model:
                p,ok,reason=brain.deliberate(cfg,obs,None,None)
                inspected=json.loads(model.call_args_list[-1].args[0]['messages'][1]['content'])
                self.assertEqual(inspected['proposal']['operationInput'],{})
                self.assertEqual(inspected['selectedOperationSchema']['properties'],{})
            self.assertTrue(ok,reason)
            self.assertEqual(p['checkedInput'],{'x':300,'y':800})
            self.assertNotIn('text',p['checkedInput'])
            state=dict(purpose=g,phoneTask=task);purpose.apply(state,p,reason,1)
            with patch.object(brain,'_complete') as model:
                decision=brain.choose(cfg,dict(obs,purpose=state['purpose']))
                model.assert_not_called()
            self.assertEqual(decision['input'],{'x':300,'y':800})
            self.assertEqual(decision['target'],'tap')
            # Unrelated text is never an input for an unlabelled gesture,
            # nor for the selected installed app destination.
            with self.assertRaises(ValueError):android.selected_plan_input('tap',{'text':'x'},u,-1)
            self.assertEqual(android.plan_input_schema('swipe')['required'],['x','y','x2','y2'])
            self.assertEqual(android.plan_input_schema('type',1)['properties'],{})

    def test_action_grammar_excludes_cross_verb_argument_mixtures(self):
        grammar=android.action_input_options_schema(['tap','hold','swipe','open','browse','store','compose','type'])
        shapes={frozenset(v['required']) for v in grammar['anyOf']}
        self.assertEqual(shapes,{frozenset(x) for x in ((),('x','y'),('x','y','x2','y2'),('package',),('url',),('text',),('package','media'))})
        self.assertTrue(all(v['additionalProperties'] is False for v in grammar['anyOf']))
        self.assertEqual(android.action_input_options_schema(['back','type'])['properties'],{})

    def test_actual_placeholder_echo_focus_is_general_and_never_types_or_submits(self):
        for pkg,label in [('org.example.chat','Message...'),('org.example.notes','New note')]:
            u=screen(pkg,[node('Thread',80),node(label,800,True,False),dict(node('Send',930),clickable=True)])
            raw={'text':label,'media':'placeholder'}
            normalized,bound=android.selected_plan_input('tap',raw,u,1)
            self.assertEqual(normalized,{})
            self.assertEqual(bound,{'x':300,'y':800})
            for index in (-1,0,2):
                with self.assertRaises(ValueError):android.selected_plan_input('tap',raw,u,index)
            with self.assertRaises(ValueError):android.selected_plan_input('tap',{'text':'Wrong target','media':'placeholder'},u,1)
            with self.assertRaises(ValueError):android.selected_plan_input('tap',dict(raw,x=300,y=930),u,1)

    def test_invalid_package_browse_is_rejected_then_open_is_bound_to_exact_app(self):
        for installed in ('com.example.chat','org.example.notes'):
            goal='Use installed app'
            g=dict(purpose.fresh(),goal=goal,ids=[7],instructions=[goal],
                   assignment=dict(goal=goal,ids=[7]),tests=['Observed result'])
            u=screen(android.ROOM,[node('Room')])
            u.update(apps=[android.ROOM,installed,'org.example.other'],view='room')
            t=dict(request=7,status='active',mode='general',requestText=goal)
            obs=dict(purpose=g,available=dict(phone=['open','browse','back']),phoneTask=t,android=u,
                     phoneHeld=True,ownerReadThrough=7)
            cfg=dict(model='local',slot=False,vision=True,personality='')
            base=dict(change='continue',goal=goal,steps=['Open installed application'],tests=['Observed result'],
                      checks=[],result='proceed',gap='',next='phone',controlIndex=-1)
            bad=dict(base,operation='phone/browse',operationInput=dict(package=installed))
            with patch.object(brain,'_complete',return_value=bad) as call:
                _,ok,why=brain.deliberate(cfg,obs,None,None,b'frame')
            self.assertFalse(ok)
            self.assertEqual(call.call_count,1) # No preflight or actuator.
            self.assertIn('HTTPS',why)
            self.assertEqual(g['assignment']['goal'],goal)
            g['gap']=why
            good=dict(base,operation='phone/open',operationInput=dict(package=installed))
            checked=dict(approve=True,condition='Open installed app',operation='phone/open',controlIndex=-1)
            with patch.object(brain,'_complete',side_effect=[good,checked]) as call:
                proposal,ok,condition=brain.deliberate(cfg,obs,None,None,b'frame')
            self.assertTrue(ok,condition)
            self.assertEqual(proposal['checkedInput'],dict(package=installed))
            ctx=json.loads(call.call_args_list[0].args[0]['messages'][1]['content'][0]['text'])
            self.assertIn('HTTPS',ctx['operationArguments']['browse'])
            self.assertIn('package',ctx['operationArguments']['open'])
            state=dict(purpose=g,phoneTask=t);purpose.apply(state,proposal,condition,1)
            self.assertEqual(state['purpose']['assignment']['goal'],goal)
            obs['purpose']=state['purpose']
            with patch.object(brain,'_complete',side_effect=AssertionError('already reviewed')):
                actual=brain.choose(cfg,obs,screen=b'frame')
            self.assertEqual((actual['target'],actual['input']),('open',dict(package=installed)))
            wrong=dict(actual,input=dict(package='org.example.other'))
            with self.assertRaises(ValueError):
                purpose.guard(state,wrong,wrong)
            changed=dict(u,apps=[android.ROOM,'org.example.other'])
            with self.assertRaises(ValueError):
                brain.choose(cfg,dict(obs,android=changed),screen=b'frame')
            old=dict(obs['purpose']);old.pop('checkedInput')
            with self.assertRaises(ValueError):
                brain.choose(cfg,dict(obs,purpose=old),screen=b'frame')

    def test_plan_arguments_use_the_same_validator_for_web_app_and_touch(self):
        u=screen(android.ROOM,[node('Room')]);u.update(apps=[android.ROOM,'org.example.chat'],catalog=['org.example.reader'])
        self.assertEqual(android.checked_plan_input('browse',dict(url='https://example.com/help'),u),dict(url='https://example.com/help'))
        self.assertEqual(android.checked_plan_input('install',dict(package='org.example.reader'),u),dict(package='org.example.reader'))
        self.assertEqual(android.checked_plan_input('swipe',dict(x=500,y=900,x2=500,y2=100),u),dict(x=500,y=900,x2=500,y2=100))
        self.assertIsNone(android.checked_plan_input('tap',{},u,0))
        self.assertIsNone(android.checked_plan_input('type',{},u,0))
        self.assertEqual(android.checked_plan_input('store',dict(text='a notebook'),u),dict(text='a notebook'))
        for verb,args in (('open',dict(url='https://example.com')),('browse',dict(url='https://localhost')),
                          ('open',dict(package='org.example.absent')),('swipe',dict(x=500,y=900)),
                          ('tap',{}),('back',dict(package='org.example.chat')),
                          ('browse',dict(url='https://example.com',package='org.example.chat'))):
            with self.subTest(verb=verb,args=args),self.assertRaises(ValueError):
                android.checked_plan_input(verb,args,u)

    def test_focused_editor_index_and_implicit_keyboard_operation_are_equivalent(self):
        for pkg in ('org.example.chat','org.example.notes','org.example.calendar'):
            for verb in ('type','replace'):
                g=dict(purpose.fresh(),goal='Use app',ids=[7],instructions=['Use app'],
                       assignment=dict(goal='Use app',ids=[7]),tests=['Observed result'])
                u=screen(pkg,[node('Thread',80),node('Focused field',800,True,True),node('Separate field',850,True,False,x=850)])
                t=dict(request=7,status='active',mode='general',requestText='Use app')
                obs=dict(purpose=g,available=dict(phone=[verb,'back']),phoneTask=t,android=u,phoneHeld=True,ownerReadThrough=7)
                cfg=dict(model='local',slot=False,vision=True,personality='')
                plan=dict(change='continue',goal='Use app',tests=['Observed result'],steps=['Enter text'],
                          checks=[],result='proceed',gap='',next='phone',operation='phone/'+verb,controlIndex=-1)
                review=dict(approve=True,condition='Use focused editor',operation='phone/'+verb,controlIndex=1)
                with patch.object(brain,'_complete',side_effect=[plan.copy(),review]):
                    p,ok,c=brain.deliberate(cfg,obs,None,None,b'frame')
                self.assertTrue(ok)
                self.assertEqual(p['controlIndex'],1)
                state=dict(purpose=g,phoneTask=t);purpose.apply(state,p,c,1)
                obs['purpose']=state['purpose']
                self.assertEqual(state['purpose']['checkedControl']['label'],'Focused field')
                with patch.object(brain,'_complete',return_value=dict(action='phone',target=verb,text='Meaningful text',intent='Enter text')):
                    selected=brain.choose(cfg,obs,screen=b'frame')
                self.assertEqual(selected['input'],{'text':'Meaningful text'})
                # A different editable field, even if focused later, must
                # force fresh review rather than silently redirecting entry.
                shifted=screen(pkg,[node('Thread',80),node('Focused field',800,True,False),node('Separate field',850,True,True,x=850)])
                with patch.object(brain,'_complete',return_value=dict(action='phone',target=verb,text='Meaningful text',intent='Enter text')),self.assertRaises(ValueError):
                    brain.choose(cfg,dict(obs,android=shifted),screen=b'frame')
                # The review cannot point to a different, unfocused editor.
                g=dict(g,phase='plan')
                with patch.object(brain,'_complete',side_effect=[plan.copy(),dict(review,controlIndex=2)]):
                    _,ok,_=brain.deliberate(cfg,dict(obs,purpose=g),None,None,b'frame')
                self.assertFalse(ok)

    def test_memory_barrier_survives_restart_and_requires_reconciled_device_change(self):
        pkg='org.example.chat'
        g=dict(purpose.fresh(),goal='Watch received media',ids=[7],instructions=['Watch received media'],
               assignment=dict(goal='Watch received media',ids=[7]),tests=['Observed video'])
        t=dict(request=7,status='active',mode='general',requestText='Watch received media')
        u=screen(pkg,[node('Selected attachment',400),node('Message',800,True,True)])
        before=tasks.fingerprint(u)
        purpose.mark_device_memory(g,t,before)
        g=json.loads(json.dumps(g))
        t=json.loads(json.dumps(t))
        self.assertTrue(purpose.recall_blocked(g,t,before))
        # Screen churn or input ack without a reconciled result does not unlock.
        changed=screen(pkg,[node('Playing',400)])
        after=tasks.fingerprint(changed)
        self.assertTrue(purpose.recall_blocked(g,t,after))
        t['proof']=dict(id='new-input')
        self.assertTrue(purpose.recall_blocked(g,t,after))
        t.pop('proof')
        t['lastObservedChange']=dict(operation='new-input',before=before,after=after)
        self.assertFalse(purpose.recall_blocked(g,t,after))
        purpose.mark_device_memory(g,t,after)
        self.assertTrue(purpose.recall_blocked(g,t,after))
        # A new request can independently consult preferences.
        self.assertFalse(purpose.recall_blocked(g,dict(t,request=8),after))
        # A remembered claim cannot count as actual external progress.
        g['phase']='act';g['next']='memory'
        state=dict(purpose=g,phoneTask=t,time=1,last='Found notebook note')
        purpose.finished(state,dict(action='memory',target='recall'),None)
        self.assertEqual(g['attempts'],0)
        self.assertFalse(g['verified'])
        obs=dict(purpose=dict(g,phase='plan',trace=[dict(action='memory recall',status='observed')]),
                 available=dict(phone=['tap','back'],memory=['recall','save']),phoneTask=t,
                 android=changed,phoneHeld=True,ownerReadThrough=7,
                 memories=[dict(kind='episode',title='I watched it',note='Invented playback'),
                           dict(kind='preference',title='Music she likes',note='Disco')])
        cfg=dict(model='local',slot=False,vision=True,personality='')
        proposed=dict(change='continue',goal='Watch received media',tests=['Observed video'],steps=['Inspect the player'],
                      checks=[],result='proceed',gap='',next='phone',operation='phone/tap',controlIndex=-1,operationInput=dict(x=500,y=400))
        reviewed=dict(approve=True,condition='Inspect player',operation='phone/tap',controlIndex=-1)
        with patch.object(brain,'_complete',side_effect=[proposed,reviewed]) as call:
            output,ok,_=brain.deliberate(cfg,obs,None,None,b'frame')
        self.assertTrue(ok)
        spec=call.call_args_list[0].args[0]['response_format']['json_schema']['schema']
        self.assertNotIn('memory',spec['properties']['next']['enum'])
        context=json.loads(call.call_args_list[0].args[0]['messages'][1]['content'][0]['text'])
        self.assertIn('memoryBarrier',context)
        self.assertIn('notebook context',context['memories'][0]['evidence'])
        self.assertEqual(context['memories'][0]['title'],'Music she likes')
        self.assertFalse(g['verified'])

    def test_independent_intake_keeps_old_outcome_suspended_not_refined(self):
        for pkg,newgoal in (('org.example.chat','Find new people to meet'),
                            ('org.example.notes','Organize the project notes'),
                            ('org.example.reader','Browse new books')):
            oldgoal='Reply to an existing friend'
            g=dict(purpose.fresh(),goal=oldgoal,assignment=dict(goal=oldgoal,ids=[7]),ids=[7],
                   instructions=[oldgoal],incoming=[newgoal],tests=['Reply delivered'],verified={'message':1})
            t=dict(request=7,status='active',mode='general',requestText=oldgoal)
            u=screen(pkg,[node('Old thread',80),node('Draft',800,True,True),node('Back',97,x=45)])
            obs=dict(purpose=g,available=dict(phone=['tap','back','type'],memory=['recall']),
                     phoneTask=t,android=u,phoneHeld=True,ownerReadThrough=8)
            cfg=dict(model='local',slot=False,vision=True,personality='')
            report=dict(speechAct='instruction',settled=False,quote='',more=False,
                        assignmentRelation='new_now',newGoal=newgoal,binding='general')
            proposal=dict(change='interrupt',goal=newgoal,binding='general',suggestions=[],later=[],
                          tests=['Observe new destination'],steps=['Navigate away from old draft'],checks=[],result='proceed',
                          gap='',next='phone',operation='phone/back',controlIndex=-1)
            # Prior actual failure: a planner labels the independent goal as
            # a refinement. The independent intake result prevents approval.
            oldproposal=dict(proposal,change='refine',goal=oldgoal)
            with patch.object(brain,'_complete',side_effect=[report,oldproposal]) as calls:
                _,ok,_=brain.deliberate(cfg,obs,None,None,b'frame')
            self.assertFalse(ok)
            self.assertEqual(g['assignment']['goal'],oldgoal)
            context=json.loads(calls.call_args_list[1].args[0]['messages'][1]['content'][0]['text'])
            self.assertEqual(context['purpose']['goal'],newgoal)
            self.assertEqual(context['purpose']['verified'],{})
            self.assertEqual(context['previousAssignment']['goal'],oldgoal)
            review=dict(approve=True,condition='Navigate',operation='phone/back',controlIndex=-1)
            with patch.object(brain,'_complete',side_effect=[report,proposal,review]):
                p,ok,c=brain.deliberate(cfg,obs,None,None,b'frame')
            self.assertTrue(ok)
            s=dict(purpose=dict(g,incoming=[8]),phoneTask=t,readThrough=8)
            purpose.apply(s,p,c,1)
            self.assertEqual(s['purpose']['assignment'],dict(goal=newgoal,ids=[8]))
            self.assertEqual(s['purpose']['verified'],{})
            self.assertEqual(s['purpose']['later'][0]['assignment'],dict(goal=oldgoal,ids=[7]))
            self.assertEqual(s['purpose']['later'][0]['verified'],{'message':1})
            self.assertIsNone(purpose.intake_scope(g,dict(report,newGoal='Invented unquoted goal')))
            self.assertIsNone(purpose.intake_scope(g,dict(report,assignmentRelation='refine')))

    def test_requeue_exact_acknowledged_instruction_and_isolate_old_draft(self):
        db=sqlite3.connect(':memory:')
        db.execute('create table messages(id integer, sender text, body text)')
        db.executemany('insert into messages values(?,?,?)',[(7,'owner','Reply to existing friend'),(8,'owner','Find new friends in the feed')])
        oldgoal='Reply to existing friend';newgoal='Find new friends in the feed'
        g=dict(purpose.fresh(),goal=oldgoal,assignment=dict(goal=oldgoal,ids=[7]),ids=[7,8],
               instructions=[oldgoal,newgoal],tests=['Reply delivered'],verified={'message':1},targetVerified={'message':1},
               steps=['Send duplicate'],phase='act',next='phone',checkedOperation='phone/tap')
        t=tasks.fresh(0,oldgoal,package='org.example.chat',request=8)
        t.update(mode='general',directed=True,authorityIds=[7,8])
        u=screen('org.example.chat',[node('Old friend',80),node('Old draft',800,True,False),node('Send',850,x=930)])
        t['draftObservation']=dict(package=u['package'],key=tasks.label_hash('Old draft'),request=8,
                                   composerAnchors=tasks.composer_anchors(u))
        s=dict(purpose=g,phoneTask=t,readThrough=8)
        with self.assertRaises(ValueError):purpose.requeue_read_instruction(s,db,7,oldgoal)
        self.assertTrue(purpose.requeue_read_instruction(s,db,8,newgoal))
        self.assertEqual(db.execute('select count(*) from messages').fetchone()[0],2)
        self.assertEqual(s['readThrough'],8)
        self.assertEqual(g['incoming'],[8]);self.assertEqual(g['ids'],[7])
        self.assertNotIn('checkedOperation',g)
        self.assertEqual(g['verified'],{'message':1});self.assertEqual(g['targetVerified'],{'message':1})
        self.assertTrue(t['recheckForAssignment'])
        proposal=dict(change='interrupt',goal=newgoal,binding='general',suggestions=[],later=[],
                      tests=['Observe new feed'],steps=['Leave old draft'],checks=[],result='proceed',gap='',next='phone',
                      operation='phone/back',controlIndex=-1)
        view=dict(g,incoming=[newgoal],instructions=[oldgoal])
        obs=dict(purpose=view,available=dict(phone=['tap','back','type']),phoneTask=t,android=u,phoneHeld=True,ownerReadThrough=8)
        cfg=dict(model='local',slot=False,vision=True,personality='')
        with patch.object(brain,'_complete',side_effect=[proposal,dict(approve=True,condition='Navigate',operation='phone/back',controlIndex=-1)]):
            p,ok,c=brain.deliberate(cfg,obs,None,None,b'frame')
        self.assertTrue(ok)
        purpose.apply(s,p,c,1)
        current=s['purpose']
        self.assertEqual(current['assignment'],dict(goal=newgoal,ids=[8]))
        self.assertEqual(current['later'][0]['assignment'],dict(goal=oldgoal,ids=[7]))
        self.assertEqual(current['later'][0]['verified'],{'message':1})
        self.assertNotIn('ownerConfirmedIntake',current['later'][0])
        self.assertTrue(tasks.generalize(s,u,2,8,newgoal))
        current_task=s['phoneTask']
        self.assertNotEqual(current_task['id'],t['id'])
        self.assertEqual(current_task['authorityIds'],[8])
        self.assertTrue(tasks.foreign_composer(current_task,u))
        self.assertTrue(tasks.editor_mismatch(current_task,u,newgoal))
        self.assertTrue(tasks.stale_submission(current_task,dict(target='tap',input=dict(x=930,y=850)),u,newgoal))
        self.assertTrue(tasks.stale_typing(current_task,dict(target='type',input=dict(text='Another')),u,newgoal))
        self.assertFalse(tasks.stale_submission(current_task,dict(target='back',input={}),u,newgoal))
        self.assertFalse(tasks.foreign_composer(current_task,screen(u['package'],[node('New feed',300)])))

    def test_later_replay_preserves_newer_owner_instruction_and_queue(self):
        db=sqlite3.connect(':memory:')
        db.execute('create table messages(id integer, sender text, body text)')
        old='Reply to existing friend'; prior='Discover new friends'; newest='Tell your friend what you like about her'
        db.executemany('insert into messages values(?,?,?)',[(7,'owner',old),(8,'owner',prior),(9,'owner',newest)])
        g=dict(purpose.fresh(),goal=old,assignment=dict(goal=old,ids=[7]),ids=[7,8],incoming=[9],
               verified={'message':1},later=[dict(purpose.fresh(),goal='Practice',ids=[6])],phase='plan')
        t=tasks.fresh(0,old,request=8);t.update(mode='general',authorityIds=[7,8])
        state=dict(purpose=g,phoneTask=t,readThrough=9)
        self.assertTrue(purpose.requeue_superseded_instruction(state,db,8,prior,9,newest))
        self.assertEqual(g['ids'],[7])
        self.assertEqual(g['incoming'],[9])
        self.assertEqual(g['assignment'],dict(goal=old,ids=[7]))
        self.assertEqual(g['verified'],{'message':1})
        self.assertEqual([x['goal'] for x in g['later']],[prior,'Practice'])
        self.assertEqual(g['later'][0]['assignment'],dict(goal=prior,ids=[8]))
        self.assertEqual(t['authorityIds'],[7])
        self.assertEqual(db.execute('select count(*) from messages').fetchone()[0],3)
        with self.assertRaises(ValueError):purpose.requeue_superseded_instruction(state,db,8,prior,9,newest)

    def test_multiple_new_owner_outcomes_do_not_discard_deferred_prior_work(self):
        old='Check messages'; immediate='Tell her why you like her'; second='Ask the new friend a personal question'; deferred='Discover new friends'
        g=dict(purpose.fresh(),goal=old,assignment=dict(goal=old,ids=[7]),ids=[7],
               incoming=[immediate,second],instructions=[old],verified={'message':1},
               later=[dict(purpose.fresh(),goal=deferred,ids=[8],assignment=dict(goal=deferred,ids=[8]),deferredHandoff=True)])
        t=dict(request=7,status='active',mode='general',requestText=old)
        u=screen('org.example.chat',[node('Conversation',80),node('Back',97,x=45)])
        obs=dict(purpose=g,available=dict(phone=['tap','back']),phoneTask=t,android=u,phoneHeld=True,ownerReadThrough=10)
        cfg=dict(model='local',slot=False,vision=True,personality='')
        rows=[self.intake_row(0,'new_now',immediate),self.intake_row(1,'new_now',second)]
        report=dict(items=rows)
        # A partial classifier cannot consume the unseen second message.
        with patch.object(brain,'_complete',side_effect=[report,dict(items=rows[:1])]):
            _,ok,_=brain.deliberate(cfg,obs,None,None,b'frame')
        self.assertFalse(ok)
        with patch.object(brain,'_complete',side_effect=[report,report]):
            p,ok,c=brain.deliberate(cfg,obs,None,None,b'frame')
        self.assertTrue(ok);self.assertEqual(p['change'],'ordered_intake')
        state=dict(purpose=dict(g,incoming=[9,10]),phoneTask=t,readThrough=10)
        purpose.apply(state,p,c,1)
        current=state['purpose']
        self.assertEqual(current['assignment'],dict(goal=immediate,ids=[9]))
        self.assertEqual([a['goal'] for a in current['later']],[second,deferred,old])
        self.assertEqual(current['later'][0]['assignment']['ids'],[10])

    @staticmethod
    def intake_row(i,relation,goal='',guidance=(),priority='normal',priorityClause='',**other):
        return dict(index=i,relation=relation,goal=goal,laterGoals=[],guidance=list(guidance),
                    guidanceFor='next' if relation=='refine' else 'none',
                    priority=priority,priorityClause=priorityClause,binding='general',
                    workKind='general',sameApp=False,**other)

    def test_ordered_intake_retains_latest_exclusive_goal_not_earlier_tactic(self):
        for pkg,old,tactic,outcome,recipient in [
            ('org.example.chat','Reply to friend','Start generic and get more specific as she warms up to you','Text Jamie now. It is your only focus.','Jamie'),
            ('org.example.mail','Review daily mail','Use a polite opening and a formal tone','Email Casey now. It is your only focus.','Casey')]:
            guide='Remember what matters to each person.'
            inputs=[tactic,guide,outcome]
            g=dict(purpose.fresh(),goal=old,assignment=dict(goal=old,ids=[7]),ids=[7],
                   incoming=inputs,instructions=[old],targetPackage=pkg,
                   scheduler=dict(kind='android',priority=4),
                   recipientScope=dict(package=pkg,mode='exact',label=recipient,thread=tasks.label_hash(recipient)),
                   verified={'message':1})
            t=tasks.fresh(0,old,package=pkg,request=7);t.update(mode='general',directed=True,authorityIds=[7])
            obs=dict(purpose=g,available=dict(phone=['tap','back']),phoneTask=t,
                     android=screen(pkg,[node(recipient,80),node('Back',97,x=45)]),phoneHeld=True,ownerReadThrough=10)
            rows=[self.intake_row(0,'refine',guidance=[tactic]),self.intake_row(1,'refine',guidance=[guide]),
                  dict(self.intake_row(2,'new_now',outcome,priority='exclusive',priorityClause='It is your only focus.'),workKind='android',sameApp=True)]
            cfg=dict(model='local',slot=False,vision=False,personality='')
            report=dict(items=rows)
            with patch.object(brain,'_complete',side_effect=[report,report]) as complete:
                p,ok,c=brain.deliberate(cfg,obs,None,None)
            self.assertTrue(ok,c)
            for call in complete.call_args_list:
                data=json.loads(call.args[0]['messages'][1]['content'])
                self.assertEqual([x['text'] for x in data['messages']],inputs)
            state=dict(purpose=dict(g,incoming=[8,9,10]),phoneTask=t,readThrough=10)
            purpose.apply(state,p,c,1)
            current=state['purpose']
            self.assertEqual(current['assignment'],dict(goal=outcome,ids=[10]))
            self.assertEqual(current['targetPackage'],pkg);self.assertEqual(current['recipientScope']['label'],recipient)
            self.assertEqual(state['phoneTask']['request'],10)
            self.assertEqual([x['source_id'] for x in current['constraints']],[10,8,9])
            self.assertEqual(current['later'][0]['assignment']['ids'],[7])
            self.assertEqual(current['later'][0]['verified'],{'message':1})
            self.assertTrue(current['scheduler']['exclusive'])
            self.assertFalse(purpose.itinerary_tick(state,9999,True))

    def test_ordered_intake_rejects_tactic_as_goal_or_latest_omission(self):
        inputs=['Keep this brief.','Send the report now.']
        normal=[self.intake_row(0,'refine',guidance=[inputs[0]]),self.intake_row(1,'new_now',inputs[1])]
        wrong=[self.intake_row(0,'new_now',inputs[0]),self.intake_row(1,'dialogue')]
        self.assertIsNone(purpose.agree_ordered_intake(inputs,dict(items=normal),dict(items=wrong)))
        self.assertIsNone(purpose.agree_ordered_intake(inputs,dict(items=normal),dict(items=normal[:1])))
        self.assertIsNone(purpose.agree_ordered_intake(inputs,dict(items=normal),dict(items=[normal[0],normal[0]])))

    def test_contradictory_intake_review_uses_only_grounded_new_owner_clauses(self):
        old='Check messages'; first='Tell her why you like her'; second='Ask her something personal'
        g=dict(goal=old,assignment=dict(goal=old,ids=[7]),incoming=[first,'Also you made a new friend. '+second])
        raw=dict(speechAct='question',assignmentRelation='new_now',newGoal=old,binding='general',laterGoals=[first,second])
        self.assertIsNone(purpose.intake_scope(g,raw))
        self.assertEqual(purpose.intake_candidates(g,raw),[first,second])
        fixed=purpose.resolve_intake_review(g,raw,dict(intent='instruction',goals=[first,second]))
        self.assertEqual(fixed['goal'],first)
        self.assertEqual(fixed['laterGoals'],[second])
        self.assertIsNone(purpose.resolve_intake_review(g,raw,dict(intent='instruction',goals=['Invented task'])))
        self.assertIsNone(purpose.resolve_intake_review(g,raw,dict(intent='uncertain',goals=[])))

    def test_independent_clause_form_keeps_owner_order_and_rejects_partial_review(self):
        old='Check messages'; first='Tell her why you like her'; second='Ask her something personal'
        g=dict(goal=old,assignment=dict(goal=old,ids=[7]),incoming=[first,'Also you made a new friend. '+second])
        raw=dict(speechAct='question',assignmentRelation='new_now',newGoal=old,binding='general',laterGoals=[second,first])
        self.assertEqual(purpose.intake_form_candidates(g,raw),[first,second])
        fixed=purpose.resolve_intake_forms(g,raw,dict(requested=[0,1]))
        self.assertEqual((fixed['goal'],fixed['laterGoals']),(first,[second]))
        for invalid in ([],[0],[1,0],[0,1,2],[True,1],[0,0]):
            self.assertIsNone(purpose.resolve_intake_forms(g,raw,dict(requested=invalid)))

    def test_contradictory_owner_intake_never_consumes_request_on_negative_review(self):
        old='Check messages'; first='Tell her why you like her'; second='Ask her something personal'
        g=dict(purpose.fresh(),goal=old,assignment=dict(goal=old,ids=[7]),ids=[7],
               incoming=[first,'Also you made a new friend. '+second],instructions=[old])
        obs=dict(purpose=g,available=dict(phone=['tap','back']),phoneTask=dict(request=7,status='active',mode='general'),
                 android=screen('org.example.chat',[node('Conversation',80),node('Back',97,x=45)]),phoneHeld=True,ownerReadThrough=10)
        cfg=dict(model='local',slot=False,vision=True,personality='')
        raw=dict(speechAct='question',settled=False,quote='',more=False,assignmentRelation='new_now',
                 newGoal=old,binding='general',laterGoals=[second,first])
        with patch.object(brain,'_complete',side_effect=[raw,dict(requested=[])]) as complete:
            _,ok,_=brain.deliberate(cfg,obs,None,None,b'frame')
        self.assertFalse(ok)
        self.assertEqual(len(complete.call_args_list),2)
        context=complete.call_args_list[1].args[0]['messages']
        self.assertEqual(json.loads(context[1]['content'])['messages'],
                         [dict(index=0,text=first),dict(index=1,text='Also you made a new friend. '+second)])
        self.assertIn('Independently',context[0]['content'])

    def test_autonomous_message_cannot_echo_owner_task_context(self):
        for goal,echo in [("Contact Avery; they are online now.","they are online now."),
                          ("Write to Casey, their appointment is tomorrow.","their appointment is tomorrow.")]:
            g=dict(assignment=dict(goal=goal),instructions=[goal],requiredEffects={'message':goal})
            self.assertTrue(brain.copied_owner_instruction(g,echo))
            self.assertFalse(brain.copied_owner_instruction(g,'Hi! What have you been up to?'))
        literal='I hope you are well.'
        g=dict(assignment=dict(goal='Send "'+literal+'"'),requiredEffects={'message':'explicit'})
        self.assertFalse(brain.copied_owner_instruction(g,literal))
        self.assertFalse(brain.copied_owner_instruction(dict(assignment=dict(goal='Type this note: '+literal)),literal))

    def test_copied_verified_editor_draft_requires_original_replacement(self):
        pkg='org.example.chat';goal='Text Avery; they are online now.'
        g=dict(purpose.fresh(),goal=goal,assignment=dict(goal=goal,ids=[7]),instructions=[goal],ids=[7],
               requiredEffects={'message':goal},completionCriteria=['Actual reply'])
        scope=dict(package=pkg,mode='exact',label='Avery',thread=tasks.label_hash('Avery'))
        g['recipientScope']=scope
        t=dict(mode='general',request=7,status='active',effectAuthority={'message':goal})
        txt='they are online now.'
        u=screen(pkg,[node('Avery',80),dict(node(txt,800,True,True),clickable=True,bounds=[150,750,700,850]),
                      dict(node('Send',800,x=930),clickable=True,bounds=[850,750,980,850])])
        t['composerBinding']=dict(package=pkg,request=7,key=tasks.label_hash(txt),anchors=tasks.composer_anchors(u))
        obs=dict(purpose=g,composerState=tasks.composer_state(t,u,goal),available=dict(phone=['tap','type','replace','delete','enter','back'],wait=[]))
        cfg=dict(model='local',slot=False,vision=False)
        with patch.object(brain,'_complete',return_value=dict(choice='replace entire focused draft',input={'text':'Hi! How has your day been?'},intent='Speak directly to Avery')) as call:
            d=brain.direct_phone_decide(cfg,obs,u,t,None)
        spec=call.call_args.args[0]['response_format']['json_schema']['schema']
        self.assertNotIn('tap #2: Send',spec['properties']['choice']['enum'])
        self.assertNotIn('criteria',spec['properties']);self.assertNotIn('checks',spec['properties'])
        self.assertEqual(d['target'],'replace')

    def test_direct_action_menu_binds_measured_controls_and_preserves_raw_gestures(self):
        for package in ('org.example.chat','org.example.notes'):
            editor=dict(node('Message...',900,True,False),clickable=True,bounds=[100,850,600,950])
            send=dict(node('Send',900,x=930),clickable=True,bounds=[850,850,990,950])
            u=screen(package,[editor,send])
            menu=android.direct_action_menu(u,['tap','hold','swipe','type','open'])
            focus=menu['tap #0: Message... [editable field]']
            data,binding=android.direct_action_input(u,focus,{'text':'future reply'})
            self.assertEqual(data,{'x':300,'y':900});self.assertEqual(binding['package'],package)
            self.assertIn('tap at visual coordinates',menu);self.assertIn('swipe',menu)
            with self.assertRaises(ValueError):android.direct_action_input(u,focus,{'x':930,'y':900})
            with self.assertRaises(ValueError):android.direct_action_input(u,menu['tap #1: Send'],{'text':'unreviewed'})
            self.assertEqual(android.direct_action_input(u,menu['type text in focused editor'],{'text':'✨'*701})[0],{'text':'✨'*701})

    def test_distinct_public_composer_is_not_private_conversation(self):
        for pkg in ('com.example.video','org.example.community'):
            ui=screen(pkg,[node('A different creator'),dict(label='Add comment...',x=400,y=850,editable=True,focused=True)])
            t=dict(mode='general')
            self.assertTrue(tasks.editor_mismatch(t,ui,'Reply to messages from my friend'))
            self.assertFalse(tasks.editor_mismatch(t,ui,'Comment on the current video and reply to comments'))
            ui['nodes']=[dict(label='Write a message',x=400,y=850,editable=True,focused=True)]
            self.assertFalse(tasks.editor_mismatch(t,ui,'Reply to messages from my friend'))

if __name__=='__main__':unittest.main()
