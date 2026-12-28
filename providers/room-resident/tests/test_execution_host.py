"""Exercise HTTP boundaries and journal transactions with a manual renderer."""
import contextlib
import http.client
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from execution_authority import ExecutionAuthority, Fenced
from execution_director import Channel, local
import execution_host as host
from execution_observations import observe, read_eye, read_events, ObservationUnavailable


class HostTest(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        tmp = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.a = self.stack.enter_context(ExecutionAuthority(tmp/'mac'))
        origin = host.World(tmp/'origin')
        self.a.seed(host.seed(origin.s,source='same-build'))
        origin.db.close()
        epoch = self.a.acquire('test',ttl=40)
        cfg = dict(host_id='test',key='x'*36,view_key='y'*36,sense_key='z'*36,source='same-build')
        self.stack.enter_context(patch.object(host.Room,'launch'))
        self.stack.enter_context(patch.object(host.server,'owner_page',return_value=b'test only'))
        url,self.r = self.stack.enter_context(local(cfg,epoch))
        cfg['local_url']=url
        self.ch = Channel(url,cfg,epoch,self.a)
        self.ch.pulse(35)
        self.ch.call('start',self.a.restore('test',epoch)['snapshot'])

    def packet(self):
        r = self.r
        return dict(device='fixture',actionId=r.current.get('actionId'),frame=r.step_id,revision=r.world.s['roomRevision'],
                    clock=r.current['clock'],metrics={},physical=dict(format='room-physical/1',
                          payload={'test':True},identity=dict(r.current)))

    def test_renderer_announcement_is_not_physical_progress(self):
        c = http.client.HTTPConnection('127.0.0.1',self.r.port,timeout=5)
        self.addCleanup(c.close)
        c.request('POST','/host/device',json.dumps(dict(device='fixture')),
                  {'Authorization':'Bearer '+self.r.keys['renderer']})
        response = c.getresponse()
        self.assertEqual(response.status,200)
        response.read()
        status = self.ch.sync(True)
        self.assertEqual(status['device'],'fixture')
        self.assertEqual((status['sequence'],status['frames']),(0,0))
        self.assertFalse(self.ch.transfers)
        self.r.sample(True)
        with self.assertRaisesRegex(ValueError,'device changed'):
            self.r.complete(dict(self.packet(),device='other'))
        self.r.complete(self.packet())
        self.assertEqual(self.ch.sync(True)['sequence'],1)

    def test_ordered_journal_and_current_owner(self):
        self.assertIn(self.r.view_key,self.ch.viewer_grant())
        self.assertNotIn(self.r.keys['owner'], self.ch.viewer_grant())
        self.ch.submit('test',dict(kind='message',text='one'),'user',1)
        self.ch.sync()
        self.r.sample(True)
        with self.assertRaisesRegex(ValueError,'second simulation writer'):
            self.r.sample(True)
        R = self.packet()
        with self.assertRaisesRegex(ValueError,'mixed physical'):
            self.r.complete(dict(R,clock=R['clock']+1))
        R['physical']['identity']['x']+=1
        with self.assertRaisesRegex(ValueError,'physical history'):
            self.r.complete(R)
        self.assertEqual(self.a.status()['sequence'],0)
        self.assertEqual(self.a.command('test')['state'],'dispatched')
        self.r.complete(self.packet())
        self.ch.sync()
        self.assertEqual(self.a.command('test')['state'],'settled')
        self.assertEqual([e['kind'] for e in self.ch.events],['message','input'])
        self.ch.submit('test',dict(kind='message',text='one'),'user',1)
        self.ch.sync()
        self.assertFalse(self.r.commands)
        checkpoint = host.unpack(self.a.restore('test',1)['snapshot'])
        self.assertEqual(checkpoint['controls'],host.controls(self.r.world))
        self.assertNotIn('physical',self.ch.call('status'))
        self.assertNotIn('state',self.ch.call('measurements'))
        self.a.release('test',1)
        with self.assertRaises(Fenced):
            self.ch.submit('late',dict(kind='message',text='late'),'user',2)
        self.assertIsNone(self.a.command('late'))

    def test_no_replication_per_frame_and_correct_rejection(self):
        for index in range(4):
            self.r.sample(True)
            self.r.complete(self.packet())
            self.ch.sync()
        self.assertEqual(len(self.ch.transfers),1)
        self.ch.submit('old',dict(revision='retired',kind='message',text='late'),'user',1)
        self.ch.sync()
        self.r.sample(True)
        self.r.complete(self.packet())
        self.ch.sync()
        self.assertEqual(self.a.command('old')['receipt']['status'],'rejected')
        self.assertEqual(len(self.ch.transfers),2)
        self.assertEqual([x['kind'] for x in self.ch.events],['input'])

    def test_delivery_rechecks_frame_age_body_digest_and_epoch(self):
        self.r.sample(True)
        self.r.complete(self.packet())
        c = http.client.HTTPConnection('127.0.0.1',self.r.port,timeout=5)
        self.addCleanup(c.close)
        jpeg = b'\xff\xd8fixture\xff\xd9'
        at = time.time()
        c.request('PUT','/api/eye',jpeg,{'Authorization':'Bearer '+self.r.keys['renderer'],
                  'X-Material-Freshness':json.dumps(dict(pending=True,bodyClock=self.r.current['clock'])),
                  'X-Host-Frame':str(self.r.step_id),'X-Captured-At':str(at-.2),
                  'X-Room-Revision':self.r.world.s['roomRevision']})
        pending=c.getresponse()
        self.assertEqual(pending.status,200,pending.read())
        self.assertTrue(self.ch.call('measurements')['sensors']['eye']['pending'])
        c.request('PUT','/api/eye',jpeg,{'Authorization':'Bearer '+self.r.keys['renderer'],
                  'X-Material-Freshness':json.dumps(dict(pending=False,bodyClock=self.r.current['clock'])),
                  'X-Host-Frame':str(self.r.step_id),'X-Captured-At':str(at),
                  'X-Room-Revision':self.r.world.s['roomRevision']})
        response=c.getresponse()
        self.assertEqual(response.status,200,response.read())
        meta = self.ch.call('measurements')['sensors']['eye']
        req = dict(stream='room.eye',version='1',minSequence=1,notBefore=at,maxAge=5,epoch=1,
                   stateHash=meta['stateHash'],bodyFrame=meta['bodyFrame'])
        grant = self.ch.observation_grant()
        def read(consumer,query=req):
            return read_eye(grant,dict(host=consumer),query,lambda *args:True,
                            lambda h,e:self.ch.current())
        for name,route in [('test','local'),('mac','network')]:
            header,payload,counts = read(name)
            self.assertEqual((payload,counts['route']),(jpeg,route))
            self.assertEqual(counts['externalBytes']==0,route=='local')
            latest=observe(grant,dict(host=name),lambda *args: True,lambda h,e:self.ch.current())
            self.assertEqual(latest[:2],(header,payload))
            self.assertEqual(latest[2]['route'],route)
        self.r.eye_until = 0
        self.assertFalse(self.r.eye_demand())
        with self.assertRaises(ObservationUnavailable):
            observe(grant,dict(host='test'),lambda *args: True,lambda h,e:self.ch.current(),after=1)
        self.r.eye_until = 0
        self.assertTrue(self.r.eye_demand())
        self.r.sensors['eye']['bodyClock']+=1
        with self.assertRaises(ObservationUnavailable):
            read('test')
        self.r.sensors['eye']['bodyClock']-=1
        for bad in (dict(stateHash='bad'),dict(epoch=2),dict(minSequence=2),dict(notBefore=at+1)):
            with self.assertRaises(ObservationUnavailable):
                read('mac',dict(req,**bad))
        self.r.sensors['eye']['pending']=True
        with self.assertRaises(ObservationUnavailable):
            read('test')
        self.a.release('test',1)
        with self.assertRaises(ObservationUnavailable):
            read('test')

    def test_registered_consumers_are_fenced_and_camera_activation_is_local(self):
        grant = self.ch.observation_grant()
        self.assertFalse(self.r.eye_demand())
        allow = lambda stream,consumer,query: consumer['id']=='agent'
        current = lambda h,e: (h,e)==('test',1) and self.ch.current()
        with self.assertRaises(PermissionError):
            observe(grant,dict(id='invalid',host='test'),allow,current)
        self.assertFalse(self.r.eye_demand())
        self.r.event('message',text='visible')
        self.r.event('outcome',actionId='a',durable=False)
        for name,route in [('test','local'),('mac','network')]:
            args = grant,dict(id='agent',host=name),allow,current
            rows,counts = read_events(*args)
            self.assertEqual([r['sequence'] for r in rows],[1,2])
            self.assertFalse(rows[-1]['durable'])
            self.assertEqual(counts['route'],route)
            self.assertEqual(counts['externalBytes']==0,route=='local')
            self.assertEqual(read_events(*args,after=2)[0],[])
            with self.assertRaises(ObservationUnavailable):
                read_events(*args,after=3)
        self.assertFalse(self.r.eye_demand())
        for _ in range(256):
            self.r.event('message',text='roll')
        with self.assertRaises(ObservationUnavailable):
            read_events(*args)
        self.assertEqual(len(read_events(*args,after=2)[0]),256)
        self.a.release('test',1)
        with self.assertRaises(ObservationUnavailable):
            read_events(*args,after=258)

    def test_camera_progress_keeps_identity_without_resending_material(self):
        state = self.r.sample(True)
        self.r.current.update(quiltSurface=dict(seq=7,dynamics='oversize'),
                              textiles=dict(epoch='initial',seq=8,pieces=['mesh']))
        camera = self.r.viewer('a'*32)
        camera.observe(dict(lens='room',zoom=1,yaw=0,pitch=0,aspect=1))
        camera.input_sequence = 1
        other = self.r.viewer('b'*32)
        other.observe(dict(lens='follow',zoom=1,yaw=0,pitch=0,aspect=1))
        other.input_sequence = 2
        def request(path):
            c = http.client.HTTPConnection('127.0.0.1',self.r.port,timeout=5)
            try:
                c.request('GET',path,headers={'Authorization':'Bearer '+self.r.keys['renderer']})
                response=c.getresponse()
                self.assertEqual(response.status,200)
                return json.loads(response.read())
            finally:
                c.close()
        self.assertEqual([request('/host/camera')['demand']['inputSequence'] for _ in range(4)],[1,2,1,2])
        self.assertFalse(request('/host/camera')['eyeDemand'])
        self.ch.call('measurements')
        self.assertTrue(request('/host/camera')['eyeDemand'])
        self.r.draining=True
        progress=request('/host/progress')
        self.assertTrue(progress['execution']['save'])
        self.assertEqual(progress['execution']['frame'],state['execution']['frame'])
        self.assertEqual(progress['quiltSurface'],dict(seq=7))
        self.assertEqual(progress['textiles'],dict(epoch='initial',seq=8))
        for key in ('roomRevision','physicalEpoch','actionId','portraitDigest','silk','outfit',
                    'wardrobeFitScales','objects','physicalElapsed'):
            self.assertEqual(progress.get(key),state.get(key))
        self.assertTrue(self.r.busy)

    def test_delayed_solve_separates_body_clock_from_sensor_age(self):
        w = self.r.world
        w.s['silk'] = True
        state = self.r.sample(True)
        packet = dict(clock=state['clock'],revision=state['roomRevision'],
                      outfit=w.s['outfit'],actionId='',articulation={'invalid':True},
                      hair=dict(style=w.s['hair'],leftFront=30,rightFront=30,leftBack=20,rightBack=20))
        def send(at,frame):
            c = http.client.HTTPConnection('127.0.0.1',self.r.port,timeout=3)
            try:
                c.request('PUT','/api/appearance',json.dumps(packet),{'Authorization':'Bearer '+self.r.keys['renderer'],
                          'X-Captured-At':str(at),'X-Host-Frame':str(frame),'Content-Type':'application/json'})
                response = c.getresponse()
                return response.status,response.read()
            finally:
                c.close()
        # An authentic new body reading can arrive after a slow solve.
        # Invalid articulation in the same payload cannot mint a touch.
        at = time.time()+15
        with patch.object(time,'time',return_value=at):
            self.assertEqual(send(at-10,self.r.step_id)[0],409)
            self.assertEqual(send(at,self.r.step_id-1)[0],409)
            status,body = send(at,self.r.step_id)
            self.assertEqual(status,200)
            self.assertTrue(json.loads(body)['accepted'])
        self.assertEqual(self.r.sensors['body']['capturedAt'],at)
        self.assertNotIn('tactile',self.r.sensors)

    def test_walk_has_distinct_admission_and_native_completion(self):
        self.ch.submit('move',dict(decision=dict(action='walk',target='vanity'),actor='resident'),'actor',1)
        self.ch.sync()
        state = self.r.sample(True)
        self.assertEqual(state['action'],'walk')
        self.r.complete(self.packet())
        self.ch.sync()
        receipt = self.a.command('move')['receipt']
        self.assertEqual(receipt['actionId'],state['actionId'])
        self.assertIsNone(self.a.effect('move'))
        snap = host.unpack(self.a.restore('test',1)['snapshot'])
        self.assertEqual(snap['activeInput'],'move')
        # A long solve is not twelve seconds of unchecked motion.
        with patch.object(time,'time',return_value=time.time()+12):
            next_state = self.r.sample(True)
            self.assertAlmostEqual(next_state['clock']-state['clock'],1/30,places=6)
            self.assertEqual(next_state['actionId'],state['actionId'])
            self.r.complete(self.packet())
            self.assertIsNone(self.a.effect('move'))
        # Follow the actual native trajectory through its remaining samples.
        for _ in range(600):
            if self.r.effects:
                break
            self.r.sample(True)
            self.r.complete(self.packet())
        self.assertIn('move',self.r.effects)
        self.ch.sync()
        proof = self.a.effect('move')
        self.assertEqual(proof['outcome']['id'],receipt['actionId'])
        self.assertEqual(proof['outcome']['action'],'walk')
        self.assertEqual(self.r.effects,{})
        self.assertEqual(self.ch.events[-1]['command'],'move')
