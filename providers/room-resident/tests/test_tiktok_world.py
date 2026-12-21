"""Exercise the Room inbox, real BPMN turns, Android receipt and new observation separately."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import brain
import phone_control
from biome_cycle import Cycle
from world import World


APP='com.zhiliaoapp.musically'
FILE='d'*32+'.jpg'


def node(label,x=500,y=500,**flags):
    return dict(label=label,x=x,y=y,**flags)


def video(name='blue',liked=False):
    return [node('Home',100,930),node('For You',510,93,selected=True),node('@'+name,200,740),
            node('Like',910,400,selected=liked),node('Post',750,905)]


def editor(value=''):
    return [node('Describe your post...' if not value else value,240,250,editable=True,focused=True,textUnits=len(value)),
            node('Drafts',240,920),node('Post',750,920)]


class TikTokWorld(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)
        self.now=10
        self.w=World(self.folder/'room.sqlite',0,portrait=True)
        self.addCleanup(self.w.db.close)
        self.w.s['phoneHeld']=True
        self.service=SimpleNamespace(world=self.w,cycle=Mock(),epoch=0,brain={})
        self.screen(*video())

    def screen(self,*nodes,package=APP,**overrides):
        self.now+=2
        self.ui=dict(dict(view=format(self.now,'064x'),device='play',apps=[APP,phone_control.ROOM],
                     package=package,internet=True,nodes=list(nodes),canCompose=True),**overrides)
        self.assertIsNone(self.w.handset(self.ui,self.now)['command'])

    def start(self,kind,**options):
        self.w.phone_goal(dict(action='tiktok',view=self.ui['view'],routine=dict(kind=kind,**options)),self.now)
        return self.w.s['phoneTask']

    def run_step(self,target=None,ack=True):
        with patch.object(brain,'_complete',side_effect=AssertionError('Unexpected model call')):
            brain.routine_turn(self.service,self.now)
        a=self.w.s['activity']
        if not target:
            self.assertIsNone(a)
            return
        self.assertEqual(a['target'],target)
        self.now+=1
        cmd=self.w.handset(self.ui,self.now)['command']
        self.assertIsNotNone(cmd)
        self.assertIsNone(self.w.handset(self.ui,self.now)['command'])
        if ack:self.w.ack(dict(id=cmd['id'],ok=True),self.now)
        return cmd['input']

    def capture(self,uid=FILE[:-4],status='ready',created=1):
        self.w.db.execute("INSERT INTO photos VALUES(?,?,?)",(uid,b'photo','renderer'))
        self.w.db.execute("INSERT INTO renders(id,created,recipe,status,phone) VALUES(?,?,?,?,?)",
                          (uid,created,json.dumps(dict(kind='photo',lens='front')),status,int(status=='ready')))

    def read(self,msg):
        self.w.inbox(msg,'message-'+str(self.now),self.now)
        uid=self.w.begin(dict(action='read'),self.now)
        self.now+=3
        self.w.phone(self.now)
        self.w.ack(dict(id=uid,ok=True),self.now)
        return self.w.s['phoneTask']

    def test_real_cycle_two_distinct_videos_and_cancel(self):
        self.service.cycle=Cycle(self.folder)
        t=self.start('browse',count=2)
        self.run_step('swipe')
        self.screen(*video())
        self.now+=2
        self.run_step()
        self.assertEqual(t['status'],'active')
        self.screen(*video('green'))
        self.run_step()
        self.assertEqual(t['status'],'done')
        self.assertTrue(self.service.cycle.ready(self.w))
        self.assertNotIn('@green',json.dumps(t))
        t=self.start('browse')
        brain.routine_turn(self.service,self.now)
        self.w.phone_goal(dict(id=t['id'],action='cancel'),self.now)
        self.assertEqual(t['status'],'cancelled')
        self.assertIsNone(self.w.handset(self.ui,self.now+1)['command'])

    def test_current_like_is_bound_before_read_and_cannot_be_redirected(self):
        self.w.inbox('Like this TikTok','owner-test',self.now)
        self.screen(package=phone_control.ROOM)
        uid=self.w.begin(dict(action='read'),self.now)
        self.now+=3
        self.w.phone(self.now)
        self.w.ack(dict(id=uid,ok=True),self.now)
        self.run_step('open')
        self.screen(*video('another'))
        self.run_step()
        self.assertEqual(self.w.s['phoneTask']['status'],'blocked')

    def test_scope_and_no_blind_repeat(self):
        t=self.start('like')
        self.assertRaises(ValueError,self.w.begin,dict(action='phone',target='tap',view=self.ui['view'],
                          input=dict(x=750,y=905)),self.now)
        self.assertEqual(self.run_step('tap'),dict(x=910,y=400))
        self.assertEqual(t['status'],'active')
        self.run_step()
        self.screen(*video())
        self.run_step()
        self.assertRaises(ValueError,self.w.begin,dict(action='phone_result',target='complete',
                          task={'evidence':'Home'}),self.now)
        self.screen(*video(liked=True))
        self.run_step()
        self.assertEqual(t['status'],'done')
        self.assertEqual(t['attempts'],1)

    def test_new_messages_stop_a_pending_viewer_touch_even_before_first_text(self):
        t=self.start('like')
        brain.routine_turn(self.service,self.now)
        self.w.inbox('Stop now','owner-stop',self.now)
        self.assertIsNone(self.w.handset(self.ui,self.now+1)['command'])
        self.assertEqual(t['status'],'blocked')

    def test_draft_not_post_and_exact_caption(self):
        self.capture()
        t=self.start('draft',media=FILE,caption='First!')
        self.assertEqual(self.start('draft',media=FILE,caption='First!')['id'],t['id'])
        self.assertEqual(self.run_step('compose'),dict(package=APP,media=FILE))
        self.screen(*editor())
        self.assertEqual(self.run_step('type'),dict(text='First!'))
        self.screen(*editor('First!'))
        self.assertEqual(self.run_step('tap'),dict(x=240,y=920))
        self.screen(node('Saved to drafts'))
        self.run_step()
        self.assertEqual(t['status'],'done')
        self.assertNotIn('First!',json.dumps(self.w.snapshot(self.now)['phoneTask']))

    def test_latest_waits_for_exact_sync_and_uncertain_submit_cannot_replay(self):
        self.capture('f'*32)
        self.capture(status='queued',created=2)
        t=self.read('Post your latest selfie to TikTok')
        self.assertEqual(t['status'],'blocked')
        self.assertEqual(t['routine']['media'],FILE)
        self.w.db.execute("UPDATE renders SET status='ready',phone=1")
        self.capture('b'*32,created=3)
        self.now+=5
        self.screen(*video())
        self.assertEqual(self.run_step('compose')['media'],FILE)
        self.screen(*editor())
        self.assertEqual(self.run_step('tap',ack=False),dict(x=750,y=920))
        self.w.tick(self.now+50)
        self.assertEqual(t['status'],'blocked')
        self.now+=56
        self.screen(*editor())
        self.run_step()
        self.assertTrue(t['verifyOnly'])
        self.screen(node('Posted successfully'))
        self.run_step()
        self.assertEqual(t['status'],'done')

    def test_viewer_search(self):
        self.screen(node('Search',900,70))
        t=self.start('search',query='new songs')
        self.run_step('tap')
        self.screen(node('Search',350,75,editable=True,focused=True))
        self.run_step('type')
        self.screen(node('new songs',350,75,editable=True,focused=True))
        self.run_step('enter')
        self.screen(node('Top'),node('Users'),node('Videos'),node('new songs',350,75))
        self.run_step()
        self.assertEqual(t['status'],'done')

    def test_slow_launch_recovers_only_from_the_real_foreground(self):
        self.screen(package=phone_control.ROOM)
        t=self.start('browse',count=1)
        self.run_step('open',ack=False)
        self.w.ack(dict(id=self.w.s['activity']['id'],ok=False,error='Android input failed'),self.now)
        self.assertEqual(t['status'],'active')
        self.screen(package=phone_control.ROOM)
        self.run_step()
        self.assertEqual(t['attempts'],1)
        self.screen(*video())
        self.run_step()
        self.assertEqual(t['status'],'done')

    def test_only_the_expected_optional_prompt_can_be_declined(self):
        permission='com.google.android.permissioncontroller'
        options=[node('Allow',500,555),node('Don’t allow',500,648)]
        self.screen(node('Allow TikTok to access your contacts?',500,431),*options,package=permission)
        t=self.start('browse',count=1)
        self.assertEqual(self.run_step('tap'),dict(x=500,y=648))
        self.screen(node('Allow TikTok to access your contacts?',500,431),*options,package=permission)
        self.run_step()
        self.screen(node('Allow another app to access your contacts?',500,431),*options,package=permission)
        self.run_step()
        self.assertEqual(t['status'],'blocked')

    def test_resident_can_choose_a_feed_but_cannot_authorize_effects(self):
        self.screen(package=phone_control.ROOM)
        uid=self.w.begin(dict(action='phone',target='open',view=self.ui['view'],input=dict(package=APP),
                              task=dict(feed='For You',videos=2,directed=True,kind='post')),self.now)
        self.now+=3
        self.assertEqual(self.w.handset(self.ui,self.now)['command']['id'],uid)
        self.w.ack(dict(id=uid,ok=True),self.now)
        self.screen(*video())
        t=self.w.s['phoneTask']
        self.assertFalse(t['directed'])
        self.assertEqual(t['routine']['kind'],'browse')
        self.assertRaises(ValueError,self.w.begin,dict(action='phone',target='tap',view=self.ui['view'],
                          input=dict(x=910,y=400)),self.now)
        self.run_step('swipe')
        self.now+=3
        self.screen(*video('green'))
        self.run_step()
        self.assertEqual(t['status'],'done')

    def test_restart_of_old_directive_skips_contacts_without_owner_or_model(self):
        self.read('Use TikTok on your phone')
        t=self.w.s['phoneTask']
        self.assertTrue(t['directed'])
        t.update(status='blocked',updated=1,reason='No fresh screen after input.')
        self.screen(node('Allow TikTok to access your contacts?',500,431),
                    node('Allow',500,555),node('Don’t allow',500,648),
                    package='com.google.android.permissioncontroller')
        self.assertEqual(t['status'],'active')
        self.assertEqual(self.run_step('tap'),dict(x=500,y=648))
        self.assertNotIn('phoneApproval',self.w.snapshot(self.now))

    def test_recovery_is_persistent_capped_and_switches_routes(self):
        t=self.start('browse',count=2)
        self.run_step('swipe')
        self.screen(*video()[:-1])
        self.now+=2
        self.run_step()
        self.now+=7
        self.run_step('swipe')
        self.screen(*video('green'))
        self.now+=3
        self.run_step()
        self.assertEqual(t['status'],'done')
        t=self.start('browse',count=1)
        for i in range(12):
            self.screen(node('Agree'),node('Confirm'))
            self.run_step()
            self.assertLessEqual(t['retryAt']-self.now,240)
            self.now=int(t['retryAt'])
        self.screen(*video('last'))
        self.run_step()
        self.assertEqual(t['status'],'done')

    def test_newer_shortcut_replaces_queued_gesture(self):
        old=self.start('like')
        brain.routine_turn(self.service,self.now)
        self.assertEqual(self.w.s['activity']['target'],'tap')
        new=self.start('browse',count=1)
        self.assertNotEqual(old['id'],new['id'])
        self.now+=1
        self.assertIsNone(self.w.handset(self.ui,self.now)['command'])
        self.run_step()
        self.assertEqual(new['status'],'done')

    def test_shortcut_inputs_are_not_runtime_state(self):
        self.assertRaises(ValueError,self.start,'like',acted=True)
        self.assertRaises(ValueError,self.start,'post',media=FILE,composed=True)
        self.assertRaises(ValueError,self.start,'post',media=FILE)
        self.assertRaises(ValueError,self.start,'browse',count=True)
        self.assertRaises(ValueError,self.w.phone_goal,dict(action='tiktok',routine={'kind':'like'},view='x'),self.now)
        self.assertRaises(ValueError,self.w.begin,dict(action='phone',target='compose',view=self.ui['view'],
                          input=dict(package=APP,media=FILE)),self.now)
        self.screen(*video(),physical=True)
        self.assertRaises(ValueError,self.start,'like')

    def test_unknown_tab_selection_and_repeated_post_do_not_loop(self):
        tabs=[node('Home, button',80,930),node('For You Page, tab',515,100),node('Following',225,100)]
        self.screen(*tabs,node('@first',250,743),node('Post',520,930))
        t=self.read('Browse the FYP for 2 videos about pottery')
        self.assertEqual(self.run_step('tap'),dict(x=515,y=100))
        self.screen(*tabs,node('@first',250,743),node('Post',520,930))
        self.run_step('swipe')
        self.now+=2
        self.screen(*tabs,node('@first',250,743),node('Post',520,930))
        self.run_step()
        self.now+=7
        self.run_step('swipe')
        self.assertEqual(t['routine']['seen'],1)
        self.now+=2
        self.screen(*tabs,node('@second',250,743),node('Post',520,930))
        self.run_step()
        self.assertEqual(t['status'],'done')
        self.assertIn('0 topic matches',t['step'])

    def test_friendship_and_no_sync(self):
        import phone_tasks
        msg=('Make new friends on tiktok. Do not sync contacts to find friends. '
             'That is not the task. Your task is to browse new `for you page` content '
             'and find new girl friends who post videos about dance, gymnastics, beauty, and fashion.')
        t=self.read(msg)
        self.assertEqual(t['status'],'active')
        self.assertTrue(t['directed'])
        self.assertEqual(self.w.phone_instruction(t),msg)
        self.assertFalse(self.w.vault.search('TikTok'))
        phone_tasks.block(t,self.now,'Retry later')
        phone_tasks.learn(t,self.w.vault,self.now)
        self.assertFalse(self.w.vault.search('retry'))
        self.assertFalse(phone_tasks.request({'readThrough':1},'Do not make friends on TikTok',1))

    def test_owner_pair_is_bound_and_verified(self):
        def clip(liked=False,followed=False):
            self.screen(*video()[:3],node('Example profile',927,327),
                        node('Following Example' if followed else 'Follow Example',927,359),
                        node('Like video. 4,057 likes',925,426,selected=liked))
        clip()
        msg='That girl is cute. Follow her and like her video'
        t=self.read(msg)
        self.assertEqual(self.w.phone_instruction(t),msg)
        self.assertEqual(t['status'],'active')
        self.assertEqual(self.run_step('tap'),dict(x=925,y=426))
        clip(True)
        self.run_step()
        self.assertEqual(self.run_step('tap'),dict(x=927,y=359))
        clip(True,True)
        self.run_step()
        self.assertEqual(t['status'],'done')
        self.assertIn('Video liked',t['step'])

    def test_pair_never_transfers_to_next_video(self):
        t=self.read('Follow her and like her video')
        self.screen(*video(liked=True))
        self.run_step()
        self.screen(*video('different'),node('Follow',910,330))
        self.run_step()
        self.assertEqual(t['status'],'blocked')

    def test_topic_and_caption_have_no_age_word_veto(self):
        import tiktok_feed
        self.assertTrue(tiktok_feed.valid_topic('minor chords'))
        self.assertTrue(tiktok_feed.topic_matches([node('Learn minor chords on guitar',340,760)],'guitar'))

    def test_read_only_fyp(self):
        self.screen(*video('one'))
        fresh=self.read('Browse 12 cooking videos on the FYP')
        self.assertEqual(fresh['status'],'active')
        self.assertEqual(fresh['routine']['count'],12)
        self.run_step('swipe')

    def test_restart_does_not_reclassify_owner_words(self):
        import phone_tasks
        self.read('Find that girl on TikTok')
        old=phone_tasks.fresh(self.now,'Use TikTok',package=APP,request=self.w.s['readThrough'])
        old.update(directed=True,status='blocked',retryCount=15,retryAt=1)
        with self.w.db:
            self.w.s['phoneTask']=old
            self.w.persist()
        other=World(self.folder/'room.sqlite',self.now+10,portrait=True)
        self.addCleanup(other.db.close)
        t=other.s['phoneTask']
        self.assertEqual(t['id'],old['id'])
        self.assertEqual(t['status'],'blocked')
        self.assertEqual(t['retryAt'],1)

    def test_final_clip_is_included_in_read_only_summary(self):
        self.service.cycle=Cycle(self.folder)
        self.screen(*video('warmup'),node('Morning coffee',330,788))
        t=self.read('Browse the FYP for 3 videos about pottery')
        self.run_step('swipe')
        self.now+=2
        self.screen(*video('clay'),node('Kiln firing #pottery',330,798))
        self.run_step('swipe')
        self.now+=2
        self.screen(*video('wheel'),node('Pottery wheel tips',330,800))
        self.run_step()
        self.assertTrue(self.service.cycle.ready(self.w))
        self.assertEqual(t['status'],'done')
        self.assertIn('2 topic matches',self.w.observe(self.now)['phoneTask']['step'])
        self.assertNotIn('@clay',json.dumps(t))
        self.assertNotIn('Kiln firing',json.dumps(t))
