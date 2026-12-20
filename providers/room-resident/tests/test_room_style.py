"""Room edits go through the same choice, effect and camera paths as other actions."""
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import brain
from room_style import ORIGINAL
from server import Resident, Server
from world import World


class RoomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'room.sqlite'
        self.now = 100.
        self.w = World(self.path, self.now)

    def tearDown(self):
        self.w.db.close()
        self.tmp.cleanup()

    def reopen(self):
        self.w.db.close()
        self.w = World(self.path, self.now)

    def style(self, mode='custom', **values):
        uid = self.w.begin(dict(action='style_room', target=mode, room=values), self.now)
        self.now += 4
        self.w.tick(self.now)
        self.assertEqual(self.w.snapshot(self.now)['roomRevision'], uid)

    def test_old_database_retains_action_and_switch(self):
        uid = self.w.begin(dict(action='walk', target='vanity'), self.now)
        with self.w.db:
            self.w.s.pop('room')
            self.w.s.pop('roomRevision')
            self.w.s['lamp'] = False
            self.w.persist()
        self.reopen()
        state = self.w.snapshot(self.now)
        self.assertEqual(state['actionId'], uid)
        self.assertEqual(state['room'], ORIGINAL)
        self.assertFalse(state['lamp'])
        self.now += 20
        self.w.tick(self.now)
        self.assertIn('switch_lamp', self.w.choices(self.now))

    def test_atomic_fade_pause_restart_and_undo(self):
        w = self.w
        self.assertNotIn('previous', w.choices(self.now)['style_room'])
        uid = w.begin(dict(action='style_room', target='custom',
                          room={'walls':'#F0Ab00', 'string':0, 'daylight':14}), self.now)
        self.now += 1.6
        w.pause(True, self.now)
        self.now += 62
        self.reopen()
        s = self.w.snapshot(self.now)
        self.assertAlmostEqual(s['progress'], .5)
        self.assertEqual(s['room'], ORIGINAL)
        self.assertEqual(s['roomTarget'], dict(ORIGINAL, walls='#f0ab00', string=0, daylight=14))
        self.assertEqual(s['actionId'], uid)
        self.w.pause(False, self.now)
        self.now += 3
        self.w.tick(self.now)
        self.reopen()
        self.w.tick(self.now)
        self.assertEqual(self.w.db.execute('SELECT count(*) FROM journal').fetchone()[0], 1)
        self.assertEqual(self.w.observe(self.now)['room'], s['roomTarget'])
        self.style(rug='#223344')
        self.reopen()
        self.style('previous')
        self.assertEqual(self.w.s['room'], s['roomTarget'])
        self.style('original')
        self.assertEqual(self.w.s['room'], ORIGINAL)

    def test_offline_in_bed_and_manual_switch(self):
        self.w.s.update(posture='lying')
        self.assertFalse(self.w.online(self.now))
        self.style(power=False, vanity=19)
        self.style(ceilingColor='#0F0F0F', daylight=85)
        self.assertFalse(self.w.s['lamp'])
        self.style(string=100)
        self.assertTrue(self.w.s['lamp'])
        self.w.s.update(posture='standing', x=.12, z=-1.54, yaw=3.14159)
        before = self.w.s['room'].copy()
        for expected in (False, True):
            uid = self.w.begin(dict(action='switch_lamp'), self.now)
            self.now += 2
            self.w.tick(self.now)
            self.assertEqual(self.w.s['roomRevision'], uid)
            self.assertEqual(self.w.s['lamp'], expected)
            self.assertEqual(self.w.s['room'], before)

    def test_reject_invalid_mixed_or_noop_edits_before_mutation(self):
        before = deepcopy(self.w.s)
        for mode, value in [('previous', {}), ('original', {'vanity':75}), ('original', {})] + [
            ('custom', v) for v in (None, [], {}, {'walls':'#FFF'}, {'stringColor':'original'},
                {'walls':'#123456', 'ceiling':-1}, {'ceiling':70}, {'power':0}, {'vanity':True},
                {'rug':'red'}, {'daylight':101}, {'ceiling':1.5}, {'string':float('nan')}, {'url':'x'})
        ]:
            with self.subTest(mode=mode, value=value), self.assertRaises(ValueError):
                self.w.begin(dict(action='style_room', target=mode, room=value, remember='reject'), self.now)
            self.assertEqual(self.w.s, before)
        self.assertFalse(self.w.observe(self.now)['memories'])

    def test_model_can_edit_fields_in_prompt_order(self):
        cfg = brain.read_config(self.path.parent)
        decision = {'action':'style_room', 'target':'custom', 'text':'', 'intent':'Cool colors',
                    'room':[{'stringColor':'#0000ff'}, {'ceiling':0}, {'bedding':'#006400'}]}
        reply = {'choices':[{'message':{'content':json.dumps(decision)}}]}
        with patch.object(brain, 'SHARE', self.path.parent), patch.object(brain.LOCAL, 'open',
                return_value=io.BytesIO(json.dumps(reply).encode())) as call:
            action = brain.choose(cfg, self.w.observe(self.now))
        schema = json.loads(call.call_args.args[0].data)['response_format']['json_schema']['schema']
        self.assertEqual(schema['properties']['room']['type'], 'array')
        self.assertNotIn('room', schema['required'])
        self.w.begin(action, self.now)
        self.w.tick(self.now + 4)
        self.assertEqual(self.w.s['room'], dict(ORIGINAL, stringColor='#0000ff', ceiling=0, bedding='#006400'))
        grouped = [{'walls':'#d4a373'}, {'ceiling':50, 'vanity':80, 'string':30}]
        parsed = brain.parse(json.dumps(dict(decision, room=grouped)))
        self.assertEqual(parsed['room'], dict(walls='#d4a373', ceiling=50, vanity=80, string=30))
        for entries in [[{}], [{'ceiling':5}, {'ceiling':6}]]:
            with self.assertRaises(ValueError):
                brain.parse(json.dumps(dict(decision, room=entries)))


