"""The installed portable owner must preserve the controller's newer reservation."""
import asyncio
import importlib.util
import json
import unittest

from biomerte.rover import Rover
from biomerte.stream_router import Router
from tests import test_stream_grants
from tests.test_owner_stream_renewal import portable_rover


IMPLEMENTATIONS = (Rover, portable_rover.Rover)
CONTRACT = 'device.outputs.stream:1'


class ControlOwnerRecovery(unittest.IsolatedAsyncioTestCase):
    def controller(self):
        controller = test_stream_grants.StreamGrants()
        controller.setUp()
        self.addCleanup(controller.doCleanups)
        controller.call('cap.define', name='device.outputs.stream', inputs={}, outputs={})
        controller.call('cap.offer', provider='test', contract=CONTRACT, resource='slot',
            configuration=dict(lease_class='persistent', stream_only=True,
                stream=dict(enabled=True, direction='server_to_provider', lanes=['control'])))
        return controller

    def replacement(self, controller, descriptor, state):
        hold = controller.call('cap.redeploy.begin', id='receiver-update', resource='slot',
            reason='simulated receiver update', expected_version='v2')
        if state != 'held':
            controller.call('cap.redeploy.quiesce', id=hold['id'], generation=hold['generation'],
                evidence={'streams': {descriptor['id']: dict(quiescent=True,
                    method='provider_stopped', observation=dict(provider='test', state='stopped'))}})
            controller.call('cap.redeploy.complete', id=hold['id'], generation=hold['generation'],
                evidence={'resources': {'slot': dict(healthy=True, version='v2')}})
            if state == 'bound':
                current = controller.call('cap.lease', lease=descriptor['lease'])
                controller.call('cap.fenced', provider='test', lease=current['id'],
                    generation=current['generation'])
        return controller.call('cap.lease', lease=descriptor['lease'])

    async def recovery(self, implementation, state, shutdown=False, lease_reply=None):
        controller = self.controller()
        events, replacement, observed = [], {}, {}
        ready = asyncio.Event()
        test = self

        class Owner(implementation):
            acquires = 0

            async def call(self, operation, **args):
                events.append((operation, args))
                if operation == 'cap.acquire':
                    self.acquires += 1
                    if self.acquires > 1:
                        # Stop before retrying, so the old owner's cleanup can
                        # be observed independently of a new acquisition.
                        self.closed = True
                        raise asyncio.CancelledError
                    lease = controller.call(operation, **args)
                    controller.call('cap.fenced', provider='test', lease=lease['id'],
                        generation=lease['generation'])
                    return controller.call('cap.lease', lease=lease['id'])
                if operation == 'cap.lease' and lease_reply:
                    if lease_reply == 'unavailable':
                        raise ConnectionError('Lease observation temporarily unavailable')
                    # An actual response sampled before re-fencing can arrive
                    # after the controller has already recovered the owner.
                    return dict(observed)
                return controller.call(operation, **args)

            async def maintain_lane(self, descriptor, lane):
                observed.update(controller.call('cap.lease', lease=descriptor['lease']))
                replacement.update(test.replacement(controller, descriptor, state))
                ready.set()
                if shutdown:
                    await asyncio.Future()
                raise ConnectionError('Old stream attachment no longer current')

        owner = Owner(None, {CONTRACT: 'slot'}, task='native-rover')
        if shutdown:
            await owner.start()
            try:
                await asyncio.wait_for(ready.wait(), 2)
            finally:
                await owner.close()
        else:
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(owner.owner(CONTRACT, 'slot'), 2)
        current = controller.call('cap.lease', lease=replacement['id'])
        return current, replacement, events

    async def test_old_stream_failure_keeps_held_or_newly_fenced_control_reservation(self):
        for implementation in IMPLEMENTATIONS:
            for state in ('held', 'fencing', 'bound'):
                with self.subTest(runtime=implementation.__module__, state=state):
                    current, replacement, events = await self.recovery(implementation, state)
                    self.assertEqual((current['state'], current['generation']),
                                     (replacement['state'], replacement['generation']))
                    self.assertFalse(any(op in ('stream.close', 'cap.release') for op, _ in events))

    async def test_recovery_does_not_release_after_unavailable_or_stale_lease_observation(self):
        for implementation in IMPLEMENTATIONS:
            for reply in ('unavailable', 'sampled_before_refence'):
                with self.subTest(runtime=implementation.__module__, reply=reply):
                    current, replacement, events = await self.recovery(
                        implementation, 'bound', lease_reply=reply)
                    self.assertEqual((current['state'], current['generation']),
                                     (replacement['state'], replacement['generation']))
                    self.assertFalse(any(op in ('stream.close', 'cap.release') for op, _ in events))

    async def test_explicit_shutdown_releases_held_control_reservation(self):
        for implementation in IMPLEMENTATIONS:
            with self.subTest(runtime=implementation.__module__):
                current, _, events = await self.recovery(implementation, 'held', shutdown=True)
                self.assertEqual(current['state'], 'released')
                self.assertTrue(any(op == 'cap.release' for op, _ in events))

    async def test_fencing_follows_passive_lease_continuation(self):
        for implementation in IMPLEMENTATIONS:
            with self.subTest(runtime=implementation.__module__):
                calls, ready = [], asyncio.Event()

                class Owner(implementation):
                    async def call(self, operation, **args):
                        calls.append((operation, args))
                        if operation == 'cap.acquire':
                            return dict(id='own', state='fencing', generation=1,
                                next_call=dict(operation='cap.lease',
                                    arguments=dict(lease='own', refresh=False)))
                        if operation == 'cap.lease':
                            return dict(id='own', state='bound', generation=1)
                        if operation == 'stream.open':
                            return dict(id='session', lease='own', generation=1, lanes=['control'])
                        return {}

                    async def maintain_lane(self, descriptor, lane):
                        ready.set()
                        await asyncio.Future()

                owner = Owner(None, {CONTRACT: 'slot'})
                await owner.start()
                try:
                    await asyncio.wait_for(ready.wait(), 2)
                    polls = [args for op, args in calls if op == 'cap.lease']
                    self.assertEqual(polls, [dict(lease='own', refresh=False)])
                finally:
                    await owner.close()

    async def test_portable_vision_resume_keeps_existing_subscription_on_lane_failure(self):
        events, resumed = [], 0

        class Remote:
            def resume_vision(self, contract, resource, task):
                nonlocal resumed
                resumed += 1
                if resumed == 2:
                    raise asyncio.CancelledError
                return (dict(id='own', state='bound', generation=1),
                        dict(id='session', lease='own', generation=1, lanes=['vision']))

        class Owner(portable_rover.Rover):
            async def call(self, operation, **args):
                events.append((operation, args))
                return {}

            async def maintain_lane(self, descriptor, lane):
                raise ConnectionError('Temporary stream interruption')

        owner = Owner(Remote(), {})
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(owner.owner('robot.vision.stream:1', 'camera'), 2)
        self.assertEqual(resumed, 2)
        self.assertEqual(events, [])

    @unittest.skipUnless(importlib.util.find_spec('websockets'), 'optional WebSocket transport unavailable')
    async def test_repeated_provider_reconnect_keeps_grant_and_requires_fresh_input(self):
        from websockets.asyncio.client import connect
        from websockets.asyncio.server import serve

        async def until(predicate):
            for _ in range(500):
                if predicate():
                    return
                await asyncio.sleep(.01)
            self.fail('Control readiness transition did not arrive')

        for implementation in IMPLEMENTATIONS:
            with self.subTest(runtime=implementation.__module__):
                controller = self.controller()
                node = controller.app.node
                router = Router({node: controller.app.config['stream_router_secret']},
                    {node: lambda sid: controller.call('stream.inspect', session=sid)}, peer_status=True)
                calls = []

                async def handle(socket):
                    try:
                        await router.attach(socket, socket.request.path,
                            socket.request.headers.get('Authorization', ''))
                    except Exception:
                        await socket.close(1008, 'Rejected')

                class Owner(implementation):
                    async def call(self, operation, **args):
                        calls.append((operation, args))
                        value = controller.call(operation, **args)
                        if operation == 'cap.acquire' and value['state'] == 'fencing':
                            controller.call('cap.fenced', provider='test', lease=value['id'],
                                generation=value['generation'])
                            return controller.call('cap.lease', lease=value['id'])
                        if operation in ('stream.open', 'stream.attach'):
                            # Only transport is redirected to the local test
                            # router; credentials and every binding come from
                            # the real controller-issued descriptor.
                            return dict(value, url=base + '/' + value['id'])
                        return value

                async with serve(handle, '127.0.0.1', 0) as listener:
                    base = 'ws://127.0.0.1:' + str(listener.sockets[0].getsockname()[1])
                    owner = Owner(None, {CONTRACT: 'slot'}, require_provider_ready=True)
                    await owner.start()
                    try:
                        await until(lambda: CONTRACT in owner.descriptors)
                        grant = owner.descriptors[CONTRACT]
                        previous = -1
                        for mask in (1, 2, 4):
                            attachment = controller.call('stream.attach', session=grant['id'], role='provider')
                            headers = {'Authorization': 'Stream ' + attachment['attachment_credential']}
                            async with connect(base + '/' + attachment['id'] + '/control', additional_headers=headers) as peer:
                                await until(lambda: owner.control_ready)
                                with self.assertRaises(asyncio.TimeoutError):
                                    await asyncio.wait_for(peer.recv(), .05)
                                owner.desired(mask, 500)
                                value = json.loads(await asyncio.wait_for(peer.recv(), 1))
                                self.assertEqual(value['outputs'], {'mask': mask})
                                self.assertGreater(value['sequence'], previous)
                                previous = value['sequence']
                            await until(lambda: not owner.control_ready)
                            self.assertTrue(owner.intent.empty())
                            with self.assertRaises(RuntimeError):
                                owner.desired(mask)
                            self.assertEqual(owner.descriptors[CONTRACT]['id'], grant['id'])
                        self.assertEqual(sum(op == 'cap.acquire' for op, _ in calls), 1)
                        self.assertFalse(any(op in ('stream.close', 'cap.release') for op, _ in calls))
                        replacement = self.replacement(controller, grant, 'bound')
                        await until(lambda: owner.descriptors.get(CONTRACT, {}).get('generation') == replacement['generation'])
                        recovered = owner.descriptors[CONTRACT]
                        self.assertEqual(recovered['subscription_lease'], grant['subscription_lease'])
                        current = controller.call('cap.lease', lease=recovered['subscription_lease'])
                        self.assertEqual((current['state'], current['generation']),
                                         ('bound', replacement['generation']))
                        attachment = controller.call('stream.attach', session=recovered['id'], role='provider')
                        headers = {'Authorization': 'Stream ' + attachment['attachment_credential']}
                        async with connect(base + '/' + attachment['id'] + '/control', additional_headers=headers) as peer:
                            await until(lambda: owner.control_ready)
                            with self.assertRaises(asyncio.TimeoutError):
                                await asyncio.wait_for(peer.recv(), .05)
                            owner.desired(8, 500)
                            value = json.loads(await asyncio.wait_for(peer.recv(), 1))
                            self.assertEqual(value['outputs'], {'mask': 8})
                            self.assertGreater(value['sequence'], previous)
                        self.assertEqual(sum(op == 'cap.acquire' for op, _ in calls), 2)
                        self.assertFalse(any(op in ('stream.close', 'cap.release') for op, _ in calls))
                    finally:
                        await owner.close()
                        for task in list(router.tasks.values()):
                            task.cancel()
                        await asyncio.gather(*list(router.tasks.values()), return_exceptions=True)
