"""Disposable two-helper managed runtime. Every network listener binds loopback."""
import asyncio
import json
import pathlib
import tempfile
import time
import uuid
from collections import Counter

from aiohttp import ClientSession, TCPConnector, web

from biomerte.checkpoint_chunks import STATE_FORMAT
from biomerte.service_checkpoint import ADAPTER_PROTOCOL
from biomerte.service_daemon import CheckpointHelper
from tests.test_service_daemon import DaemonIntegration, Clock, SECRET

SERVICE = 'load-controller'
ALIASES = ['1' * 64, '2' * 64]


class Replica(DaemonIntegration):
    """Reuse the release integration test's real TLS, grant and authority bootstrap."""

    async def setup_cluster(self, use_lan=False):
        self.directory = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.directory.name)
        self.tasks, self.runners, self.gateway_objects = [], [], []
        self.helpers, self.configs, self.helper_tasks = {}, {}, {}
        self.daemons, self.authority_tasks, self.closed_apps = {}, {}, set()
        self.client = ClientSession(connector=TCPConnector(ssl=self.cert_context()))
        self.clock = Clock()
        self.stall_until = 0
        self.paths = Counter()
        self.lan_paths = Counter()
        self.lan_runners = {}
        self.delayed_messages = 0
        self.stalled_requests = 0
        self.slow_pi = False
        self.measuring = False
        self.spec = dict(id=SERVICE, images={'linux/arm64': 'sha256:' + 'a' * 64},
                         effect_policy='externally_fenced', state_policy='externally_managed',
                         activation=dict(protocol=ADAPTER_PROTOCOL, binding=SERVICE),
                         authority=dict(kind='controller', id=self.identity['node'], resources=[],
                                        providers=[], controller_aliases=ALIASES),
                         lease_ttl_s=30, worker_ttl_s=60, startup_grace_s=30,
                         preferred_workers=['mac', 'pi'])
        self.spec['revision'] = self.coordinator_module.manifest_revision(self.spec)
        self.coordinator = self.coordinator_module.Coordinator(
            SECRET, max_lease_ttl_s=30, clock=self.clock, reserved_authorities=ALIASES)
        self.workers = self.workers_module.CheckpointWorkers(self.coordinator, timeout=15)
        self.services = self.authorities_module.ServiceAuthorities(self.coordinator, SECRET, rpc_timeout=20)
        self.gateway_objects.extend((self.services, self.workers))

        @web.middleware
        async def gateway_delay(request, handler):
            if self.measuring:
                path = request.path.replace(self.identity['node'], '{authority}')
                self.paths[path] += 1
                remaining = self.stall_until - time.monotonic()
                if remaining > 0:
                    self.stalled_requests += 1
                    await asyncio.sleep(remaining)
            return await handler(request)

        app = web.Application(middlewares=[gateway_delay])
        for item in (self.coordinator, self.workers, self.services):
            item.mount(app)
        self.origin, self.gateway_runner = await self.server(app, tls=True)
        self.clock.advance(31)
        self.grant = self.heartbeat('mac')['assignments'][0]
        self.heartbeat('pi')
        self.binding = self.coordinator_module.grant_binding(self.grant)
        common = dict(service_id=SERVICE, authority_kind='controller', authority_id=self.identity['node'],
                      site='integration-site', controller_aliases=ALIASES, operator_actors=[self.consumer_actor],
                      operator_actor_aliases={self.consumer_actor: 'admin'}, replica_workers=['mac', 'pi'],
                      private_dir=str(self.private), coordinator_origin=self.origin, request_timeout_s=15)
        for key, value in dict(coordinator=self.coordinator.key, helper='h'*48, checkpoint='k'*48).items():
            file = self.root / (key + '.key')
            file.write_text(value)
            common[key+'_key_file'] = str(file)
        for worker in ('mac', 'pi'):
            config = dict(common, worker_id=worker, checkpoint_db=str(self.root/worker/'state.sqlite'),
                          authority_home=str(self.root/worker/'authority'), child_url_template='http://127.0.0.1:1')
            helper = CheckpointHelper(config, self.client)
            self.helpers[worker], self.configs[worker] = helper, config
            app = web.Application()
            app.router.add_post('/adapter', helper.handle)
            app.router.add_post('/fence', helper.handle)
            url, _ = await self.server(app)
            config['adapter_url'] = url + '/adapter'
            if use_lan:
                @web.middleware
                async def count_lan(request, handler):
                    if self.measuring:
                        self.lan_paths[request.path] += 1
                    return await handler(request)
                lan = web.Application(middlewares=[count_lan])
                lan.router.add_post('/peer/blocks/{op}', helper.lan_blocks)
                origin, self.lan_runners[worker] = await self.server(lan, tls=True)
                config.update(checkpoint_lan_url=origin, helper_tls_cert_file=str(self.cert),
                              helper_tls_key_file=str(self.tls_key))
        state = dict(format=STATE_FORMAT, authority=self.identity['node'], site=common['site'], shards=[])
        packet = self.helpers['mac'].store.bootstrap(state, {'source_receipt': 'disposable-replica'})
        self.helpers['pi'].store.install(packet)
        original_reply = self.helpers['pi'].worker_reply

        async def pi_reply(message, worker, *args, **kwargs):
            if self.slow_pi:
                self.delayed_messages += 1
                await asyncio.sleep(2)
            return await original_reply(message, worker, *args, **kwargs)

        self.helpers['pi'].worker_reply = pi_reply
        for worker in ('mac', 'pi'):
            self.start_helper(worker)
        await self.eventually(lambda: len(self.workers.links) == 2, 'helpers did not register')
        await self.promote('mac', self.grant)
        # Only signed calls during the workload. Setup seeds replica-local fixtures.
        native = self.daemon.app
        native.stores['site'].execute(lambda tx: tx.put('peers', self.consumer_actor,
            dict(id=self.consumer_actor, key=self.consumer_public, enabled=True, scopes=[])))
        def seed(operation, arguments):
            return native.call(operation, arguments, uuid.uuid4().hex)

        for idx in range(4):
            seed('cap.offer', dict(provider='builtin', contract='core.echo:1', resource=f'load.{idx}', capacity=1))
        seed('cap.submit', dict(contract='core.echo:1', resource='builtin.echo',
                                       inputs={'value': 1}, operation='load-status'))
        for sensor in ('vision', 'ahrs'):
            contract = f'robot.{sensor}.status'
            seed('cap.define', dict(name=contract, inputs={}, outputs={'result': 'obj'}))
            resource = f'load.{sensor}'
            seed('cap.offer', dict(provider='load-worker', contract=contract+':1',
                                         resource=resource, capacity=8, lease_class='persistent',
                                         configuration={'effect_class':'read', 'max_concurrent_reads':4}))
            lease = seed('cap.acquire', dict(task=resource, contract=contract+':1', resource=resource))
            seed('cap.fenced', dict(provider='load-worker', lease=lease['id'], generation=lease['generation']))
            setattr(self, sensor+'_lease', lease['id'])
            operation = 'load-saved-' + sensor
            seed('cap.invoke', dict(lease=lease['id'], operation=operation, inputs={}, release_after_result=False))
            claim = dict(provider='load-worker', operation=operation, generation=lease['generation'])
            seed('provider.claim', claim)
            seed('provider.result', dict(claim, state='succeeded', result={'result': {'fixture_sensor': sensor}}))

        await self.daemon.publish()

    async def promote(self, worker, grant):
        self.grant = grant
        self.binding = self.coordinator_module.grant_binding(grant)
        _, prep, proof = await self.prepare(worker, self.grant)
        self.daemon = await self.start_authority(worker, self.grant, prep)
        endpoint = self.configs[worker]['adapter_url'].rsplit('/', 1)[0] + '/fence'
        status, fence = await self.post(endpoint, dict(self.binding, prepared_state=proof), token='h'*48)
        self.assertEqual(status, 200, fence)
        assignment = self.heartbeat(worker, self.grant, proof=proof, fence=fence)['assignments'][0]
        self.assertTrue(assignment['effect_ready'])
        activate = self.adapter_request('activate', self.binding, checkpoint=prep['state']['checkpoint'], fence_ack=fence)
        status, result = await self.post(self.configs[worker]['adapter_url'], activate, token='h'*48)
        self.assertEqual(status, 200, result)
        self.heartbeat(worker, self.grant, proof=proof, fence=fence, healthy=True)
        if getattr(self.daemon, 'execution', None) is not None:
            await self.eventually(lambda: self.daemon.execution.active_phase, 'controller still preparing')

    def cert_context(self):
        import ssl
        return ssl.create_default_context(cafile=str(self.cert))

    async def set_fault(self, mode):
        if mode == 'pi-offline':
            if 'pi' in self.lan_runners:
                await self.lan_runners['pi'].cleanup()
            task = self.helper_tasks['pi']
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await self.eventually(lambda: ('pi', SERVICE) not in self.workers.links, 'Pi still connected')
        self.slow_pi = mode == 'pi-slow'
        self.stall_until = time.monotonic() + (10 if mode == 'heroku-stall' else 0)
        self.measuring = True

    async def call_measured(self, operation, args, request_id):
        envelope = await asyncio.to_thread(self.signed, operation, args, consumer=True, request_id=request_id)
        start = time.monotonic()
        url = self.origin + '/api/controller-runtimes/' + self.identity['node'] + '/call'
        status, value = await self.post(url, envelope)
        return status, value.get('result') or {}, dict(elapsed_ms=(time.monotonic()-start)*1000,
                                                       error=value.get('error'))