class CameraTest(unittest.TestCase):
    def test_late_jpegs_cannot_replace_settled_room(self):
        with tempfile.TemporaryDirectory() as data:
            service = Resident(Path(data))
            w = service.world
            self.addCleanup(w.db.close)
            with Server(service, 0) as http:
                worker = threading.Thread(target=http.serve_forever, kwargs={'poll_interval':.03}, daemon=True)
                worker.start()
                def request(path, data=None, revision='base'):
                    role = 'renderer' if data else 'phone'
                    url = 'http://127.0.0.1:%s/api/%s' % (http.server_port, path)
                    req = Request(url, method='PUT' if data else 'GET', data=data, headers={
                        'X-Room-Revision':revision, 'Authorization':'Bearer '+service.keys[role]})
                    with urlopen(req, timeout=2) as response:
                        return response.read()
                old, new = b'\xff\xd8old\xff\xd9', b'\xff\xd8new\xff\xd9'
                try:
                    request('lens', old)
                    request('eye', old)
                    self.assertEqual(request('camera.jpg'), old)
                    now = time.time()
                    uid = w.begin(dict(action='style_room', room={'ceiling':50}), now)
                    w.tick(now + 4)
                    request('lens', old)
                    with self.assertRaises(HTTPError) as caught:
                        request('camera.jpg')
                    self.assertEqual(caught.exception.code, 503)
                    self.assertNotEqual(service.eye_revision, uid)
                    for path in ('eye', 'lens'):
                        request(path, new, uid)
                        request(path, old)
                    self.assertEqual(request('camera.jpg'), new)
                    self.assertEqual(service.eye_revision, uid)
                    self.assertEqual(service.eye, new)
                finally:
                    http.shutdown()
                    worker.join()
