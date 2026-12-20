import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import brain
import phone_control
from world import World


ROOM = phone_control.ROOM
VIEW = 'a'*64
APPS = [ROOM,'org.chromium.webview_shell','com.android.deskclock']
UI = dict(package=APPS[1], apps=APPS, view=VIEW, internet=True, catalog=['org.fossify.math'],
          nodes=[dict(x=301,y=477,label='Search',editable=True,focused=True)])


class AndroidControl(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'temp.db'
        self.w=World(self.path,0.)
        self.w.s['phoneHeld']=True
        self.w.handset(UI,0.)

    def tearDown(self):
        self.w.db.close()
        self.tmp.cleanup()

    def gesture(self,target,**data):
        return self.w.begin(dict(action='phone',view=VIEW,target=target,input=data),1.)

    def test_hold_and_see(self):
        self.w.s['phoneHeld']=False
        self.assertNotIn('android',self.w.observe(1))
        self.assertRaises(ValueError,self.gesture,'home')
        self.w.s['phoneHeld']=True
        self.w.inbox('A private incoming text','inbox-0001',2)
        self.w.handset(dict(UI,package=ROOM),3)
        obs=self.w.observe(3)
        self.assertEqual(obs['android']['nodes'],[])
        self.assertEqual(obs['conversation'],[])
        self.assertNotIn('tap',obs['available']['phone'])
        self.assertNotIn('store',obs['available']['phone'])
        self.assertIn('install',obs['available']['phone'])
        self.assertNotIn('phone',self.w.choices(24))

    def test_ack_and_delivery_across_restart(self):
        uid=self.gesture('open',package=APPS[2])
        self.assertIsNone(self.w.handset(UI,1.3)['command'])
        self.assertIsNone(self.w.phone(3)['command'])
        cmd=self.w.handset(UI,4)['command']
        self.assertEqual(cmd['id'],uid)
        self.assertEqual(cmd['input'],dict(package=APPS[2]))
        self.w.db.close()
        self.w=World(self.path,5)
        self.assertIsNone(self.w.handset(UI,5)['command'])
        self.w.ack(dict(id=uid,ok=True),5)
        self.assertNotIn('phone',self.w.choices(5))
        self.w.ack(dict(id=uid,ok=True),6)
        self.assertEqual(self.w.db.execute('select count(*) from journal').fetchone()[0],1)
        for time in range(6,52):
            self.assertIsNone(self.w.handset(dict(UI,package=APPS[2]),time)['command'])
        self.assertTrue(self.w.online(51))
        self.assertEqual(self.w.observe(51)['android']['package'],APPS[2])
        self.w.inbox('hi','external-1',52)
        uid=self.w.begin(dict(action='read'),52)
        self.assertEqual(self.w.handset(UI,53)['command'],dict(action='return'))
        self.assertEqual(self.w.phone(54)['command']['id'],uid)
        self.w.ack(dict(id=uid,ok=True),54)
        self.assertEqual(self.w.observe(55)['conversation'][-1]['text'],'hi')

    def test_android_receipt_releases_native_process_and_survives_upgrade(self):
        from biome_cycle import Cycle
        try: import biomerte.app
        except ImportError: self.skipTest('requires BiomeRTE checkout')
        data=Path(self.tmp.name)
        cycle=Cycle(data)
        self.assertTrue(cycle.ready(self.w))
        uid=self.gesture('browse',url='https://example.org/')
        self.assertTrue(cycle.record(self.w.s['activity']))
        self.assertEqual(self.w.handset(UI,4)['command']['id'],uid)
        self.w.ack(dict(id=uid,ok=True),5)
        self.assertEqual(self.w.s['last'],'Android browse')
        self.assertEqual(self.w.s.pop('lastOutcome'),dict(id=uid,action='phone',ok=True))
        with self.w.db: self.w.persist()
        self.w.db.close()
        self.w=World(self.path,6,portrait=True)
        cycle=Cycle(data)
        self.assertTrue(cycle.ready(self.w))
        self.assertEqual(self.w.s['lastOutcome'],dict(id=uid,action='phone',ok=True))
        self.assertIsNone(self.w.handset(UI,7)['command'])
        self.assertEqual(self.w.s['turns'],1)
        self.w.begin(dict(action='dance',target='Steps'),8)
        self.assertTrue(cycle.record(self.w.s['activity']))
        self.w.tick(70)
        self.assertTrue(Cycle(data).ready(self.w))
        self.w.s['lastOutcome']['id']='stale'
        with self.assertRaises(RuntimeError): cycle.ready(self.w)

    def test_typed_outcome_is_independent_of_display_label(self):
        from biome_cycle import Cycle
        cycle=object.__new__(Cycle)
        cycle.phase='choose'
        uid=self.gesture('home')
        self.w.handset(UI,4)
        self.w.ack(dict(id=uid,ok=True),5)
        self.w.s['last']='Translated label'
        with patch.object(cycle,'_advance') as call:
            self.assertTrue(cycle.ready(self.w))
            call.assert_called_once_with(dict(id=uid,action='phone'),dict(id=uid,action='phone',ok=True))
        self.w.s.pop('lastOutcome')
        self.w.s['last']='Android home'
        self.w.db.execute('DELETE FROM receipts')
        with self.assertRaises(RuntimeError): cycle.ready(self.w)

    def test_approval_is_bound_to_action_and_fresh_view(self):
        sensitive=dict(UI,nodes=[dict(label='Publish',x=401,y=701)])
        self.w.handset(sensitive,.5)
        uid=self.gesture('tap',x=401,y=701)
        self.assertIn('Publish',self.w.snapshot(4)['phoneApproval']['summary'])
        self.assertIsNone(self.w.handset(sensitive,5)['command'])
        self.assertRaises(ValueError,self.w.approve,dict(id='wrong',allow=True),6)
        self.w.approve(dict(id=uid,allow=True),7)
        self.assertRaises(ValueError,self.w.approve,dict(id=uid,allow=True),8)
        self.assertIsNone(self.w.handset(dict(sensitive,view='b'*64),9)['command'])
        self.assertIn('changed',self.w.s['last'])

    def test_reject_arbitrary_and_stale_input(self):
        for target,inputs in [('install',dict(package='com.random.app')),('open',dict(package=';echo test')),
                    ('store',dict(package=APPS[1])),('browse',dict(url='http://example.org')),
                    ('browse',dict(url='https://127.0.0.1')),('browse',dict(url='https://user:password@test.com')),
                    ('type',dict(text='x\ny')),('swipe',dict(x=1,y=1,x2=1,y2=1001)),
                    ('tap',dict(x=1,y=True)),('shell',{})]:
            with self.subTest(target=target), self.assertRaises(ValueError): self.gesture(target,**inputs)
        self.assertRaises(ValueError,self.w.begin,dict(action='phone',target='home',view='b'*64),1)
        self.assertEqual(self.w.s['turns'],0)
        self.w.handset(dict(UI,sensitive=True),2)
        self.assertEqual(self.w.choices(2)['phone'],['back','home'])
        self.assertEqual(self.w.observe(2)['android']['nodes'],[])

    def test_manual_takeover_requires_pause(self):
        action=dict(view=VIEW,target='home')
        self.assertRaises(ValueError,self.w.manual,action,1)
        self.w.pause(True,2)
        self.w.manual(action,3)
        self.assertRaises(ValueError,self.w.manual,action,3)
        cmd=self.w.handset(UI,4)['command']
        self.assertEqual(cmd['target'],'home')
        self.assertIsNone(self.w.handset(UI,5)['command'])
        self.assertRaises(ValueError,self.w.pause,False,6)
        self.w.ack(dict(id=cmd['id'],ok=True),7)
        self.w.handset(UI,8)
        self.w.pause(False,8)
        self.assertEqual(self.w.s['turns'],0)

    def test_verified_catalog_download_uses_longer_timeout(self):
        uid=self.gesture('install',package='org.fossify.math')
        cmd=self.w.handset(UI,4)['command']
        self.assertEqual(cmd['id'],uid)
        self.assertIsNone(self.w.handset(UI,60)['command'])
        self.w.ack(dict(id=uid,ok=True),65)
        self.assertEqual(self.w.s['last'],'Android install org.fossify.math')

    def test_unread_in_hand_does_not_compete_with_old_phone_tasks(self):
        self.w.inbox('incoming', 'notif-2222', 1)
        obs=self.w.observe(1)
        reply={'choices':[{'message':{'content':'{"action":"read","target":"","text":"","intent":"Read"}'}}]}
        with patch.object(brain,'SHARE',self.path.parent), patch.object(brain.LOCAL,'open',
                return_value=io.BytesIO(json.dumps(reply).encode())) as call:
            decision=brain.choose(brain.read_config(self.path.parent),obs)
        schema=json.loads(call.call_args.args[0].data)['response_format']['json_schema']['schema']
        self.assertEqual(schema['properties']['action']['enum'],['read'])
        self.w.begin(decision,1)
        self.assertFalse(self.w.observe(2)['conversation'])

    def test_model_sees_android_screen_and_appropriate_actions(self):
        obs=self.w.observe(1)
        decision=dict(action='phone',target='tap',input=dict(x=301,y=477),text='',intent='Search')
        reply={'choices':[{'message':{'content':json.dumps(decision)}}]}
        with patch.object(brain,'SHARE',self.path.parent), patch.object(brain.LOCAL,'open',
            return_value=io.BytesIO(json.dumps(reply).encode())) as call:
            d=brain.choose(brain.read_config(self.path.parent),obs,b'eye',screen=b'android')
        content=json.loads(call.call_args.args[0].data)['messages'][1]['content']
        self.assertTrue(content[-1]['image_url']['url'].startswith('data:image/png;'))
        self.assertEqual(d,decision)
        self.w.begin(dict(d,view=VIEW),1)
        self.assertEqual(self.w.snapshot(1.5)['touch'],dict(x=301,y=477))
