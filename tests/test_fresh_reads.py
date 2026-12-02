import asyncio
import pathlib
import tempfile
import time
import unittest
from unittest.mock import AsyncMock
from collections import Counter
from types import SimpleNamespace
import sys

from biomerte.app import Application, initialize
from biomerte.controller_authority import ControllerAuthority
from biomerte.identity import fingerprint, generate, sign
from biomerte.managed_execution import ManagedExecution
from biomerte.service_daemon import AuthorityDaemon
from biomerte.store import Fault, digest, uid


class FreshReads(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.keys, cls.actors, cls.public = {}, {}, {}
        for who in ('holder', 'other', 'sensor', 'machine'):
            key = str(pathlib.Path(directory.name, who))
            public = generate(key)
            cls.keys[who], cls.actors[who], cls.public[who] = key, fingerprint(public), public

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        identity = initialize(tmp.name, 'fresh-site')
        config = dict(authority_kind='controller', site=identity['site'], authority_id=identity['node'],
                      service_id='controller', operator_actors=[self.actors[k] for k in ('holder','other')],
                      operator_actor_aliases={self.actors[k]:'admin' for k in ('holder','other')})
        self.binding = dict(service_id='controller', boot_epoch='e-2', worker_id='one', worker_incarnation='b',
                            manifest_revision='head', grant_token='private')
        daemon = self.daemon = AuthorityDaemon.__new__(AuthorityDaemon)
        daemon.config, daemon.binding = config, self.binding
        daemon.app = Application(tmp.name, controller_runtime=config)
        for store in daemon.app.stores.values(): self.addCleanup(store.close)
        daemon.authority = ControllerAuthority(daemon.app,config,self.binding)
        daemon.execution = ManagedExecution(daemon)
        self.addAsyncCleanup(daemon.execution.close)
        daemon.execution.active_phase = True
        daemon.require_effect = lambda: {'grant_generation':7}
        daemon.last_generation = 7
        daemon.publish = AsyncMock(side_effect=AssertionError('A read triggered publication'))
        self.store = daemon.app.stores['site']
        for who,actor in self.actors.items():
            if who == 'machine':
                continue
            scopes = ['cap.fenced','provider.claim','provider.poll','provider.read.wait','provider.read.sample'] if who == 'sensor' else []
            self.store.execute(lambda tx:tx.put('peers',actor,dict(id=actor, key=self.public[who], enabled=True, scopes=scopes)))
        self.provider = self.actors['sensor']
        self.offer = dict(provider=self.provider, resource='thermometer', contract='temp:1')
        daemon.app.call('cap.define',dict(name='temp',inputs={},outputs={'value':'int'}), uid())
        self.offer_row=daemon.app.call('cap.offer', dict(self.offer, lease_class='persistent',
                  configuration={'write':False,'fresh_samples':True}), uid())
        self.lease = daemon.authority.call(self.signed('holder','cap.acquire',
              dict(task='mine',resource='thermometer',contract='temp:1')),False)
        daemon.authority.call(self.signed('sensor','cap.fenced',dict(provider=self.provider,
              lease=self.lease['id'],generation=self.lease['generation'])),False)
        self.read_args = dict(lease=self.lease['id'],generation=self.lease['generation'],not_before_ms=1)

    def signed(self, who, operation, args):
        body=dict(site=self.daemon.app.site, realm='site', operation=operation, arguments=args, id=uid())
        return dict(body,auth=dict(actor=self.actors[who],signature=sign(self.keys[who],body)))

    async def call(self, who, operation, args):
        envelope=self.signed(who,operation,args)
        return await self.daemon.dispatch(dict(type='call',id=envelope['id'],binding=self.binding,envelope=envelope))

    async def challenge(self):
        self.reader=asyncio.create_task(self.call('holder','cap.read',self.read_args))
        async def cleanup():
            self.reader.cancel()
            await asyncio.gather(self.reader,return_exceptions=True)
        self.addAsyncCleanup(cleanup)
        async with asyncio.timeout(1):
            while not getattr(getattr(self.daemon,'fresh_samples',None),'requests',{}):
                await asyncio.sleep(.001)
        got=await self.call('sensor','provider.read.wait',self.offer)
        self.assertEqual(got['status'],200,got)
        return got['result']

    def response(self, challenge, **changes):
        args={k:v for k,v in challenge.items() if k != 'issued_at_ms'}
        return dict(dict(args, observed_at_ms=time.time_ns()//1_000_000, source_id='sensor-boot-9:1',result={'value':42}),**changes)

    async def test_signed_current_read_and_replay_protection(self):
        c=await self.challenge()
        args=self.response(c)
        self.assertEqual((await self.call('sensor','provider.read.sample',args))['status'],200)
        report=await self.reader
        self.assertEqual(report['result']['sample']['arguments'],args)
        self.assertEqual(report['result']['sample']['auth']['actor'],self.provider)
        self.assertEqual((await self.call('sensor','provider.read.sample',args))['status'],409)
        self.assertEqual(self.store.execute(lambda tx:tx.rows('actions'),read_only=True),[])
        self.daemon.publish.assert_not_awaited()

    async def test_signed_renew_preserves_inflight_sample_and_restored_fence(self):
        from biomerte.service_daemon import restore_state

        challenge = await self.challenge()
        args = dict(lease=challenge['lease'], generation=challenge['generation'])
        with self.assertRaises(Fault) as foreign:
            self.daemon.authority.call(self.signed('other', 'cap.renew', args), False)
        self.assertEqual(403, foreign.exception.status)
        owner = self.daemon.authority
        self.daemon.config['witness_wait_s'] = .03
        acknowledgement = await self.call('holder', 'cap.renew', args)
        self.assertEqual(202, acknowledgement['status'])
        renewed = acknowledgement['result']
        self.assertEqual(('bound', args['generation']), (renewed['state'], renewed['generation']))
        self.assertEqual(200, (await self.call('sensor', 'provider.read.sample', self.response(challenge)))['status'])
        self.assertEqual(200, (await self.reader)['status'])

        # A replacement controller reads this exact checkpoint through its normal prepare path.
        state = owner.snapshot()
        with tempfile.TemporaryDirectory() as home:
            restore_state(home, self.daemon.app.directory, {'payload': {'state': state}},
                          self.daemon.config, owner.snapshot_chunk)
            standby = Application(home, controller_runtime=self.daemon.config)
            self.addCleanup(standby.stores['site'].close)
            self.addCleanup(standby.stores['local'].close)
            successor = ControllerAuthority(standby, self.daemon.config,
                    dict(self.binding, worker_id='two', worker_incarnation='c', boot_epoch='e-3'))
            recovered = successor.call(self.signed('holder', 'cap.renew', args), False)
            for name in ('id', 'state', 'guard', 'generation', 'read_registration'):
                self.assertEqual(renewed[name], recovered[name])
            successor.call(self.signed('holder', 'cap.release', args), False)
            with self.assertRaises(Fault) as released:
                successor.call(self.signed('holder', 'cap.renew', args), False)
            self.assertEqual(409, released.exception.status)

    async def test_freshness_scope_and_stale_generation(self):
        self.assertEqual((await self.call('other','cap.read',self.read_args))['status'],403)
        self.assertEqual((await self.call('holder','cap.read',dict(self.read_args,generation=7)))['status'],409)
        c=await self.challenge()
        stale=self.response(c, observed_at_ms=c['issued_at_ms']-1)
        self.assertEqual((await self.call('sensor','provider.read.sample',stale))['status'],409)
        self.assertEqual((await self.call('holder','provider.read.sample',self.response(c)))['status'],403)
        self.assertEqual((await self.call('sensor','provider.read.sample',self.response(c,nonce='a'*32)))['status'],409)
        self.assertFalse(self.reader.done())
        self.assertEqual((await self.call('sensor','provider.read.sample',self.response(c)))['status'],200)
        self.assertEqual((await self.reader)['status'],200)

    async def test_receipt_only_reacquire_and_unchanged_offer_do_not_block_signed_sample(self):
        self.daemon.config['witness_wait_s'] = .03
        challenge = await self.challenge()
        again = await self.call('holder', 'cap.acquire', dict(task='mine', resource='thermometer',
                                                               contract='temp:1'))
        self.assertEqual((202, self.lease['generation']), (again['status'], again['result']['generation']))
        item = dict(definition=dict(name='temp', inputs={}, outputs={'value': 'int'}),
                    offer={'contract':'temp:1'}, expected_registration=self.offer_row['registration'])
        published = await self.call('holder','cap.publish', dict(provider=self.provider,
                   resource='thermometer',service='',offers=[item]))
        self.assertEqual(503, published['status'], published)
        self.assertEqual(self.offer_row['registration'], self.store.execute(
                lambda tx: tx.need('offers', self.offer_row['id'])['registration'], read_only=True))
        self.assertEqual((await self.call('sensor','provider.read.sample',self.response(challenge)))['status'],200)
        self.assertEqual((await self.reader)['status'],200)

        # A real change to the same offer still requires a witnessed checkpoint.
        definition = dict(self.offer, lease_class='persistent',
                          configuration={'write':False, 'fresh_samples':True, 'execution_host':'replacement'})
        changed = await self.call('holder','cap.offer',definition)
        self.assertEqual(503, changed['status'], changed)
        blocked = await self.call('holder','cap.read',self.read_args)
        self.assertEqual((503, 'Fresh sensor lease still awaits its durability fence'),
                         (blocked['status'], blocked['error']))

    async def test_acquire_continuation_preserves_owner_clock_and_real_expiry(self):
        from biomerte.api import Context
        from biomerte import providers
        read = self.lease['next_call']
        args = {'lease': self.lease['id'], 'refresh': False}
        self.assertEqual((read['operation'], read['arguments']), ('cap.lease', args))

        def set_clock(tx, at):
            lease = tx.need('leases', args['lease'])
            lease['lease_policy']['reservation_policy']['idle_seconds'] = 30
            tx.put('leases', lease['id'], lease)
            tx.put('_reservation_activity', lease['id'], {'generation': lease['generation'], 'at': at})

        def get_clock():
            return self.store.execute(lambda tx: tx.need('_reservation_activity', args['lease'])['at'],
                                      read_only=True)

        original = time.time()
        self.store.execute(lambda tx: set_clock(tx, original))
        before = self.daemon.execution.sequence
        self.assertEqual(403, (await self.call('other', read['operation'], args))['status'])
        for _ in range(3):
            ready = await self.call('holder', read['operation'], args)
            self.assertEqual((ready['status'], ready['result']['state']), (200, 'bound'))
        self.assertEqual(before, self.daemon.execution.sequence)
        self.assertEqual(original, get_clock())
        c = await self.challenge()
        await self.call('sensor', 'provider.read.sample', self.response(c))
        self.assertEqual(200, (await self.reader)['status'])

        self.store.execute(lambda tx: set_clock(tx, original - 31))
        observation = await self.call('holder', read['operation'], args)
        self.assertEqual((409, 'Read reservation expired'), (observation['status'], observation['error']))
        self.assertEqual(original - 31, get_clock())
        expired = await self.call('holder', 'cap.read', self.read_args)
        self.assertEqual((409, 'Read reservation expired'), (expired['status'], expired['error']))
        def running(tx):
            tx.put('actions', 'active-read', {'id': 'active-read', 'state': 'claimed',
                   'lease': args['lease'], 'generation': self.lease['generation']})
        self.store.execute(running)
        self.assertEqual('bound', (await self.call('holder', read['operation'], args))['result']['state'])
        self.store.execute(lambda tx: tx.drop('actions', 'active-read'))
        self.store.execute(lambda tx: tx.drop('_reservation_activity', args['lease']))
        self.assertEqual('bound', (await self.call('holder', read['operation'], args))['result']['state'])
        self.store.execute(lambda tx: set_clock(tx, original - 31))
        self.store.execute(lambda tx: providers.recover_reservations(tx, Context(self.daemon.app)))
        end = await self.call('holder', read['operation'], args)
        self.assertEqual('released', end['result']['state'])

    async def test_passive_legacy_lease_requires_the_exact_generation_signer(self):
        key = self.lease['id']
        args = dict(lease=key, refresh=False)
        def legacy(tx):
            row = tx.need('leases', key)
            row.pop('authenticated_owner')
            tx.put('leases', key, row)
        self.store.execute(legacy)
        self.assertEqual(200, (await self.call('holder', 'cap.lease', args))['status'])
        self.assertEqual(403, (await self.call('other', 'cap.lease', args))['status'])
        def change_generation(tx):
            row = tx.need('leases', key)
            row['generation'] += 1
            tx.put('leases', key, row)
        self.store.execute(change_generation)
        self.assertEqual(403, (await self.call('holder', 'cap.lease', args))['status'])

    async def test_same_generation_idle_clock_refresh_still_requires_its_witness(self):
        self.daemon.config['witness_wait_s'] = .03
        def enable_expiry(tx):
            lease = tx.need('leases', self.lease['id'])
            lease['lease_policy']['reservation_policy']['idle_seconds'] = 30
            tx.put('leases', lease['id'], lease)
            tx.put('_reservation_activity', lease['id'],
                   {'generation': lease['generation'], 'at':time.time() - 1})
        self.store.execute(enable_expiry)
        refreshed = await self.call('holder', 'cap.lease', {'lease':self.lease['id']})
        self.assertEqual('bound', refreshed['result']['state'])
        blocked = await self.call('holder', 'cap.read', self.read_args)
        self.assertEqual((503, 'Fresh sensor lease still awaits its durability fence'),
                         (blocked['status'], blocked['error']))

    async def test_removing_a_coordination_or_ownership_fence_requires_a_witness(self):
        self.daemon.config['witness_wait_s'] = .03
        lease = self.lease['id']
        fences = [
            ('_session_scope', digest(['leases', lease]), {'session':'offline'}),
            ('_ownership_pending', 'active', {'phase':'frozen', 'scope':[['leases', lease]], 'aliases':[]}),
            ('_ownership_current', 'moved', {'owner':'away', 'local':'here', 'aliases':[lease]}),
        ]
        for kind, key, row in fences:
            with self.subTest(kind=kind):
                def install(tx):
                    tx.ownership_control = True
                    tx.put(kind, key, row)
                self.store.execute(install)
                self.assertEqual(409, (await self.call('holder', 'cap.read', self.read_args))['status'])
                def remove(tx):
                    tx.ownership_control = True
                    tx.drop(kind, key)
                await self.daemon.execution.write(None, lambda: self.store.execute(remove))
                blocked = await self.call('holder', 'cap.read', self.read_args)
                self.assertEqual((503, 'Fresh sensor lease still awaits its durability fence'),
                                 (blocked['status'], blocked['error']))
                self.daemon.execution.published = self.daemon.execution.sequence

    async def test_subscribers_cutoff_rechecked_against_same_valid_sample(self):
        c=await self.challenge()
        sampled = self.response(c)
        while time.time_ns()//1_000_000 <= sampled['observed_at_ms']:
            await asyncio.sleep(.001)
        later=asyncio.create_task(self.call('holder','cap.read',dict(self.read_args,not_before_ms=time.time_ns()//1_000_000)))
        async with asyncio.timeout(1):
            while self.daemon.fresh_samples.requests[(c['lease'],c['generation'])]['subscribers'] < 2:
                await asyncio.sleep(.001)
        self.assertEqual((await self.call('sensor','provider.read.sample',sampled))['status'],200)
        self.assertEqual((await self.reader)['status'],200)
        self.assertEqual((await later)['status'],409)

    async def test_pending_sibling_lease_does_not_delay_bound_sensor_but_its_own_new_generation_waits(self):
        self.daemon.config['witness_wait_s'] = .03
        app = self.daemon.app
        app.call('cap.define', dict(name='display', inputs={}, outputs={}), uid())
        app.call('cap.offer', dict(self.offer, contract='display:1', capacity=2, lease_class='persistent'), uid())
        sibling = await self.call('other', 'cap.acquire', dict(task='separate-slot',
                                  resource=self.offer['resource'], contract='display:1'))
        self.assertEqual(sibling['status'], 202)
        self.assertNotEqual(sibling['result']['guard'], self.lease['guard'])
        challenge = await self.challenge()
        self.assertEqual((await self.call('sensor','provider.read.sample',self.response(challenge)))['status'],200)
        self.assertEqual((await self.reader)['status'],200)

        # A re-registration changes the authorization being installed; an ordinary reader heartbeat does not.
        app.call('cap.offer', dict(self.offer, lease_class='persistent',
                 configuration={'write':False,'fresh_samples':True,'execution_host':'replacement'}), uid())
        renewal = await self.call('holder', 'cap.renew', dict(lease=self.lease['id'], generation=self.lease['generation']))
        self.assertEqual(renewal['status'], 202, renewal)
        generation = renewal['result']['generation']
        await self.call('sensor', 'cap.fenced', dict(provider=self.provider,lease=self.lease['id'],generation=generation))
        self.assertEqual((await self.call('holder','cap.read',self.read_args))['status'],409)
        current = await self.call('holder','cap.read',dict(self.read_args,generation=generation))
        self.assertEqual((current['status'],current['error']), (503, 'Fresh sensor lease still awaits its durability fence'))

    async def test_machine_enrollment_during_challenge_must_be_witnessed_before_sample_disclosure(self):
        self.daemon.config['witness_wait_s'] = .03
        challenge = await self.challenge()
        binding = await self.call('holder', 'peer.bind_provider_key', dict(public_key=self.public['machine'],
                                  provider=self.provider,resources=['thermometer'],contracts=['temp:1']))
        self.assertEqual(binding['status'], 200, binding)
        accepted = await self.call('machine', 'provider.read.sample', self.response(challenge))
        self.assertEqual(accepted['status'], 200, accepted)
        reader = await self.reader
        self.assertEqual((reader['status'],reader['error']), (503, 'Fresh sensor lease still awaits its durability fence'))

    async def test_revoke_caller_while_sensor_is_observing(self):
        c=await self.challenge()
        who=self.actors['holder']
        self.store.execute(lambda tx:tx.put('peers',who,dict(tx.need('peers',who),enabled=False)))
        self.assertEqual((await self.call('sensor','provider.read.sample',self.response(c)))['status'],200)
        self.assertEqual((await self.reader)['status'],403)

    async def test_grant_expiry_and_lease_release_block_inflight_sample(self):
        c=await self.challenge()
        self.daemon.require_effect=lambda: (_ for _ in ()).throw(Fault('Service placement grant_expired',503))
        self.assertEqual((await self.call('sensor','provider.read.sample',self.response(c)))['status'],503)
        self.daemon.require_effect=lambda: {'grant_generation':7}
        self.daemon.authority.call(self.signed('holder','cap.release',dict(lease=c['lease'],generation=c['generation'])),False)
        self.assertEqual((await self.call('sensor','provider.read.sample',self.response(c)))['status'],409)

    async def test_effectful_untrusted_and_protected_offers(self):
        for config in ({}, {'write':True,'fresh_samples':True}, {'write':False,'fresh_samples':False},
                       {'write':False,'effect_class':'actuate','fresh_samples':True}):
            self.store.execute(lambda tx:tx.put('offers',self.offer_row['id'],dict(self.offer_row,configuration=config)))
            self.assertEqual((await self.call('holder','cap.read',self.read_args))['status'],409)
        self.store.execute(lambda tx:tx.put('offers',self.offer_row['id'],self.offer_row))
        self.daemon.app.call('authorization.protect',dict(resource='thermometer',contract='temp:1'),uid())
        self.assertEqual((await self.call('holder','cap.read',self.read_args))['status'],403)

    async def test_machine_key_scope_and_revocation(self):
        self.daemon.app.call('peer.bind_provider_key',dict(public_key=self.public['machine'],
                            provider=self.provider,resources=['thermometer'],contracts=['temp:1']),uid())
        self.assertEqual((await self.call('machine','provider.read.wait',dict(self.offer,resource='other')))['status'],403)
        c=await self.challenge()
        self.daemon.app.call('peer.revoke_provider_key',dict(actor=self.actors['machine']),uid())
        self.assertEqual((await self.call('machine','provider.read.sample',self.response(c)))['status'],403)
        self.assertEqual((await self.call('sensor','provider.read.sample',self.response(c)))['status'],200)
        self.assertEqual((await self.reader)['status'],200)

    async def test_audited_fallback_rechecks_effect_class_after_queuing(self):
        self.store.execute(lambda tx:tx.put('offers',self.offer_row['id'],
            dict(self.offer_row,configuration={'write':False})))
        invalid = await self.call('holder','cap.read',dict(self.read_args, not_before_ms=time.time_ns()//1_000_000+100000))
        self.assertEqual(invalid['status'],400)
        args=dict(lease=self.lease['id'],generation=self.lease['generation'],inputs={},operation='audited',
                  release_after_result=False,require_read_only=True)
        queued=self.daemon.authority.call(self.signed('holder','cap.invoke',args),False)
        self.assertEqual(queued['state'],'queued')
        self.store.execute(lambda tx:tx.put('offers',self.offer_row['id'],dict(self.offer_row,configuration={'write':True})))
        with self.assertRaisesRegex(Fault,'changed its effect class'):
            self.daemon.authority.call(self.signed('sensor','provider.claim',dict(provider=self.provider,
                              operation='audited',generation=self.lease['generation'])),False)

    async def test_parameterized_read_uses_the_immutable_contract_and_current_lease(self):
        app = self.daemon.app
        app.call('cap.define', dict(name='frames', inputs={'frame_id': 'str?'}, outputs={}), uid())
        app.call('cap.offer', dict(provider=self.provider, resource='camera', contract='frames:1',
                                   configuration={'write': False}), uid())
        def signed(who, method, **args):
            return self.daemon.authority.call(self.signed(who, method, args), False)
        lease = signed('holder', 'cap.acquire', task='frame-reader', resource='camera', contract='frames:1')
        generation = lease['generation']
        signed('sensor', 'cap.fenced', provider=self.provider, lease=lease['id'], generation=generation)
        held = signed('holder', 'cap.lease', lease=lease['id'])
        self.assertEqual((held['state'], held['generation']), ('bound', generation))
        args = dict(lease=lease['id'], generation=generation, inputs={'frame_id': 'rear-7'},
                    operation='specific-frame', require_read_only=True)
        for invalid in ({'camera': 'x'}, {'frame_id': 12}):
            with self.assertRaises(Fault):
                signed('holder', 'cap.invoke', **dict(args, inputs=invalid))
        with self.assertRaises(Fault):
            signed('other', 'cap.invoke', **args)
        with self.assertRaises(Fault):
            signed('holder', 'cap.invoke', **dict(args, generation=generation + 1))
        action = signed('holder', 'cap.invoke', **args)
        self.assertEqual(action['inputs'], {'frame_id': 'rear-7'})
        self.assertTrue(action['require_read_only'])

    async def test_lost_private_handout_can_be_relayed_once_on_demand(self):
        from biomerte.fresh_reads import RELAY_REDELIVERY_S
        c = await self.challenge()
        # Simulate an unacknowledged handout across a broken connection.
        pending = self.daemon.fresh_samples.requests[(c['lease'],c['generation'])]
        self.assertFalse(self.daemon.fresh_samples.hints(self.provider))
        pending['sent_at'] -= RELAY_REDELIVERY_S
        poll = await self.call('sensor','provider.poll',{'provider':self.provider})
        self.assertEqual(len(poll['result']['fresh_sample_work']),1)
        duplicate = await self.call('sensor','provider.read.wait',self.offer)
        self.assertEqual(duplicate['result'],c)
        self.assertFalse(self.daemon.fresh_samples.hints(self.provider))
        self.assertEqual((await self.call('sensor','provider.read.wait',self.offer))['result'],{})
        self.assertEqual((await self.call('sensor','provider.read.sample',self.response(c)))['status'],200)
        self.assertEqual((await self.reader)['status'],200)

    async def test_cloud_fetch_never_holds_idle_slot(self):
        for _ in range(3):
            reply=await asyncio.wait_for(self.call('sensor','provider.read.wait',self.offer),.3)
            self.assertEqual(reply['result'],{})
            self.assertEqual(self.daemon.fresh_samples.waiting,{})

    async def test_unavailable_lan_relays_only_on_existing_poll_demand(self):
        sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1] / 'providers/robot-vision'))
        self.addCleanup(sys.path.pop,0)
        from fresh_provider import ProviderSamples
        loop=asyncio.get_running_loop()
        cloud=Counter()
        def relay(url, envelope):
            self.assertEqual(url, 'https://gateway.test/v1/call')
            cloud[envelope['operation']] += 1
            call = self.daemon.dispatch(dict(type='call', id=envelope['id'], binding=self.binding, envelope=envelope))
            response = asyncio.run_coroutine_threadsafe(call,loop).result(2)
            if response['status'] != 200:
                raise ValueError(response['error'])
            return {'result': response['result']}
        remote = SimpleNamespace(node=self.provider, gateway=SimpleNamespace(
            request=relay, ORIGIN='https://gateway.test',
            machine_identity=lambda _: (self.daemon.app.site,self.provider,self.keys['sensor'])))
        # The production vision adapter only executes its two supported physical projections.
        contract='robot.vision.status:1'
        self.daemon.app.call('cap.define',dict(name='robot.vision.status',inputs={},outputs={'result':'obj'}),uid())
        new_scope=dict(provider=self.provider,resource='camera',contract=contract)
        self.daemon.app.call('cap.offer',dict(new_scope,lease_class='persistent',
                                         configuration={'write':False,'fresh_samples':True}),uid())
        lease=self.daemon.authority.call(self.signed('holder','cap.acquire',dict(task='camera',
                                        resource='camera',contract=contract)),False)
        self.daemon.authority.call(self.signed('sensor','cap.fenced',dict(provider=self.provider,
                                  lease=lease['id'],generation=lease['generation'])),False)
        def measure(operation, args):
            earlier=time.monotonic()
            return {'snapshot':{'frame':{'capture_host_monotonic_interval_s':[earlier,earlier],
                    'frame_id':'camera:1','sensor_packet':{'boot_id':'boot','receiver_id':'camera','capture_monotonic_us':1}}}}
        responder=ProviderSamples(remote, SimpleNamespace(query=measure),'camera',(contract,))
        self.addCleanup(responder.stop)
        dead={'url':'https://127.0.0.1:1/v1/sensor','cert_sha256':'ab'*32}
        responder.update({'fresh_sensor_lan':dead})
        await asyncio.sleep(.1)
        self.assertEqual(cloud,{})
        waiter=asyncio.create_task(self.call('holder','cap.read',dict(
            lease=lease['id'],generation=lease['generation'],not_before_ms=1)))
        async with asyncio.timeout(1):
            while not getattr(getattr(self.daemon,'fresh_samples',None),'requests',{}):
                await asyncio.sleep(.001)
        poll=await self.call('sensor','provider.poll',{'provider':self.provider})
        self.assertEqual(poll['status'],200,poll)
        self.assertEqual(len(poll['result']['fresh_sample_work']),1)
        responder.update(dict(poll['result'],fresh_sensor_lan=dead))
        report=await asyncio.wait_for(waiter,2)
        self.assertEqual(report['status'],200,report)
        responder.update(dict(poll['result'],fresh_sensor_lan=dead))
        await asyncio.sleep(.1)
        self.assertEqual(cloud,{'provider.read.wait':1,'provider.read.sample':1})
        self.assertFalse(self.daemon.fresh_samples.waiting)


class SourceFreshness(unittest.TestCase):
    def test_old_camera_interval_keeps_its_original_timestamp(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'providers/robot-vision'))
        self.addCleanup(sys.path.pop, 0)
        from fresh_observation import camera
        frame = {'frame_id': 'boot:1', 'capture_host_monotonic_interval_s': [21, 22],
                 'sensor_packet': {'capture_monotonic_us': 1, 'receiver_id': 'cam', 'boot_id': 'boot'}}
        observation = camera({'frame': frame}, queried_at=30, received=31)
        self.assertEqual(observation[:2], (21, 'cam:boot:1'))
        self.assertIsNone(camera({'frame': dict(frame, capture_host_monotonic_interval_s=[29, 32])},
                                 queried_at=30, received=31))

    def test_attitude_uses_report_age_and_requires_a_valid_measurement(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'providers/robot-vision'))
        self.addCleanup(sys.path.pop, 0)
        from fresh_observation import attitude
        data = {'receiver_id': 'imu', 'boot_id': 'boot', 'observed_monotonic_us': 12,
                'quaternion_wxyz': [1, 0, 0, 0]}
        report = {'effective_age_ms': 92, 'valid': True, 'data': data}
        sample = {'fresh': True, 'sensors': {'attitude': report}}
        when, identity, result = attitude(sample, queried_at=10, received=10.150)
        self.assertEqual(identity, 'imu:boot:12')
        self.assertAlmostEqual(when, 9.908)
        self.assertIsNone(attitude(dict(sample, fresh=False), 10, 10.150))
        report['valid'] = False
        self.assertIsNone(attitude(sample, 10, 10.150))
