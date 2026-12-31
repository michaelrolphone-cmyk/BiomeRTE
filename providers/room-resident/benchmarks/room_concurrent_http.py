"""Isolated Room HTTP experiment during checked Chromium wardrobe intervals.

CHROME=/path/to/chrome python benchmarks/room_concurrent_http.py
Uses an isolated DB, real loopback handlers, test handset and synthetic geometry.
No ADB, external send, resident configuration change or inference call.
"""
import http.client
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

from observer_control import CHROME, ROOT, measure
sys.path.insert(0, str(ROOT / 'tests'))
import room_fabric
from test_room_fabric import packet


class Interaction:
    def call(self, role, path, body=None):
        conn = http.client.HTTPConnection(*self.address, timeout=4)
        try:
            conn.request('GET' if body is None else 'POST', '/api/'+path,
                         None if body is None else json.dumps(body),
                         {'Authorization':'Bearer '+self.service.keys[role],'Content-Type':'application/json'})
            reply = conn.getresponse()
            payload = reply.read()
            assert reply.status == 200, (reply.status, payload[:130])
            return json.loads(payload)
        finally:
            conn.close()

    def prepare(self, service, address):
        self.service, self.address = service, address
        w = service.world
        # This temporary physics fixture must be awake independently of
        # the test machine's time of day. No enrolled settings are read.
        from resident_sleep import datetime, timedelta, ZONE
        w.sleep_start = (datetime.now(ZONE) + timedelta(hours=4)).strftime('%H:%M')
        w.autonomous_resident = True
        w.s.update(x=-1, z=-1, silk=True, portrait=True, phoneHeld=True, paused=False)
        assert room_fabric.receive(w, packet(w))
        w.device.attach('fixture')
        self.ui = dict(package='org.example.reader',device='play',apps=['org.example.reader'],
                       internet=True,view='a'*64,bridgeInstance='bridge-one',sessionId='fixture',
                       lastOperation=None,activeOperation=None,nodes=[])
        assert self.call('phone','handset',self.ui)['command'] is None
        self.op = w.begin(dict(action='grasp_fabric', target='quilt', hand='right',
                               point=[.88,.42]), time.time()-4, resident=True)
        self.revision = w.s['roomRevision']

    def exercise(self):
        w = self.service.world
        now = time.perf_counter
        begin = now()
        message = dict(id='pending-probe',text='Which lasts longer, 70 minutes or an hour? How much longer?')
        self.call('owner','thread',message)
        posted = now()
        assert message['text'] in json.dumps(self.call('owner','thread'))
        visible = now()
        with w.lock:
            assert w.physical_work()['pending'] and w.s['activity']['id'] == self.op
            assert self.service.renderer_progress.snapshot(self.revision)['pending']
            uid = w.begin(dict(action='phone',target='home',input={},view=self.ui['view']),
                          time.time(),resident=True)
        until = now()+2
        while True:
            cmd = self.call('phone','handset',self.ui)['command']
            if cmd: break
            assert now() < until
            time.sleep(.01)
        assert cmd['id']==uid
        delivered = now()
        self.call('phone','ack',dict(id=uid,ok=True))
        ack = now()
        assert self.call('phone','handset',self.ui)['command'] is None
        with w.lock:
            assert w.s['lastOutcome']['action']=='phone' and w.s['activity']['id']==self.op
            assert w.s['roomRevision']==self.revision and not w.s.get('fabricHold')
        self.times = dict(post=posted-begin,postAndRead=visible-begin,phoneDispatch=delivered-visible,
                          phoneAck=ack-delivered,phoneWithAck=ack-visible)
        self.times = {k:round(v*1000,2) for k,v in self.times.items()}


if __name__ == '__main__':
    script = subprocess.check_output([str(ROOT/'node_modules/.bin/esbuild'),'benchmarks/observer_control.mjs',
                                      '--bundle','--format=esm','--target=es2022'],cwd=ROOT)
    runs = []
    for _ in range(3):
        concurrent = Interaction()
        with tempfile.TemporaryDirectory() as tmp:
            row = measure(Path(tmp),'wardrobe',script,concurrent)
        row.update(httpMs=concurrent.times,graspUnresolved=True,handsetCommands=1)
        runs.append(row)
    print(json.dumps(dict(
        scope='Isolated Room HTTP, real browser JS wardrobe fallback, 24 checked 48x16 jersey intervals per run. Independent pending right quilt grip. Synthetic paired handset and accepted scene. No live Android device or model.',
        browser=subprocess.check_output([CHROME,'--version'],text=True).strip(),
        medianMs={k:statistics.median(r['httpMs'][k] for r in runs) for k in runs[0]['httpMs']},
        controlsDuringWork=sum(c['duringBlock'] for r in runs for c in r['controls']),runs=runs),indent=2))
