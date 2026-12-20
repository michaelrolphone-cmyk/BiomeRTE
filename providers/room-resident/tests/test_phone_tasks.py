import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import phone_control as android
import phone_tasks as tasks
from play_setup import Setup
from world import World

APP='com.example.news'
V='a'*64
APPS=[android.PLAY,android.ROOM,'org.fossify.math']
VIEW=dict(package=android.PLAY,apps=APPS,device='play',view=V,internet=True,
          nodes=[dict(label='Install',x=321,y=444)])

class Tasks(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'room.sqlite'
        self.w=w=self.start(0)
        w.s['phoneHeld']=True
        w.handset(VIEW,0)

    def start(self,t):
        w=World(self.path,t,portrait=True)
        self.addCleanup(w.db.close)
        return w

    def tap(self,now=1):
        return self.w.begin(dict(action='phone',target='tap',view=V,input=dict(x=321,y=444),
                                 task=dict(goal='Install news',kind='install',package=APP)),now)

    def test_native_app_heartbeat_is_independent_of_screen_observation(self):
        self.assertTrue(self.w.snapshot(1)['online'])
        self.assertFalse(self.w.snapshot(1)['appOnline'])
        self.w.phone(2)
        self.assertTrue(self.w.snapshot(3)['appOnline'])
        self.assertFalse(self.w.snapshot(14)['appOnline'])
        self.assertTrue(self.w.snapshot(14)['online'])

    def test_parked_review_frees_the_resident_and_requires_one_approval(self):
        w=self.w
        first=self.tap()
        w.tick(10)
        self.assertIsNone(w.s['activity'])
        s=w.snapshot(10)
        self.assertEqual(s['phoneApproval']['id'],first)
        self.assertEqual(s['phoneTask']['status'],'waiting')
        self.assertNotIn('phone',s['available'])
        self.assertNotIn('pendingReview',s)
        w.begin(dict(action='wait',seconds=60),10)
        w.db.close()
        w=self.start(11)
        self.assertFalse(w.handset(VIEW,12)['command'])
        w.approve(dict(id=first,allow=True),13)
        self.assertRaises(ValueError,w.approve,dict(id=first,allow=True),13)
        a=w.approved_action(13)
        self.assertNotEqual(first,a['id'])
        self.assertEqual(w.handset(VIEW,15)['command']['id'],a['id'])
        self.assertIsNone(w.handset(VIEW,16)['command'])
        w.ack(dict(id=a['id'],ok=True),17)
        self.assertNotEqual(w.s['phoneTask']['status'],'done')
        w.handset(VIEW,19)
        self.assertEqual(w.s['phoneTask']['status'],'active')
        w.handset(dict(VIEW,apps=[*APPS,APP]),21)
        self.assertEqual(w.s['phoneTask']['status'],'done')
        self.assertTrue(w.vault.search('verified'))

    def test_missing_receipt_never_repeats(self):
        w=self.w
        uid=self.tap()
        w.approve(dict(id=uid,allow=True),2)
        self.assertIsNotNone(w.handset(VIEW,4)['command'])
        w.db.close()
        w=self.start(7)
        self.assertIsNone(w.handset(VIEW,9)['command'])
        w.tick(65)
        self.assertEqual(w.s['phoneTask']['status'],'blocked')
        self.assertIsNone(w.handset(VIEW,66)['command'])
        w.phone_goal(dict(id=w.s['phoneTask']['id'],action='resume'),67)
        self.assertIsNone(w.handset(VIEW,68)['command'])

    def test_changed_screen_expiry_and_cancel_never_dispatch(self):
        w=self.w
        uid=self.tap()
        w.tick(12)
        self.assertIsNone(w.handset(dict(VIEW,view='c'*64),13)['command'])
        self.assertRaises(ValueError,w.approve,dict(id=uid,allow=True),14)
        task=w.s['phoneTask']
        self.assertEqual(task['status'],'blocked')
        w.handset(VIEW,15)
        self.assertRaises(ValueError,w.phone_goal,dict(id='old',action='resume'),15)
        w.phone_goal(dict(id=task['id'],action='resume'),15)
        uid=self.tap(16)
        w.tick(25)
        w.tick(630)
        self.assertNotIn('phoneApproval',w.snapshot(631))
        w.phone_goal(dict(id=task['id'],action='cancel'),632)
        self.assertEqual(task['status'],'cancelled')
        self.assertRaises(ValueError,w.approve,dict(id=uid,allow=True),633)

    def test_loop_ignores_clock_and_image_churn_and_preserves_help(self):
        w=self.w
        for i in range(3):
            t=5+i*7
            view=dict(VIEW,view=str(i)*64,nodes=[dict(label='Search',x=300,y=500)])
            w.handset(view,t)
            uid=w.begin(dict(action='phone',target='tap',input=dict(x=300,y=500),view=view['view']),t)
            w.handset(view,t+2)
            w.ack(dict(id=uid,ok=True),t+3)
            w.handset(dict(view,view='f'*64,nodes=[*view['nodes'],dict(label='12:15',x=400,y=15)]),t+5)
        self.assertEqual(w.s['phoneTask']['status'],'blocked')
        self.assertNotIn('phone',w.choices(25))
        self.assertIn('dance',w.choices(25))
        w.db.close()
        self.assertEqual(self.start(26).snapshot(26)['phoneTask']['status'],'blocked')

    def test_google_play_welcome_is_not_a_search_result(self):
        w=self.w
        uid=w.begin(dict(action='phone',target='store',view=V,input=dict(text='News'),
                         task=dict(goal='Install news',kind='install',package=APP)),1)
        self.assertEqual(w.handset(VIEW,3)['command']['id'],uid)
        w.ack(dict(id=uid,ok=True),4)
        login=dict(VIEW,view='b'*64,nodes=[dict(label='Sign in',x=500,y=700)])
        self.assertIsNone(w.handset(login,5)['command'])
        t=w.s['phoneTask']
        self.assertEqual(t['status'],'blocked')
        self.assertIn('Room-Play-Sign-In.command',t['reason'])
        self.assertNotIn('phone',w.choices(5))
        self.assertNotIn('phoneApproval',w.snapshot(5))
        self.assertIsNone(w.handset(VIEW,6)['command'])
        self.assertEqual(t['status'],'blocked')
        w.phone_goal(dict(id=t['id'],action='resume'),7)
        self.assertIn('phone',w.choices(7))
        self.assertFalse(tasks.play_signin(android.observation(dict(login,package=APP))))
        self.assertFalse(tasks.play_signin(android.observation(dict(login,nodes=[dict(label='Sign in tools',x=2,y=2)]))))

    def test_signin_and_switch_never_authorize_a_gesture(self):
        t=tasks.fresh(1,'Search Play')
        t['device']='play'
        ui=android.observation(dict(VIEW,sensitive=True,blocked='authentication'))
        self.assertTrue(tasks.inspect(t,ui,2))
        self.assertEqual(t['status'],'blocked')
        self.assertFalse(tasks.inspect(t,android.observation(dict(VIEW,device='physical')),3))
        self.assertTrue(tasks.inspect(t,android.observation(VIEW),4))
        self.assertEqual(t['status'],'active')
        self.assertTrue(tasks.inspect(t,android.observation(dict(VIEW,device='redroid')),5))
        self.assertEqual(t['status'],'blocked')

    def test_objective_only_after_read_and_no_unread_leak(self):
        w=self.w
        w.inbox('Search Google Play for a calculator.','owner-play-1',1)
        self.assertIsNone(w.observe(1)['phoneTask'])
        uid=w.begin(dict(action='read'),2)
        w.phone(4)
        w.ack(dict(id=uid,ok=True),5)
        self.assertEqual(w.s['phoneTask']['status'],'active')
        self.assertNotIn('requestText',w.snapshot(5)['phoneTask'])
        self.assertIn('calculator',w.observe(5)['phoneTask']['requestText'])
        self.assertFalse(any('Search Google Play' in n['note'] for n in w.vault.search('calculator')))

    def test_discovered_package_needs_real_install_and_listing_evidence(self):
        t=tasks.fresh(1,'Install news','install')
        t.update(attempts=4,installedBefore=APPS)
        d=dict(action='phone_result',target='complete',task=dict(package=APP))
        self.assertRaises(ValueError,tasks.valid_result,t,d,android.observation(VIEW))
        ui=android.observation(dict(VIEW,apps=[*APPS,APP],nodes=[dict(label='Open',x=93,y=60)]))
        self.assertTrue(tasks.inspect(t,ui,10))
        self.assertEqual(t['status'],'active')
        tasks.valid_result(t,d,ui)
        self.assertRaises(ValueError,tasks.valid_result,t,dict(d,task=dict(package=APPS[2])),ui)

class SetupTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        (root/'play-phone').mkdir()
        (root/'play-phone/sdk-terms.txt').write_text('f'*33333)
        (root/'data').mkdir()
        (root/'data/room.apk').write_bytes(b'fixture')
        self.setup=Setup(root/'data')

    def test_no_implicit_setup_or_replay(self):
        with patch('play_setup.subprocess.Popen') as proc:
            s=self.setup
            for d in ({},{'accept':True,'version':'older'},{'version':s.version,'accept':1},
                      {'accept':True,'version':s.version,'command':'other'}):
                self.assertRaises(ValueError,s.request,d)
            proc.assert_not_called()
            d=dict(accept=True,version=s.version)
            s.request(d)
            self.assertEqual(s.public()['state'],'installing')
            self.assertRaises(ValueError,s.request,d)
            proc.assert_called_once()

    def test_changed_release_and_failure_never_switch(self):
        s=self.setup
        s.save('installing','Pending')
        with patch('play_setup.subprocess.run',side_effect=OSError) as run:
            s.install(s.version)
            self.assertEqual(s.public()['state'],'failed')
            run.assert_called_once()
        s.terms.write_text('g'*35000)
        self.assertRaises(ValueError,s.request,dict(accept=True,version=s.version))
