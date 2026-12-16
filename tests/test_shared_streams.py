"""Generic sharing qualification using an arbitrary capability and lane."""
import asyncio, json, unittest
from tests.test_stream_grants import StreamGrants
from tests.test_stream_wire_integration import StreamWire, connect
from biomerte.store import Fault
from biomerte.stream_router import decode, frame

class SharedGrants(StreamGrants):
    def test_observation_subscribers_share_one_read_slot_while_command_guard_binds(self):
        self.call('cap.offer', provider='test', contract='sample:1', resource='slot', capacity=2,
                  configuration={'guard_layout':'reader_slots', 'stream_only':True, 'lease_class':'persistent',
                                 'stream':{'enabled':True, 'direction':'provider_to_server', 'lanes':['vision']}})
        self.call('cap.define', name='control', inputs={}, outputs={})
        self.call('cap.offer', provider='test', contract='control:1', resource='slot')
        anchor, child = self.acquire('gui'), self.acquire('observer')
        self.assertEqual((anchor['guard'], child['guard']), ('!slot:slot:1', '!slot:slot:1'))
        self.assertEqual((child['shared_parent'], child['generation']), (anchor['id'],anchor['generation']))
        self.assertEqual('slot', self.call('cap.acquire', task='writer', contract='control:1')['guard'])
        owners = self.call('cap.resource.status', resource='slot')['owners']
        self.assertEqual(anchor['id'], next(o for o in owners if o['lease'] == child['id'])['shared_parent'])
        self.call('cap.fenced', provider='test', lease=anchor['id'], generation=anchor['generation'])
        self.call('cap.offer', provider='test', contract='sample:1', resource='slot',
                  configuration={'stream_only':True, 'lease_class':'persistent',
                                 'stream':{'enabled':True, 'direction':'server_to_provider', 'lanes':['control']}})
        with self.assertRaisesRegex(Fault, 'command guard'):
            self.call('stream.open', lease=child['id'])

    def test_guard_layout_upgrade_preserves_renewing_stream_and_rebinds_with_deployment(self):
        from biomerte.identity import fingerprint, generate, sign
        from biomerte.store import uid
        from pathlib import Path

        key = str(Path(self.tmp.name) / 'guard-provider.key')
        public = generate(key)
        provider = fingerprint(public)
        name, resource = 'robot.vision.stream:1', 'slot'
        self.call('peer.trust', label='publisher', public_key=public,
                  scopes=['cap.offer', 'cap.fenced', 'offer:' + name, 'resource:' + resource])

        def signed(operation, **args):
            rid = uid()
            envelope = dict(site=self.app.site, realm='site', operation=operation, arguments=args, id=rid)
            return self.app.call(operation, args, rid, auth=dict(actor=provider, signature=sign(key, envelope)))

        config = dict(lease_class='persistent', stream_only=True,
                      stream={'enabled':True, 'direction':'provider_to_server', 'lanes':['vision', 'map']})
        registration = dict(provider=provider, contract=name, resource=resource)
        self.call('cap.define', name='robot.vision.stream', inputs={}, outputs={})
        initial = signed('cap.offer', **registration, capacity=4, configuration=config)
        def acquire(task):
            return self.call('cap.acquire', task=task, contract=name, resource=resource)

        root, member = acquire('gui'), acquire('viewer')
        signed('cap.fenced', provider=provider, lease=root['id'], generation=root['generation'])
        grant = self.call('stream.open', lease=root['id'], ttl_seconds=60)
        upgraded = dict(config, guard_layout='reader_slots')
        with self.assertRaisesRegex(Fault, 'cap.redeploy.begin') as conflict:
            signed('cap.offer', **registration, capacity=5, configuration=upgraded)
        self.assertEqual(409, conflict.exception.status)
        offer, = self.call('cap.discover', contract=name)['offers']
        self.assertEqual((initial['registration'], 4), (offer['registration'], offer['capacity']))
        for _ in range(4):
            self.now += 55
            self.assertEqual(grant['id'], self.call('stream.open', lease=root['id'], renew=True, ttl_seconds=60)['id'])
        self.assertEqual('bound', acquire('later-viewer')['state'])

        hold = self.call('cap.redeploy.begin', id='new-layout', resource=resource,
                         reason='upgrade reader guards', expected_version='new')
        self.assertTrue(hold['ready_to_deploy'])
        signed('cap.offer', **registration, capacity=5, configuration=upgraded)
        self.call('cap.redeploy.complete', id=hold['id'], generation=hold['generation'],
                  evidence={'resources': {resource: {'healthy': True, 'version': 'new'}}})
        renewed = self.call('cap.lease', lease=root['id'])
        self.assertEqual('!slot:slot:1', renewed['guard'])
        self.assertGreater(renewed['generation'], root['generation'])
        signed('cap.fenced', provider=provider, lease=renewed['id'], generation=renewed['generation'])
        self.assertEqual(grant['id'], self.call('stream.open', lease=member['id'])['id'])
        next_member = acquire('post-upgrade-viewer')
        self.assertEqual((root['id'], renewed['generation'], 'bound'),
                         (next_member['shared_parent'], next_member['generation'], next_member['state']))

    def test_observation_subscriber_extends_grant_using_its_own_lease(self):
        self.offer('persistent', stream_only=True, stream={'enabled': True,
                   'direction': 'provider_to_server', 'lanes': ['vision', 'map']})
        anchor = self.acquire('gui')
        self.call('cap.fenced', provider='test', lease=anchor['id'], generation=anchor['generation'])
        original = self.call('stream.open', lease=anchor['id'], ttl_seconds=60)
        reader = self.acquire('observer')
        self.now += 25
        renewed = self.call('stream.open', lease=reader['id'], renew=True, ttl_seconds=60)
        for name in ('id', 'epoch', 'lease', 'generation'):
            self.assertEqual(original[name], renewed[name])
        self.assertEqual(original['expires_at'] + 25, renewed['expires_at'])
        self.assertEqual(anchor['generation'], self.call('cap.lease', lease=reader['id'])['generation'])
        self.call('cap.release', lease=reader['id'])
        with self.assertRaises(Fault):
            self.call('stream.open', lease=reader['id'], renew=True, ttl_seconds=60)
        self.assertEqual(original['id'], self.call('stream.inspect', session=original['id'])['id'])

    def test_subscription_readiness_and_notification_follow_only_the_physical_fence(self):
        from unittest.mock import patch
        self.offer('persistent', stream={'enabled':True, 'lanes':['vision']})
        root = self.acquire('first')
        with patch('biomerte.api.send_operational') as send:
            child = self.call('cap.acquire', task='second', contract='sample:1', resource='slot', reply_to='test')
            self.assertEqual('fencing', child['state'])
            self.assertEqual('fencing', self.acquire('second')['state'])
            self.assertEqual('fencing', self.call('cap.lease', lease=child['id'])['state'])
            send.assert_not_called()
            self.assertEqual([root['id']], [lease['id'] for lease in self.call('provider.poll', provider='test')['fences']])
            self.call('cap.fenced', provider='test', lease=root['id'], generation=root['generation'])
            self.call('cap.fenced', provider='test', lease=root['id'], generation=root['generation'])
            send.assert_called_once()
        self.assertEqual('bound', self.call('cap.lease', lease=child['id'])['state'])
        self.assertEqual(root['id'], self.call('stream.open', lease=child['id'])['lease'])
        self.call('cap.release', lease=child['id'])
        self.assertEqual('released', self.call('cap.lease', lease=child['id'])['state'])
        self.assertEqual('bound', self.call('cap.lease', lease=root['id'])['state'])

    def start_shared(self):
        self.offer('persistent',stream={'enabled':True,'lanes':['arbitrary.events'],
                                       'direction':'bidirectional'})
        first=self.acquire('first')
        self.call('cap.fenced',provider='test',lease=first['id'],generation=first['generation'])
        stream=self.call('stream.open',lease=first['id'])
        second=self.acquire('second')
        return first,second,stream

    def test_one_reservation_two_independent_subscriptions(self):
        first,second,stream=self.start_shared()
        self.assertEqual('bound',second['state'])
        self.assertEqual(first['id'],second['shared_parent'])
        self.assertEqual(first['generation'],second['generation'])
        shared=self.call('stream.open',lease=second['id'])
        self.assertEqual(stream['id'],shared['id'])
        self.assertEqual(stream['epoch'],shared['epoch'])
        self.call('cap.release',lease=first['id'])
        self.assertEqual('open',self.call('stream.inspect',session=stream['id'])['state'])
        self.assertEqual([second['id']],self.call('stream.inspect',session=stream['id'])['consumers'])
        self.call('cap.release',lease=second['id'])
        with self.assertRaises(Exception):
            self.call('stream.inspect',session=stream['id'])

    def test_dashboard_reconnect_stays_bound_to_its_own_shared_subscription(self):
        from biomerte.stream_router import credential
        from tests.test_owner_stream_renewal import Rover, portable_rover

        first, dashboard, stream = self.start_shared()
        self.assertEqual(first['owner'], dashboard['owner'])
        shared = self.call('stream.open', lease=dashboard['id'])
        signed_consumers = []

        class Remote:
            def __init__(self, call):
                self.invoke = call

            def call(self, operation, arguments):
                return self.invoke(operation, **arguments)

        for implementation in (Rover, portable_rover.Rover):
            owner = implementation(Remote(self.call), {})
            async def receive(descriptor, lane):
                signed = credential(descriptor['attachment_credential'], {self.app.node: 'a' * 64})
                signed_consumers.append(signed['consumer'])
                owner.closed = True
            owner.lane = receive
            asyncio.run(owner.maintain_lane(dict(shared, subscription_lease=dashboard['id']), 'arbitrary.events'))

        self.call('cap.release', lease=first['id'])
        live_consumers = self.call('stream.inspect', session=stream['id'])['consumers']
        self.assertEqual([dashboard['id']], live_consumers)
        self.assertEqual([dashboard['id'], dashboard['id']], signed_consumers)

    def test_discovery_publishes_generic_shared_stream_path(self):
        self.start_shared()
        discovered=self.call('cap.discover',contract='sample:1')['offers'][0]['usage']
        self.assertEqual('simultaneous_consumers_same_endpoint',discovered['sharing'])
        operations=[c['operation'] for c in discovered['calls']]
        self.assertIn('stream.open',operations)
        self.assertNotIn('cap.invoke',operations)

    def test_subscriber_release_does_not_release_original(self):
        first,second,stream=self.start_shared()
        self.call('cap.release',lease=second['id'])
        self.assertEqual('bound',self.call('cap.lease',lease=first['id'])['state'])
        self.assertEqual([first['id']],self.call('stream.inspect',session=stream['id'])['consumers'])

    def test_recovery_does_not_treat_subscriber_as_fence_holder(self):
        first,second,stream=self.start_shared()
        self.app.tick('site')
        self.assertEqual('bound',self.call('cap.lease',lease=second['id'])['state'])
        self.assertEqual('open',self.call('stream.inspect',session=stream['id'])['state'])

    def test_close_one_subscription_keeps_other_endpoint_open(self):
        first,second,stream=self.start_shared()
        self.call('stream.close',session=stream['id'],lease=second['id'])
        self.assertEqual('open',self.call('stream.inspect',session=stream['id'])['state'])
        self.assertEqual('bound',self.call('cap.lease',lease=first['id'])['state'])
        self.assertEqual('released',self.call('cap.lease',lease=second['id'])['state'])

    def test_independent_identity_attaches_only_with_owned_subscription(self):
        from types import SimpleNamespace
        from biomerte import streams
        first,second,stream=self.start_shared()
        def check(tx):
            lease=tx.need('leases',second['id']);lease['owner']='independent-client'
            tx.put('leases',lease['id'],lease)
            ctx=SimpleNamespace(app=self.app,permissions=[],actor='independent-client',scope='site')
            attached=streams.attach(tx,ctx,stream['id'],'server',second['id'])
            self.assertTrue(attached['attachment_credential'])
            from biomerte.store import Fault
            resumed=streams.resume(tx,ctx,second['task'],second['contract'],second['requested_resource'])
            self.assertEqual(stream['id'],resumed['id'])
            self.assertEqual(second['id'],resumed['subscription_lease'])
            self.assertTrue(resumed['attachment_credential'])
            with self.assertRaises(Fault) as denied:
                streams.resume(tx,ctx,first['task'],first['contract'],first['requested_resource'])
            self.assertEqual(denied.exception.status,403)
            with self.assertRaises(Fault) as missing:
                streams.resume(tx,ctx,'missing-task',second['contract'],second['requested_resource'])
            self.assertEqual(missing.exception.status,404)
            with self.assertRaises(Exception):
                streams.attach(tx,ctx,stream['id'],'server',first['id'])
            ctx.actor='unsubscribed-client'
            with self.assertRaises(Exception):
                streams.attach(tx,ctx,stream['id'],'server')
        self.app.stores['site'].execute(check)


    def test_refenced_persistent_lease_replaces_obsolete_grant(self):
        first, second, prior = self.start_shared()
        def refence(tx):
            anchor = tx.need('leases', first['id'])
            guard = tx.need('guards', anchor['guard'])
            anchor['generation'] += 1
            guard['generation'] = anchor['generation']
            tx.put('leases', anchor['id'], anchor)
            tx.put('guards', anchor['guard'], guard)
        self.app.stores['site'].execute(refence)
        current = self.call('stream.open', lease=second['id'])
        self.assertNotEqual(prior['id'], current['id'])
        self.assertNotEqual(prior['epoch'], current['epoch'])
        self.assertEqual(first['generation'] + 1, current['generation'])
        self.assertEqual(current['id'], self.call('stream.open', lease=first['id'])['id'])
        self.assertCountEqual([first['id'], second['id']], current['consumers'])
        with self.assertRaises(Exception):
            self.call('stream.attach', session=prior['id'], role='provider')
        self.assertEqual([current['id']], [s['id'] for s in self.call('stream.list')])

    def test_expired_grant_reopens_without_releasing_subscriptions(self):
        first, second, prior = self.start_shared()
        self.now += 3601
        current = self.call('stream.open', lease=second['id'])
        self.assertNotEqual(prior['id'], current['id'])
        self.assertEqual(first['generation'], current['generation'])
        self.assertCountEqual([first['id'], second['id']], current['consumers'])

    def test_stale_reservation_cannot_mint_fresh_grant(self):
        first, second, prior = self.start_shared()
        def supersede(tx):
            anchor = tx.need('leases', first['id'])
            guard = tx.need('guards', anchor['guard'])
            guard['generation'] += 1
            tx.put('guards', anchor['guard'], guard)
        self.app.stores['site'].execute(supersede)
        with self.assertRaises(Exception):
            self.call('stream.open', lease=second['id'])


