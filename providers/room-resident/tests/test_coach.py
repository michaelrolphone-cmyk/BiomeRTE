"""Three-way text delivery, read receipts and owner-only phone tasks."""
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import coach
from server import Resident, Server
from world import World

class GroupChat(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'room.sqlite'
        self.now=10.
        self.w=World(self.path,self.now)
        self.addCleanup(lambda:self.w.db.close())
        self.w.s['phoneHeld']=True

    def post(self,text,sender='owner',uid='delivery-1'):
        return self.w.inbox(text,uid,self.now,sender=sender)

    def issue(self,action='read',**kw):
        self.w.phone(self.now)
        uid=self.w.begin(dict(action=action,**kw),self.now)
        self.now+=self.w.s['activity']['duration']+.001
        self.w.tick(self.now)
        return uid

    def ack(self,uid,**kw):
        self.w.ack(dict(id=uid,ok=True,**kw),self.now)

    def test_acknowledge_mixed_batch_once_and_keep_owner_request(self):
        owner=self.post('Open Calculator')
        plan=self.post('Try a balance exercise','coach')
        self.assertNotEqual(owner,plan)
        obs=self.w.observe(self.now)
        self.assertEqual(obs['conversation'],[])
        self.assertIn('owner and Routine Coach',obs['notification'])
        uid=self.issue()
        later=self.post('Stop','coach','another-2')
        self.ack(uid)
        self.assertEqual(self.w.s['readThrough'],plan)
        self.assertEqual(self.w.observe(self.now)['ownerReadThrough'],owner)
        self.assertEqual(self.w.s['phoneTask']['request'],owner)
        self.assertEqual(self.w.phone_instruction(self.w.s['phoneTask']),'Open Calculator')
        self.assertEqual([m['from'] for m in self.w.thread(True)],['owner','coach'])
        self.assertTrue(self.w.observe(self.now)['unread'])
        with patch('world.tasks.request',side_effect=AssertionError('replayed owner request')):
            self.ack(self.issue())
        self.assertEqual(self.w.s['readThrough'],later)
        self.assertEqual(self.w.s['phoneTask']['request'],owner)
        self.assertEqual(self.w.s['phoneTask']['status'],'active')
        self.assertFalse(self.w.observe(self.now)['unread'])

    def test_coach_alone_can_prompt_conversation_but_not_phone_control(self):
        uid=self.post('Open Calculator','coach')
        self.assertEqual(self.post('Open Calculator','coach'),uid)
        with self.assertRaises(ValueError):self.post('different retry','coach')
        self.assertIn('Routine Coach',self.w.observe(self.now)['notification'])
        self.assertEqual(self.w.coach_thread()[0]['from'],'coach')
        self.ack(self.issue())
        self.assertFalse(self.w.s.get('phoneTask'))
        self.assertEqual(self.w.phone_instruction({'request':uid}),'')
        self.ack(self.issue('text',text='Ready for practice'),text='Ready for practice')
        self.assertEqual([m['from'] for m in self.w.thread()],['coach','resident'])
        self.w.db.close()
        self.w=World(self.path,self.now)
        self.assertFalse(self.w.observe(self.now)['unread'])
        self.assertEqual(self.w.thread(True)[0]['from'],'coach')

    def test_only_known_legacy_delivery_ids_change_and_no_duplicate(self):
        self.post('Routine Coach says hello')
        nonce='sophia-coaching-kickoff-20261220-v1'
        key=self.post('Session one','owner',nonce)
        self.ack(self.issue())
        before=self.w.thread()
        for i in range(2):
            self.w.db.close()
            self.w=World(self.path,self.now)
            self.assertEqual(self.w.thread(),[before[0],dict(before[1],**{'from':'coach'})])
            self.assertEqual(key,self.post('Session one','coach',nonce))
            self.assertFalse(self.w.observe(self.now)['unread'])
            self.assertEqual([m['id'] for m in self.w.coach_thread()],[key])

    def test_legacy_coach_request_no_longer_directs_phone_after_upgrade(self):
        key=self.post('Open Calculator','owner','sophia-coaching-kickoff-20261220-v1')
        self.ack(self.issue())
        self.assertEqual(self.w.s['phoneTask']['request'],key)
        self.w.db.close()
        self.w=World(self.path,self.now)
        self.assertEqual(self.w.s['phoneTask']['status'],'cancelled')
        self.assertEqual(self.w.phone_instruction(self.w.s['phoneTask']),'')

    def test_inflight_owner_gesture_and_anchor_survive_coach_input(self):
        self.w.inbox_context={'id':1,'package':'test'}
        self.w.s['activity']={'action':'phone','ownerRequest':1,'issued':False}
        with patch('world.tasks.interrupt',side_effect=AssertionError('coach interrupted owner')):
            self.post('Practice','coach')
        self.assertEqual(self.w.inbox_context['id'],1)
        self.assertTrue(self.w.s['activity']['ownerRequest'])

class CoachAPI(unittest.TestCase):
    def test_role_bound_chat_and_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp)
            service=Resident(data)
            srv=Server(service,0)
            thread=threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            port=srv.server_port
            def call(role,path='/api/thread',body=None,**headers):
                c=HTTPConnection('127.0.0.1',port,timeout=8)
                try:
                    c.request('GET' if body is None else 'POST',path,
                              None if body is None else json.dumps(body),
                              {'Authorization':'Bearer '+service.keys[role],**headers})
                    r=c.getresponse()
                    return r.status,json.loads(r.read())
                finally:c.close()
            try:
                self.assertNotEqual(service.keys['owner'],service.keys['coach'])
                self.assertEqual((data/'coach.token').stat().st_mode&0o077,0)
                self.assertEqual(call('owner',body=dict(id='same-nonce',text='My private history'))[0],200)
                self.assertEqual(coach.exchange(data,port),[])
                item=coach.exchange(data,port,delivery='same-nonce',text='Practice')
                self.assertEqual(item['sender'],'coach')
                self.assertEqual(item,coach.exchange(data,port,delivery='same-nonce',text='Practice'))
                self.assertEqual(call('owner',body={'id':'sophia-coaching-session2','text':'Warm up'})[1]['sender'],'coach')
                self.assertEqual(call('owner',body=dict(id='12345678',text='Good morning'))[1]['sender'],'owner')
                self.assertEqual([m['from'] for m in coach.exchange(data,port)],['coach','coach','owner'])
                self.assertEqual([m['from'] for m in call('owner')[1]],['owner','coach','coach','owner'])
                for path in ['/api/thread','/api/state','/api/memory','/api/camera.jpg','/api/roll']:
                    self.assertEqual(call('coach',path)[0],403)
                for path in ['/api/thread','/api/pause','/api/phone-goal','/api/style','/api/memory']:
                    self.assertEqual(call('coach',path,{'paused':True})[0],403)
                for role in ['owner','renderer','phone']:
                    self.assertEqual(call(role,'/api/coach/thread')[0],403)
                self.assertEqual(call('coach','/api/coach/thread',dict(id='wrongrole',text='x',sender='owner'))[0],409)
                self.assertEqual(call('owner','/api/thread',dict(id='wrongrole',text='x',sender='coach'))[0],409)
                self.assertEqual(len(service.world.thread()),4)
                legacy=call('phone','/api/phone')[1]
                native=call('phone','/api/phone',**{'X-Room-Participants':'1'})[1]
                self.assertEqual(legacy['ownerName'],'The Room')
                self.assertEqual(legacy['messages'][1]['text'],'Routine Coach\nPractice')
                self.assertEqual(legacy['messages'][-1]['text'],'Owner\nGood morning')
                self.assertEqual(native['messages'][1]['text'],'Practice')
                self.assertEqual(native['messages'][1]['from'],'coach')
                self.assertEqual(service.world.thread()[1]['text'],'Practice')
            finally:
                srv.shutdown()
                srv.server_close()
                thread.join(timeout=2)
                service.world.db.close()
