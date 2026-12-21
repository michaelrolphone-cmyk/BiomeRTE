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

    def assign(self):
        self.screen(*clip())
        for msg in THREAD:
            self.read(msg)
            self.screen(*clip())
        return self.w.s['phoneTask']

    def test_overnight(self):
        task=self.assign()
        self.assertEqual(task['mode'],'friendship')
        self.assertEqual(self.w.observe(self.now)['purpose']['instructions'],THREAD)
        self.assertNotIn('purpose',self.w.snapshot(self.now))
        self.w.s['intent']='Position cursor'
        self.w.s.pop('purpose')
        task.update(status='blocked',mode='',goal='type a comment',retryCount=45,directed=False)
        self.w.persist()
        self.w.db.commit()
        purpose.restore(self.w)
        self.screen(*drawer('Garbled fragments'))
        obs=self.w.observe(self.now)
        self.assertEqual(obs['purpose']['instructions'],THREAD)
        self.assertEqual(obs['phoneTask']['mode'],'friendship')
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
        self.assertIsNone(purpose.context(self.w))
        self.assertIsNone(resident_feed.pending(self.w,self.now))

    def test_unrelated(self):
        self.assign()
        self.read('Open the clock')
        self.assertNotIn('dance',str(purpose.context(self.w)))
        self.assertNotEqual(self.w.s['phoneTask'].get('mode'),'friendship')

    def test_generic(self):
        s={}
        purpose.read(s,1,'Practice a routine and make a video')
        purpose.record(s,'Practice complete',True)
        purpose.reflect(s,dict(remainingGoal='Make a video'))
        purpose.read(s,2,'You decide')
        self.assertEqual(s['purpose']['next'],'Make a video')
        purpose.reflect(s,dict(remainingGoal=''))
        self.assertIsNone(s['purpose'])

    def test_mirror_and_wrong_draft(self):
        r=dict(kind='comment',text='Nice spin!',typed=True,drawer=True)
        def step(body):
            fields=[node('\u200e1,163 comments'),node(body,522,332,editable=True,focused=True,clickable=True),
                    node(body,498,905,editable=True),node('Send',901,341)]
            return tiktok_feed.step(r,dict(package=APP,nodes=fields))
        self.assertEqual(step('Nice spin!')['target'],'tap')
        self.assertNotIn('target',step('Someone else'))

    def test_new_room_request_breaks_editor_focus_even_after_restart(self):
        self.assign()
        self.read('Take a selfie with the ring light')
        self.assertEqual(self.w.s['phoneTask']['status'],'cancelled')
        self.w.s['phoneTask'].update(status='active',directed=False,mode='',request=1)
        self.w.s['purpose']=None
        purpose.restore(self.w)
        self.assertEqual(self.w.s['phoneTask']['status'],'cancelled')
        self.assertTrue(self.w.s['purpose']['lit'])
        obs=self.w.observe(self.now)
        obs['available'].pop('text',None)
        with patch.object(brain,'_complete',return_value=dict(action='wait',target='',intent='',text='')) as call:
            brain.choose(dict(model='local',slot=False,vision=False,personality=''),obs)
        ctx=json.loads(call.call_args.args[0]['messages'][1]['content'])
        self.assertNotIn('android',ctx)
        self.assertNotIn('phone',ctx['available'])
        self.assertEqual(ctx['purpose']['instructions'],['Take a selfie with the ring light'])
        purpose.reflect(self.w.s,dict(remainingGoal=''))
        self.assertTrue(self.w.s['purpose']['lit'])

    def test_feedback_cannot_reactivate_cancelled_work(self):
        self.assign()
        self.read('Stop now')
        self.screen(*clip())
        self.read('You decide.')
        self.assertIsNone(purpose.context(self.w))
        self.assertNotEqual(self.w.s['phoneTask']['status'],'active')

    def test_rejection_goes_back_to_goal(self):
        self.assign()
        self.read('Take a selfie with the ring light')
        self.w.s['last']='Android tap'
        for _ in range(2):purpose.rejected(self.w.s,dict(action='style_room'))
        obs=self.w.observe(self.now)
        obs['available'].pop('text',None)
        obs['available'].update(ring_light=['set','mount'],photo=['front','rear'])
        with patch.object(brain,'_complete',return_value=dict(action='ring_light',target='set',on=True)) as call:
            brain.choose(dict(model='local',slot=False,vision=False,personality=''),obs)
        ctx=json.loads(call.call_args.args[0]['messages'][1]['content'])
        self.assertEqual(ctx['purpose']['avoid'],'style_room')
        self.assertIn('ring_light',ctx['purpose']['tools'])
        self.assertNotIn('style_room',ctx['available'])
        self.assertEqual(ctx['available']['photo'],['front'])
        self.assertNotIn('make friends',str(ctx['conversation']))

    def test_question_preserves_outstanding_goal(self):
        self.assign()
        self.read('Take a selfie with the ring light')
        self.screen(*clip())
        self.read('Why did you move your mirror?')
        self.assertTrue(self.w.s['purpose']['lit'])
        self.assertEqual(purpose.context(self.w)['instructions'],['Take a selfie with the ring light'])
        self.screen(*clip())
        self.read('Cancel that')
        self.assertIsNone(self.w.s['purpose'])

    def test_photo_evidence(self):
        row=(1,'Take a selfie with the ring light',10)
        for i,(lens,on) in enumerate([('rear',True),('front',False),('front',True)]):
            recipe=dict(kind='photo',lens=lens,state=dict(ringLight=dict(on=on,brightness=65)))
            self.w.db.execute("INSERT INTO renders(id,created,recipe,status) VALUES(?,?,?,?)",
                              (str(i),11+i,json.dumps(recipe),'queued'))
            self.assertEqual(purpose.captured(self.w,row),i==2)

    def test_no_empty_light_action(self):
        state=dict(ringLight=dict(on=False,brightness=65))
        action=dict(action='ring_light',target='set')
        self.assertIs(purpose.resolve_settings(state,action),action)
        purpose.read(state,1,'Take a selfie with the ring light')
        self.assertTrue(purpose.resolve_settings(state,action)['on'])
        state['ringLight']['on']=True
        with self.assertRaises(ValueError):purpose.resolve_settings(state,action)
        self.assertEqual(purpose.resolve_settings(state,dict(action,brightness=50))['brightness'],50)

    def test_correction_does_not_replace_the_requested_outcome(self):
        self.assign()
        self.read('Take a selfie with the ring light')
        self.screen(*clip())
        self.read('Why did you move the mirror?')
        self.screen(*clip())
        self.read('That was a photo of a wall. You were supposed to use the ring light.')
        self.assertTrue(self.w.s['purpose']['lit'])
        self.assertEqual(len(purpose.context(self.w)['instructions']),2)
        self.w.s.pop('reviewedCorrections',None)
        self.w.s['purpose']=None
        purpose.restore(self.w)
        self.assertTrue(self.w.s['purpose']['lit'])

    def test_decoder_emits_move_fields_on_set(self):
        state=dict(ringLight=dict(on=False,brightness=65))
        purpose.read(state,1,'Take a selfie with the ring light')
        action=dict(action='ring_light',target='set',on=True,brightness=65,support='floor',x=1,z=1)
        self.assertEqual(purpose.resolve_settings(state,action),dict(action='ring_light',target='set',on=True,brightness=65))