@unittest.skipIf(connect is None,'websockets transport unavailable')
class SharedWire(StreamWire):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.grant['lanes'].append('arbitrary.events')
        self.grant['delivery']='ordered'
        self.grant['limits']['buffer_depth']=8

    def message(self,sequence,**extra):
        return json.dumps(dict(authority=self.grant['authority'],generation=3,
                               epoch=self.grant['epoch'],sequence=sequence,**extra))

    async def test_two_consumers_same_endpoint_receive_binary_and_survive_disconnect(self):
        provider=await self.attach('provider','arbitrary.events')
        one=await self.attach('server','arbitrary.events')
        two=await self.attach('server','arbitrary.events')
        await asyncio.sleep(.02)
        original=frame(json.loads(self.message(1)),b'generic-payload')
        await provider.send(original)
        for client in (one,two):
            meta,payload=decode(await asyncio.wait_for(client.recv(),2),4096)
            self.assertEqual(b'generic-payload',payload)
        self.assertIsNone(one.close_code)
        self.assertIsNone(two.close_code)
        await one.close()
        await provider.send(self.message(2,value='still-open'))
        self.assertEqual('still-open',json.loads(await asyncio.wait_for(two.recv(),2))['value'])
        await two.close();await provider.close()

    async def test_independent_producers_start_at_same_sequence(self):
        provider=await self.attach('provider','arbitrary.events')
        one=await self.attach('server','arbitrary.events')
        two=await self.attach('server','arbitrary.events')
        await asyncio.sleep(.02)
        await one.send(self.message(1,value='one'))
        first=json.loads(await asyncio.wait_for(provider.recv(),2))
        await two.send(self.message(1,value='two'))
        second=json.loads(await asyncio.wait_for(provider.recv(),2))
        self.assertEqual(['one','two'],[first['value'],second['value']])
        self.assertGreater(second['sequence'],first['sequence'])
        self.assertEqual(1,second['source_sequence'])
        self.assertNotEqual(first['source_attachment'],second['source_attachment'])
        self.assertIsNone(one.close_code)
        await one.close();await two.close();await provider.close()


    async def test_release_revokes_only_its_connections(self):
        self.grant['consumers']=['first','second']
        provider=await self.attach('provider','arbitrary.events')
        self.grant['consumer']='first'
        one=await self.attach('server','arbitrary.events')
        self.grant['consumer']='second'
        two=await self.attach('server','arbitrary.events')
        await asyncio.sleep(.02)
        self.grant['consumers']=['second']
        await asyncio.wait_for(one.wait_closed(),3)
        self.assertIsNone(two.close_code)
        await provider.send(self.message(1,value='survivor'))
        self.assertEqual('survivor',json.loads(await asyncio.wait_for(two.recv(),2))['value'])
        await two.close();await provider.close()
