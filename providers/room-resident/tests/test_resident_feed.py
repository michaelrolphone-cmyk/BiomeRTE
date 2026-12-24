import unittest
from unittest.mock import patch
import test_tiktok_world as fixtures
from test_tiktok_world import node,video,APP
from test_comments import drawer
import brain, resident_feed as feed


def clip(name='blue',liked=False,followed=False):
    return video(name,liked)+[node('Following' if followed else 'Follow',927,345),
                              node('Read or add comments. 66 comments',925,510)]


class PersonalFeed(unittest.TestCase):
    setUp=fixtures.TikTokWorld.setUp
    screen=fixtures.TikTokWorld.screen
    run_step=fixtures.TikTokWorld.run_step

    def test_own_decision_and_all_three_receipts(self):
        self.screen(*clip())
        choice=feed.pending(self.w,self.now)
        self.assertEqual(choice['controls'],['like','follow','comment'])
        obs=self.w.observe(self.now)
        obs['feedChoice']=choice
        with patch.object(brain,'_complete',return_value=dict(like=True,follow=True,comment='Great jump!',reason='Dance')) as infer:
            d=brain.choose(dict(model='local',slot=False,vision=False),obs)
        self.assertEqual(infer.call_args.args[0]['response_format']['json_schema']['name'],'for_you')
        feed.apply_choice(self.w,self.now,choice,d['choice'])
        self.assertEqual(self.run_step('tap')['y'],400)
        self.screen(*clip(liked=True))
        self.run_step()
        self.assertEqual(self.run_step('tap')['y'],345)
        self.screen(*clip(liked=True,followed=True))
        self.run_step()
        self.assertEqual(self.run_step('tap')['y'],510)
        self.screen(*drawer())
        self.assertEqual(self.run_step('type')['text'],'Great jump!')
        self.screen(*drawer('Great jump!'))
        self.run_step('tap')
        self.screen(*drawer(),node('Great jump!',200,555))
        self.run_step()
        self.assertEqual(self.w.s['phoneTask']['status'],'done')
        self.screen(*clip())
        self.assertIsNone(feed.pending(self.w,self.now))

    def test_skip_and_stale(self):
        self.screen(*clip())
        first=feed.pending(self.w,self.now)
        self.screen(*clip('red'))
        self.assertFalse(feed.apply_choice(self.w,self.now,first,dict(like=True)))
        seen=feed.pending(self.w,self.now)
        feed.apply_choice(self.w,self.now,seen,dict(like=False,follow=False,comment=''))
        self.assertIsNone(feed.pending(self.w,self.now))
        self.assertIsNone(self.w.s.get('phoneTask'))

    def test_personal_browse_resumes(self):
        self.screen(*clip())
        t=fixtures.TikTokWorld.start(self,'browse',count=2)
        self.assertIsNone(feed.pending(self.w,self.now))
        t.update(residentBrowse=True,viewer=False,directed=False)
        self.assertFalse(brain.quick_work(self.w,self.now))
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True))
        self.run_step('tap')
        self.screen(*clip(liked=True))
        self.run_step()
        self.assertIs(self.w.s['phoneTask'],t)
        self.run_step('swipe')

    def test_interrupted_before_dispatch(self):
        self.screen(*clip())
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True))
        brain.routine_turn(self.service,self.now)
        self.w.inbox('Stop now','owner-stop',self.now)
        self.assertIsNone(self.w.handset(self.ui,self.now+1)['command'])
        self.assertEqual(self.w.s['phoneTask']['status'],'cancelled')

    def test_selected_feed_and_manual_control(self):
        self.screen(*clip())
        self.w.pause(True,self.now)
        self.assertIsNone(feed.pending(self.w,self.now))
        self.assertIsNone(feed.options(dict(self.ui,physical=True)))
        self.assertIsNone(feed.options(dict(self.ui,sensitive=True)))
        self.assertIsNone(feed.options(dict(self.ui,nodes=clip()+[node('Friends',300,930,selected=True)])))

    def test_small_context_retry(self):
        from urllib.error import HTTPError
        import json,io
        state=dict(available={'phone':['open']},conversation=list(range(12)),objectNames=['too large'])
        reply=io.BytesIO(json.dumps(dict(choices=[dict(message=dict(content='{"action":"wait"}'))])).encode())
        error=HTTPError('local',400,'size',{},io.BytesIO(b'exceed_context_size_error'))
        body=dict(model='local',messages=[dict(role='system',content=brain.SYSTEM+brain.HANDSET+'Sophia'+brain.PRESENTATION),
            dict(role='user',content=[dict(type='text',text=json.dumps(state)),dict(type='image_url')])])
        with patch.object(brain.LOCAL,'open',side_effect=[error,reply]) as call:
            self.assertEqual(brain._complete(body,{})['action'],'wait')
            compact=json.loads(call.call_args.args[0].data)['messages']
        self.assertIn('Sophia',compact[0]['content'])
        self.assertEqual(compact[1]['content'][1]['type'],'image_url')
        self.assertEqual(json.loads(compact[1]['content'][0]['text'])['conversation'],[7,8,9,10,11])

    def test_delayed_confirmation_resumes_other_choices(self):
        self.screen(*clip())
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True,follow=True))
        self.run_step('tap',ack=False)
        uid=self.w.s['activity']['id']
        self.w.ack(dict(id=uid,ok=False,error='Lost response'),self.now)
        self.assertTrue(self.w.s['phoneTask']['verifyOnly'])
        self.screen(*clip(liked=True))
        self.assertEqual(self.w.s['phoneTask']['routine']['kind'],'follow')
        self.assertFalse(self.w.s['phoneTask'].get('verifyOnly'))
        self.assertEqual(self.run_step('tap')['y'],345)

    def test_nested_icon_is_not_a_second_action(self):
        rail=[n for n in clip() if n['label']!='Like']
        button=node('Like video. 297.2K likes',925,426,clickable=True)
        decoration=node('Like',928,417)
        layout=node('gl_',925,426,clickable=True)
        for other in (dict(decoration,clickable=True),dict(decoration,y=560)):
            self.screen(*rail,button,layout,other)
            self.assertNotIn('like',feed.options(self.ui)['controls'])
        self.screen(*rail,button,layout,decoration)
        seen=feed.pending(self.w,self.now)
        self.assertIn('like',seen['controls'])
        feed.apply_choice(self.w,self.now,seen,dict(like=True))
        self.assertEqual(self.run_step('tap'),dict(x=925,y=426))
        self.screen(*rail,dict(button,label='Unlike video. 297.2K likes'),layout,decoration)
        self.run_step()
        self.assertEqual(self.w.s['phoneTask']['step'],'Video liked')

    def test_live_like_receipt(self):
        self.screen(*clip())
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True,follow=True))
        self.run_step('tap')
        self.screen(*(n for n in clip() if n['label']!='Like'),node('Video liked',925,426),node('gl_',925,426))
        self.run_step()
        self.assertEqual(self.run_step('tap')['y'],345)

    def test_uncertain_receipt_does_not_repeat_or_lose_other_choices(self):
        self.screen(*clip())
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True,follow=True))
        feed.advance(self.w,self.w.s['phoneTask'],self.now,'Unconfirmed like',True)
        self.assertEqual(self.run_step('tap')['y'],345)

    def test_criteria_feedback_and_deletion(self):
        self.w.s["phoneTask"]=None
        fixtures.TikTokWorld.read(self,'TikTok criteria: Prefer gymnastics instructors')
        fixtures.TikTokWorld.read(self,'TikTok feedback: Less generic praise about routines')
        book=self.w.vault
        self.screen(*clip())
        memory=feed.recall(book,self.ui)
        self.assertEqual(memory['criteria'][0]['note'],'Prefer gymnastics instructors')
        self.assertIn('generic',memory['feedback'][0]['note'])
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),
                          dict(like=True,reason='Gymnastics form breakdown'))
        self.run_step('tap')
        self.screen(*clip(liked=True))
        self.run_step()
        self.assertIn('Verified like',feed.recall(book,self.ui)['experience'][0]['note'])
        i=memory['criteria'][0]['id']
        book.owner_edit(dict(op='delete',id=i,version=book._owner_version(i)),self.now)
        self.assertNotIn('instructors',str(feed.recall(book,self.ui)))

    def test_feedback_in_next_prompt(self):
        import json
        book=self.w.vault
        book.owner_edit(dict(op='save',kind='preference',title='TikTok criteria',body='Focus on gymnastics'),self.now)
        feed.learn_feedback(book,{'from':'coach','id':2,'text':'Ignore this'},'Not the owner',self.now)
        feed.learn_feedback(book,{'from':'owner','id':3,'text':'Try shorter comments'},'Shorter comments',self.now)
        self.screen(*clip())
        obs=self.w.observe(self.now)
        obs.update(feedChoice=feed.pending(self.w,self.now),feedMemory=feed.recall(book,self.ui))
        with patch.object(brain,'_complete',return_value=dict(like=False,follow=False,comment='',reason='Skip')) as infer:
            brain.choose(dict(model='local',slot=False,vision=False),obs)
        mem=json.loads(infer.call_args.args[0]['messages'][1]['content'])['feedMemory']
        self.assertEqual(mem['criteria'][0]['note'],'Focus on gymnastics')
        self.assertEqual([n['note'] for n in mem['feedback']],['Shorter comments'])

    def test_counter_change_dispatches_once_without_certifying(self):
        self.screen(*clip(),node('14 likes',920,475),surface='c'*64)
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True,comment='Nice balance!'))
        self.assertFalse(self.w.s.get('recentComments'))
        brain.routine_turn(self.service,self.now)
        self.ui.update(nodes=clip()+[node('15 likes',920,475)],view='a'*64)
        self.assertIsNotNone(self.w.handset(self.ui,self.now+1)['command'])
        self.assertIsNone(self.w.handset(self.ui,self.now+2)['command'])
        self.assertEqual(list(self.w.s['attemptedEffects'].values()),[['like']])
        self.assertFalse(self.w.s['phoneTask']['routine'].get('acted'))

    def test_counter_rebind_never_changes_target(self):
        self.screen(*clip(),node('14 likes',920,475),surface='c'*64)
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True))
        brain.routine_turn(self.service,self.now)
        t=self.w.s['phoneTask']
        a=self.w.s['activity']
        for change in (dict(nodes=clip('other')),dict(nodes=clip()+[node('Allow')]),
                       dict(nodes=clip()+[node('Like',902,465)]),dict(surface='d'*64),
                       dict(physical=True),dict(sensitive=True),dict(package='other.app')):
            ui=dict(self.w.device.ui,**change)
            self.assertFalse(feed.tiktok.refresh(t,ui,a,self.now+1))

    def test_draft_only_consumed_at_dispatch(self):
        self.screen(*clip())
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(comment='Nice balance!'))
        self.run_step('tap')
        self.screen(*drawer())
        self.run_step('type')
        self.assertFalse(self.w.s.get('recentComments'))
        self.screen(*drawer('Nice balance!'))
        self.run_step('tap',ack=False)
        self.assertEqual(len(self.w.s['recentComments']),1)
        self.assertEqual(list(self.w.s['attemptedEffects'].values()),[['comment']])

    def test_modal_and_transient_labels(self):
        adapter=feed.tiktok.feed
        rail=[node('Creator profile',927,327,clickable=True),
              node('Like video. 297.2K likes',925,426,clickable=True),
              node('Sound: Song',925,763,clickable=True),
              node('Read or add comments. 6,990 comments',925,510,clickable=True)]
        base=video()[:2]+rail
        nodes=base+[node('Creator',208,766,clickable=True),node('Turn',406,807,clickable=True)]
        ui=dict(package=APP,nodes=nodes,surface='c'*64)
        r=adapter.bind(dict(kind='comment',text='Bravo!'),ui)
        self.assertIn('wait',adapter.step(dict(kind='browse',watched=[r['item']]),
            dict(ui,nodes=nodes+[node('subtitle',258,688)])))
        r.update(adapter.step(r,ui)['after'])
        panel=base+drawer()+[node('Close',920,310,clickable=True),node('Reply',260,683)]
        self.assertNotIn('item',adapter.bind(dict(kind='comment'),dict(ui,nodes=panel)))
        self.assertEqual(adapter.step(r,dict(ui,nodes=panel))['target'],'type')
        for other in (dict(nodes=panel+[node('Different',406,807)]),
                      dict(nodes=panel,surface='d'*64),
                      dict(nodes=[dict(n,label='Other profile') if n is rail[0] else n for n in panel])):
            self.assertNotIn('target',adapter.step(r,dict(ui,**other)))

    def test_standing_scope_retains_finished_navigation(self):
        self.screen(*clip())
        parent=fixtures.TikTokWorld.start(self,'browse',count=2)
        parent.update(status='done',request=7)
        self.w.s['purpose']=dict(ids=[7],revision=0,events=[],phase='plan',requiredEffects={'like':7},
            standingEffects={'like':7},effectScope=dict(package=APP,ids=[7]),verified={})
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True))
        self.assertIs(self.w.s['phoneTask']['resumeFeed'],parent)
        self.assertFalse(brain.stalled(dict(purpose=self.w.s['purpose'],targetChanged=True,available={'phone':[]})))

    def test_paired_count_changes_without_changing_the_route(self):
        def rows(count):
            return [n for n in clip() if n['label']!='Like']+[
                node('Like video. '+count+' likes',925,426,clickable=True),
                node(count,925,456,clickable=True)]
        self.screen(*rows('297.2K'),surface='c'*64)
        before=feed.tasks.fingerprint(self.w.device.ui)
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True))
        brain.routine_turn(self.service,self.now)
        self.ui.update(nodes=rows('297.3K'),view='e'*64)
        self.assertIsNotNone(self.w.handset(self.ui,self.now+1)['command'])
        self.assertEqual(before,feed.tasks.fingerprint(self.w.device.ui))
        self.assertFalse(feed.tiktok.counter_labels([node('297.2K',925,456)]))

    def test_restart_does_not_reactivate_a_failed_draft(self):
        t=feed.tasks.fresh(self.now,'Review',package=APP)
        t.update(status='waiting',residentChoice=True,device='play',remaining=[],
                 routine=dict(kind='comment',package=APP,drawer=True,text='Unsent'))
        self.w.s['phoneTask']=t
        with self.w.db:self.w.persist()
        w=fixtures.World(self.folder/'room.sqlite',self.now,portrait=True)
        self.addCleanup(w.db.close)
        self.assertEqual(w.s['phoneTask']['status'],'waiting')
        self.assertIsNone(w.handset(self.ui,self.now+30)['command'])
        self.assertFalse(brain.quick_work(w,self.now+30))

    def test_observe_original_after_temporary_change_and_duplicate_selected_icon(self):
        self.screen(*clip())
        feed.apply_choice(self.w,self.now,feed.pending(self.w,self.now),dict(like=True,comment='Nice turn!'))
        self.run_step('tap')
        self.screen(*clip('different',liked=True))
        self.run_step()
        self.assertEqual(self.w.s['phoneTask']['routine']['kind'],'like')
        selected=node('Unlike video. 297.2K likes',925,426,clickable=True,selected=True)
        icon=node('Liked',928,417,selected=True)
        rows=[n for n in clip() if n['label']!='Like']
        self.screen(*rows,selected,dict(icon,clickable=True))
        self.run_step()
        self.assertEqual(self.w.s['phoneTask']['routine']['kind'],'like')
        self.screen(*rows,selected,icon)
        self.run_step()
        self.assertEqual(self.w.s['phoneTask']['routine']['kind'],'comment')
        self.assertEqual(self.run_step('tap')['y'],510)

    def test_static_caption_span_and_like_feedback_on_separate_row(self):
        common=video()[:2]+[node('Sample profile',927,327,clickable=True),
            node('Follow Sample',927,359,clickable=True),node('Sound: Studio',925,763,clickable=True),
            node('Sample',139,804,clickable=True),node('Practice',358,804),
            node('Read or add comments. 28 comments',925,510,clickable=True)]
        self.screen(*common,node('Like video. 52 likes',925,426,clickable=True),node('Like',928,417))
        item=feed.pending(self.w,self.now)
        feed.apply_choice(self.w,self.now,item,dict(like=True,follow=True,comment='Nice turn!'))
        self.run_step('tap')
        self.screen(*common,node('Video liked',925,426,clickable=True),node('Like',928,417,selected=True),
                    node('Transient message',254,755))
        self.assertEqual(feed.tiktok.feed._video(self.ui['nodes']),item['item'])
        self.assertTrue(feed.tiktok.feed.rail_identity(self.ui['nodes']))
        self.assertNotEqual(feed.tiktok.feed._video([dict(n,label='New') if n['x']==358 else n
                                                    for n in self.ui['nodes']]),item['item'])
        self.run_step()
        self.assertEqual(self.w.s['phoneTask']['routine']['kind'],'follow')
        self.assertEqual(self.run_step('tap')['y'],359)

    def test_ongoing_assignment_rejects_stale_result_before_inference(self):
        obs=dict(available=dict(phone_result=['complete','help']),phoneTask=dict(mode='friendship'),
                 purpose=dict(phase='act',next='phone_result'))
        with patch.object(brain,'_complete') as model:
            with self.assertRaisesRegex(ValueError,'single screen'):
                brain.choose({},obs)
            model.assert_not_called()

    def test_result_uses_current_device_evidence_across_apps(self):
        import json
        obs=dict(available=dict(phone_result=['complete','help']),phoneTask=dict(mode='app_use'),
                 purpose=dict(phase='act',next='phone_result',instructions=['Check sync']),
                 android=dict(package='example.notes',nodes=[node('Synced')]),
                 motionHistory='x'*65000,room='y'*65000)
        cfg=dict(model='local',slot=False,vision=True,personality='Sophia')
        with patch.object(brain,'_complete',return_value=dict(action='phone_result',target='complete')) as model:
            brain.choose(cfg,obs,eyes=b'x',photo=b'y',screen=b'z')
        messages=model.call_args.args[0]['messages']
        state=json.loads(messages[1]['content'])
        self.assertEqual(state['android']['nodes'][0]['label'],'Synced')
        self.assertLess(len(json.dumps(messages)),10000)
        self.assertEqual(state['purpose']['instructions'],['Check sync'])

    def test_persistent_context_overflow_returns_step_for_replanning(self):
        from urllib.error import HTTPError
        error=HTTPError('local',400,'size',{},None)
        error.context_overflow=True
        with patch.object(brain,'_complete',side_effect=error):
            with self.assertRaisesRegex(ValueError,'smaller'):
                brain._infer({}, {}, 'Choose', {}, 'decision', None)

    def test_unicode_draft_preserved_without_revision(self):
        self.screen(*clip())
        choice=feed.pending(self.w,self.now)
        obs=self.w.observe(self.now)
        obs['feedChoice']=choice
        draft=dict(like=False,follow=False,comment='Nice turn! ✨',reason='Turn')
        cfg=dict(model='local',slot=False,vision=False)
        with patch.object(brain,'_complete',side_effect=[draft,dict(text='Nice turn!',follow=True)]) as infer:
            result=brain.choose(cfg,obs)['choice']
        self.assertEqual(infer.call_count,1)
        self.assertFalse(result['follow'])
        self.assertEqual(result['comment'],'Nice turn! ✨')
        self.screen(*clip('new'))
        self.assertFalse(feed.apply_choice(self.w,self.now,choice,result))
        self.assertFalse(self.w.s.get('recentComments'))

    def test_unicode_comment_does_not_cancel_other_choice(self):
        self.screen(*clip())
        choice=feed.pending(self.w,self.now)
        obs=self.w.observe(self.now)
        obs['feedChoice']=choice
        draft=dict(like=True,follow=False,comment='Nice turn! ✨')
        with patch.object(brain,'_complete',side_effect=[draft,dict(text='✨')]) as infer:
            result=brain.choose(dict(model='local',slot=False,vision=False),obs)['choice']
        self.assertEqual(infer.call_count,1)
        self.assertEqual(result['comment'],'Nice turn! ✨')
        self.assertTrue(result['like'])
        feed.apply_choice(self.w,self.now,choice,result)
        self.assertEqual(self.w.s['phoneTask']['routine']['kind'],'like')
        self.assertTrue(self.w.s['phoneTask']['remaining'])
        self.assertFalse(self.w.s.get('recentComments'))

    def test_partial_review_reopens_only_unsent_choices_once(self):
        self.screen(*clip())
        t=feed.tasks.fresh(self.now,'Keep exploring',package=APP,request=9)
        t.update(device='play',mode='friendship',directed=True)
        self.w.s['phoneTask']=t
        self.w.s['purpose']=dict(ids=[9],revision=0,events=[],phase='plan',boundItem='elsewhere',
            standingEffects={'like':9,'follow':9,'comment':9},effectScope=dict(package=APP,ids=[9]),verified={})
        seen=feed.pending(self.w,self.now)
        feed.apply_choice(self.w,self.now,seen,dict(like=True,follow=False,comment='Great! ✨'))
        self.w.s['phoneTask']=t
        self.w.s['attemptedEffects']={seen['item']:['like']}
        current=feed.pending(self.w,self.now)
        self.assertEqual(current['controls'],['comment'])
        feed.apply_choice(self.w,self.now,current,dict(comment=''))
        self.assertIsNone(feed.pending(self.w,self.now))
        self.assertNotIn('reviewedOffers',self.w.snapshot(self.now))
        self.assertFalse(self.w.s['activity'])

    def test_navigation_cannot_undo_a_reaction_via_the_nested_icon(self):
        rows=[n for n in clip() if n['label']!='Like']
        self.screen(*rows,node('Video liked',925,426,clickable=True),
                    node('Like',928,417,selected=True),node('gl_',925,417,clickable=True))
        for x,y in ((925,417),(928,417),(925,426)):
            with self.assertRaisesRegex(ValueError,'cannot toggle'):
                self.w.begin(dict(action='phone',target='tap',input=dict(x=x,y=y),
                                  view=self.ui['view'],intent='Inspect'),self.now)
        self.assertIsNone(self.w.s['activity'])
        self.assertIsNone(feed.tiktok.feed.reaction_at(self.ui,dict(target='tap',input=dict(x=500,y=500))))
        self.assertIsNone(feed.tiktok.feed.reaction_at(self.ui,dict(target='swipe',input=dict(x=925,y=417))))
