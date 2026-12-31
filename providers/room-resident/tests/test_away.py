"""Receiver checks for a signed Site request, without connecting to a phone."""
import base64
import hashlib
import hmac
import json
import sys
from pathlib import Path
import unittest
import uuid
import importlib.util
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import away


class RoomAwayTests(unittest.TestCase):
    def setUp(self):
        away.SEEN.clear()
        self.key=b'test-authorization'
        self.now=1234567890000

    def packet(self,method='GET',path='/api/state',body=b'',age=0):
        payload=json.dumps(dict(method=method,path=path,body=base64.b64encode(body).decode(),
                                ts=self.now-age,id=str(uuid.uuid4())))
        return dict(payload=payload,tag=hmac.new(self.key,b'request:'+payload.encode(),hashlib.sha256).hexdigest())

    def test_chat_request_and_single_use(self):
        msg=b'{"id":"abc","text":"hello"}'
        packet=self.packet('POST','/api/thread',msg)
        self.assertEqual(away.unpack(packet,self.key,self.now),('/api/thread','POST','owner',msg))
        with self.assertRaises(PermissionError):
            away.unpack(packet,self.key,self.now+1)

    def test_time_window(self):
        for age in (-60001,60001,180000):
            with self.assertRaises(PermissionError):
                away.unpack(self.packet(age=age),self.key,self.now)
        self.assertEqual(away.unpack(self.packet(age=60000),self.key,self.now)[0],'/api/state')

    def test_signature_and_route(self):
        tampered=self.packet()
        tampered['payload']+=' '
        for packet in (tampered,self.packet('POST','/api/pair',b'{}'),
                       self.packet('GET','/owner.token'),self.packet('PUT','/api/observer',b'{}'),
                       self.packet('POST','/api/controls',b'{}'),self.packet('GET','//elsewhere')):
            with self.assertRaises(PermissionError):
                away.unpack(packet,self.key,self.now)

    def test_personality_instructions_on_signed_relay(self):
        path='/api/personality-instructions'
        body=json.dumps({'instructions':'Be curious. ' * 3000}).encode()
        for src in ('lan.py','mac-away-support/lan.py'):
            spec=importlib.util.spec_from_file_location('candidate_lan',Path(__file__).resolve().parents[1]/src)
            relay=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(relay)
            with patch.object(away,'lan',relay):
                self.assertEqual(away.unpack(self.packet('GET',path),self.key,self.now),(path,'GET','owner',b''))
                self.assertEqual(away.unpack(self.packet('POST',path,body),self.key,self.now),(path,'POST','owner',body))
                with self.assertRaises(PermissionError):
                    away.unpack(self.packet('PUT',path,body),self.key,self.now)
                with self.assertRaises(ValueError):
                    away.unpack(self.packet('POST',path,b'x'*131073),self.key,self.now)

    def test_sensenova_android_and_new_room_assets_on_both_signed_relays(self):
        for src in ('lan.py','mac-away-support/lan.py'):
            spec=importlib.util.spec_from_file_location('candidate_lan',Path(__file__).resolve().parents[1]/src)
            relay=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(relay)
            command='/api/sensenova/android/command'
            with self.subTest(src=src),patch.object(away,'lan',relay):
                sleep=b'{"start":"00:00"}'
                self.assertEqual(away.unpack(self.packet('POST','/api/sleep',sleep),self.key,self.now),('/api/sleep','POST','owner',sleep))
                with self.assertRaises(PermissionError):
                    away.unpack(self.packet('GET','/api/sleep'),self.key,self.now)
                for method,path,body in (('GET','/api/sensenova/android',b''),('GET',command+'/'+('a'*32),b''),('POST',command,b'{}')):
                    self.assertEqual(away.unpack(self.packet(method,path,body),self.key,self.now),(path,method,'owner',body))
                for path in ('/room_fabric.js','/room_fabric_rest.json','/college_inventory.js','/tool_contact.js','/portrait_hair.js'):
                    self.assertEqual(relay.owner_route('GET',path),'static')
                with self.assertRaises(PermissionError):
                    away.unpack(self.packet('GET',command+'/invalid'),self.key,self.now)
                with self.assertRaises(PermissionError):
                    away.unpack(self.packet('PUT',command,b'{}'),self.key,self.now)

    def test_observer_and_limits(self):
        self.assertEqual(away.unpack(self.packet('POST','/api/observer',b'{}'),self.key,self.now)[2],'owner')
        for packet in (self.packet(body=b'x'),self.packet('POST','/api/thread',b'x'*16385)):
            with self.assertRaises(ValueError):
                away.unpack(packet,self.key,self.now)

    def test_host_view_and_journal_keep_owner_auth_on_both_signed_relays(self):
        for src in ('lan.py','mac-away-support/lan.py'):
            spec=importlib.util.spec_from_file_location('candidate_lan',Path(__file__).resolve().parents[1]/src)
            relay=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(relay)
            with self.subTest(src=src),patch.object(away,'lan',relay):
                for method,path,body,role in (
                    ('GET','/view',b'','static'),('GET','/view/epoch',b'','owner'),
                    ('GET','/api/execution',b'','owner'),('POST','/api/execution',b'{}','owner'),
                    ('POST','/api/observer',b'{"executionEpoch":2}','owner')):
                    self.assertEqual(away.unpack(self.packet(method,path,body),self.key,self.now),
                                     (path,method,role,body))
                for path in ('/host/status','/host/eye','/host/events','/host/checkpoint','/view/epoch?key=x'):
                    with self.assertRaises(PermissionError):
                        away.unpack(self.packet('GET',path),self.key,self.now)
