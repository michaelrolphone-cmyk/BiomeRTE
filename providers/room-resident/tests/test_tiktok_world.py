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
        self.assertRaises(ValueError,self.start,'post',media=FILE)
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
        self.w.phone_goal(dict(action='resume',id=t['id']),self.now)
        self.assertEqual(self.run_step('compose')['media'],FILE)
        self.screen(*editor())
        self.assertEqual(self.run_step('tap',ack=False),dict(x=750,y=920))
        self.w.tick(self.now+50)
        self.assertEqual(t['status'],'blocked')
        self.assertRaises(ValueError,self.w.phone_goal,dict(action='resume',id=t['id']),self.now+51)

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
