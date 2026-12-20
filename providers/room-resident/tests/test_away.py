"""Receiver checks for a signed Site request, without connecting to a phone."""
import base64
import hashlib
import hmac
import json
import sys
from pathlib import Path
import unittest
import uuid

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

    def test_observer_and_limits(self):
        self.assertEqual(away.unpack(self.packet('POST','/api/observer',b'{}'),self.key,self.now)[2],'owner')
        for packet in (self.packet(body=b'x'),self.packet('POST','/api/thread',b'x'*16385)):
            with self.assertRaises(ValueError):
                away.unpack(packet,self.key,self.now)
