"""A real local transport session is independent of last-known UI age."""
import contextlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import server
from world import World
from owner_raw_touch import OwnerRawTouch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"android"))
import bridge


class HandsetLifecycle(unittest.TestCase):
    def test_real_socket_disconnect_preserves_observation_and_reconnects(self):
        with tempfile.TemporaryDirectory() as temp:
            world=World(Path(temp)/'room.sqlite',time.time())
            self.addCleanup(world.db.close)
            service=SimpleNamespace(world=world,play=None,keys={'phone':'test-fixture-token','owner':'test-owner-token'},
                screen=None,screen_view=None,screen_at=0,phone_ready=threading.Event(),owner_touch=Mock(),owner_raw_touch=OwnerRawTouch())
            with server.Server(service,0) as httpd:
                thread=threading.Thread(target=httpd.serve_forever,daemon=True)
                thread.start()
                try:
                    with patch.object(bridge,'HOST_PORT',httpd.server_port):
                        def submit(session,view,package='example.notes'):
                            body=dict(package=package,view=view,device='play',physical=False,
                                      apps=[package],nodes=[],sessionId=session,rawTouch=True)
                            return bridge.call('test-fixture-token','POST','/api/handset',
                                               json.dumps(body).encode(),'application/json')[0]
                        with bridge.HandsetSession('test-fixture-token','play') as first:
                            first.ensure()
                            ident=first.ident
                            self.assertTrue(world.online(time.time()))
                            self.assertFalse(world.device.live_observation())
                            self.assertEqual(submit(ident,'a'*64),200)
                            self.assertTrue(world.device.live_observation())
                            seen=world.device.seen
                            self.assertTrue(world.online(seen+600))
                            self.assertEqual(world.device.current(seen+600)['observationAgeSeconds'],600)
                            self.assertEqual(world.device.public(seen+600)['package'],'example.notes')
                            world.pause(True,time.time())
                            event=dict(phase='down',id=17,x=123.4,y=675.8,t=2000.25,pressure=.5)
                            body=json.dumps(dict(rawTouch=True,tab='tab',gesture='gesture',view='a'*64,events=[event])).encode()
                            self.assertEqual(bridge.call('test-owner-token','POST','/api/phone-control',body,'application/json')[0],200)
                            raw=bridge.call('test-fixture-token','POST','/api/handset/raw-touch',json.dumps(dict(sessionId=ident)).encode(),'application/json')
                            self.assertEqual(json.loads(raw[2])['batches'][0]['events'],[event])
                            self.assertEqual(bridge.call('test-fixture-token','POST','/api/phone-control',body,'application/json')[0],403)

                            with bridge.HandsetSession('test-fixture-token','play') as competing:
                                with self.assertRaises(OSError):competing.ensure()
                            first.ensure()
                            self.assertEqual(first.ident,ident)
                        # Real EOF, not expiry of the cached observation.
                        end=time.monotonic()+2
                        while world.device.connected() and time.monotonic()<end:time.sleep(.01)
                        self.assertFalse(world.online(seen+600))
                        self.assertIsNone(world.device.public(seen+600))
                        self.assertEqual(world.device.current(seen+600)['package'],'example.notes')
                        self.assertEqual(submit(ident,'b'*64),409)
                        with bridge.HandsetSession('test-fixture-token','play') as second:
                            second.ensure()
                            self.assertNotEqual(second.ident,ident)
                            self.assertFalse(world.device.live_observation())
                            self.assertEqual(submit(ident,'b'*64),409)
                            self.assertEqual(submit(second.ident,'c'*64,'example.other'),200)
                            self.assertTrue(world.device.live_observation())
                            self.assertEqual(world.device.current(time.time())['package'],'example.other')
                finally:httpd.shutdown()

if __name__=='__main__':unittest.main()
