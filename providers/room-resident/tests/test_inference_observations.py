"""Real Room HTTP eyes and consumer subprocess. No model or rental required."""
import base64
import contextlib
import http.client
import io
from PIL import Image
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from execution_authority import ExecutionAuthority
from execution_director import Channel, local
import execution_host as host
import inference_observations as route
import remote_sensenova as remote
import sensenova_manual as manual
import sensenova_provider as decisions


class Consumer(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.provider = remote.RemoteDecisionProvider(root, 'a'*32)
        self.provider.path.mkdir(parents=True)
        self.lease = dict(state='active', id=233, label='existing', deadline=time.time()+100)
        self.connection = dict(ssh_host='owned.example', ssh_port=10022)
        self.receipt = self.provider.path/'vast-lease.json'
        self.receipt.write_text(json.dumps(self.lease))
        (self.provider.path/'session.json').write_text(json.dumps(dict(status='ready', connection=self.connection)))
        self.authority = self.stack.enter_context(ExecutionAuthority(root/'private'))
        world = host.World(root/'seed')
        self.authority.seed(host.seed(world.s, source='same'))
        world.db.close()
        epoch = self.authority.acquire('producer', ttl=45)
        cfg = dict(host_id='producer', key='x'*36, sense_key='z'*36, source='same')
        self.stack.enter_context(patch.object(host.Room, 'launch'))
        self.stack.enter_context(patch.object(host.server, 'owner_page', return_value=b'only this test'))
        url, self.r = self.stack.enter_context(local(cfg, epoch))
        cfg['local_url'] = url
        rental = SimpleNamespace(row=self.lease, receipt=self.receipt, instance=self.connection)
        endpoint = SimpleNamespace(candidate=SimpleNamespace(host=rental), current=lambda: True)
        self.channel = Channel(url, cfg, epoch, self.authority, endpoint)
        self.channel.pulse(40)
        self.channel.call('start', self.authority.restore('producer', epoch)['snapshot'])
        self.r.sample(True)
        im=io.BytesIO();Image.new('RGB',(360,640),'gray').save(im,'JPEG');self.jpeg=im.getvalue()
        im=io.BytesIO();Image.new('RGB',(720,1280),'blue').save(im,'PNG');self.phone_png=im.getvalue()
        self.service = SimpleNamespace(world=self.r.world, eye=b'other', eye_at=time.time(),
            eye_revision=self.r.world.s['roomRevision'])
        self.binding = route.bind(self.service, self.channel, max_age=20)
        self.send_eye()

    def send_eye(self):
        c = http.client.HTTPConnection('127.0.0.1', self.r.port, timeout=3)
        self.addCleanup(c.close)
        c.request('PUT', '/api/eye', self.jpeg, {'Authorization':'Bearer '+self.r.keys['renderer'],
            'X-Material-Freshness':json.dumps(dict(pending=False, bodyClock=self.r.current['clock'])),
            'X-Host-Frame':str(self.r.step_id), 'X-Captured-At':str(time.time()),
            'X-Room-Revision':self.r.world.s['roomRevision']})
        reply = c.getresponse()
        self.assertEqual(reply.status, 200, reply.read())
        self.binding.refresh()

    def view(self):
        image, revision, _, _ = route.eye(self.service, time.time())
        self.assertEqual(revision, self.r.world.s['roomRevision'])
        self.assertIsInstance(image, route.PinnedImage)
        payload, _ = decisions.build_request({}, 'Private observation', 'verify', {'room':image})
        return payload

    def test_same_lease_consumes_exact_image_beside_worker(self):
        self.assertTrue(manual.readiness(self.service)['eyeMatchesRoom'])
        snap = manual.capture(self.service)
        payload, _ = decisions.build_request({}, 'Private observation', 'verify',
                                            {'room':snap['eye'], 'android':self.phone_png})
        image = base64.b64encode(self.jpeg).decode()
        self.assertNotIn(image, json.dumps(payload))
        # Stand in only for SSH and the model. The subprocess runs the exact
        # bridge code and calls the authenticated Room service over loopback.
        def send(ssh, cmd, data, timeout):
            self.assertEqual(ssh, ['session'])
            self.assertNotIn('Private observation', cmd)
            self.assertNotIn(self.r.sense_key, cmd)
            self.assertNotIn(self.r.keys['owner'], data.decode())
            self.assertNotIn(image, data.decode())
            argv = shlex.split(cmd)
            self.assertIn('127.0.0.1:18777/v1/decisions', argv[-1])
            consumer = """import json,sys
payload=json.load(sys.stdin)
print(json.dumps({'answers':{'result':{'noul':1}},'observed':payload}))"""
            return subprocess.check_output([*argv[:argv.index('curl')], sys.executable, '-I', '-c', consumer],
                                           input=data, timeout=5)
        with patch.object(remote, 'local_ssh', return_value=['session']), patch.object(remote, 'send', send):
            result = self.provider.predict(payload)
        observed = result['observed']
        assets = observed['assets']
        views = observed['state']['observedViews']
        self.assertEqual(assets[views['room']], dict(type='image', format='jpeg', data_base64=image))
        self.assertEqual(assets[views['android']], payload['assets'][views['android']])
        self.assertNotIn(self.r.sense_key, json.dumps(observed))
        self.assertNotIn('observation', assets[views['room']])
        self.assertEqual(result['transportMetrics']['observations'],
                         dict(count=1, route='local', externalImageBytes=0, localImageBytes=len(self.jpeg)))
        for receipt in (self.provider.path/'inference-receipts').glob('*.json'):
            self.assertNotIn(self.r.sense_key, receipt.read_text())
            self.assertNotIn(image, receipt.read_text())

    def test_different_consumer_uses_scoped_tunnel_without_private_grant(self):
        image = self.view()
        for target in [None, (self.receipt, dict(self.lease, id=99), self.connection),
                       (self.receipt, self.lease, dict(self.connection, ssh_port=10023)),
                       (self.receipt.with_name('other'), self.lease, self.connection)]:
            resolved, pins, references = route.prepare(image, target)
            self.assertFalse(pins)
            self.assertEqual(len(references), 1)
            actual = next(iter(resolved['assets'].values()))
            self.assertEqual(base64.b64decode(actual['data_base64']), self.jpeg)
            self.assertNotIn(self.r.sense_key, json.dumps(resolved))
        # A caller-supplied JSON object is never treated as a capability.
        untrusted = json.loads(json.dumps(image))
        self.assertEqual(route.prepare(untrusted), (untrusted, {}, []))

    def test_expired_retired_and_changed_identity_never_reach_inference(self):
        payload = self.view()
        with patch.object(self.binding, 'max_age', 0), self.assertRaises(route.ObservationUnavailable):
            route.prepare(payload)
        self.r.sensors['eye']['bodyClock'] += 1
        with self.assertRaises(route.ObservationUnavailable):
            route.prepare(payload)
        route.bind(self.service, None)
        with self.assertRaises(route.ObservationUnavailable):
            route.prepare(payload)
        self.assertEqual(route.eye(self.service, time.time())[0], b'other')

    def test_body_events_match_exact_eye_frame_and_pending_commands_exclude_dispatch(self):
        row = self.binding.meta
        sample = {key:row[key] for key in ('sequence','bodyClock','revision','actionId','pending')}
        body = dict(articulation=dict(status='measured', tactile=dict(status='measured')))
        self.channel.events.append(dict(kind='body', epoch=self.channel.epoch, sample=sample, appearance=body))
        image = route.eye(self.service, time.time())[0]
        self.assertEqual(route.appearance(image), body)
        self.assertEqual(manual.capture(self.service)['telemetry']['appearance'], body)
        for field, wrong in [('bodyClock', -1), ('revision', 'old'), ('actionId', 'other'),
                             ('pending', True), ('sequence', 0)]:
            with self.subTest(field=field), patch.dict(sample, {field:wrong}):
                self.assertIsNone(route.appearance(image))
        with patch.dict(self.service.world.s, executionPending={'id':'in-flight'}):
            self.assertTrue(manual.readiness(self.service)['bodyBusy'])
            with self.assertRaisesRegex(ValueError, 'another action'):
                manual.capture(self.service)

    def test_pending_frame_never_replaced_by_legacy_cached_camera(self):
        self.binding.last_request = time.monotonic()
        self.binding.update(dict(eye=dict(self.binding.meta, pending=True)))
        self.assertIsNone(route.eye(self.service, time.time())[0])


if __name__ == '__main__':
    unittest.main()
