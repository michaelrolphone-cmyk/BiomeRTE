"""The native publisher uses two event loops for the same vision session."""
from concurrent.futures import Future, ThreadPoolExecutor
import asyncio
import json
from pathlib import Path
import queue
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from leased_streams import PublisherGrant, VisionStreams, close_at_expiry, publication_grant


def grant(**changes):
    return dict(dict(id='session', authority='node', provider='camera', server='rover',
                     contract='robot.vision.stream:1', resource='vision', lease='lease',
                     epoch='epoch', generation=1, site='site', realm='site',
                     expires_at=time.time() + 60, lane='vision'), **changes)


class PublisherAttachmentTests(unittest.TestCase):
    def test_retired_attachment_stops_without_waiting_for_another_poll(self):
        class MissingSession(Exception):
            status = 404

        class Remote:
            def call(self, operation, args):
                self.calls += 1
                raise MissingSession()

        remote = Remote()
        remote.calls = 0
        streams = VisionStreams(remote, 'unused')
        asyncio.run(asyncio.wait_for(streams.run(grant(), threading.Event()), 1))
        self.assertEqual(remote.calls, 1)

    def test_open_motion_wire_accepts_commands_after_owner_renews(self):
        attached = threading.Event()
        acks = queue.Queue()
        sent = []
        session = grant(resource='robot.motion', contract='robot.motion.stream:1',
                        lane='control', expires_at=time.time() + .6)

        class Wire:
            async def __aenter__(self):
                self.loop = asyncio.get_running_loop()
                self.inbox = asyncio.Queue()
                return self

            async def __aexit__(self, *exc):
                pass

            async def __aiter__(self):
                attached.set()
                while True:
                    yield await self.inbox.get()

            async def send(self, data):
                acks.put(json.loads(data))

            async def close(self):
                self.fail_closed = True

        wire = Wire()
        class Remote:
            def call(self, operation, args):
                sent.append((operation, args))
                return dict(session, role='provider', url='ws://localhost/session',
                            attachment_credential='test')

        class Clock:
            async def start(self): pass
            async def close(self): pass
            upper = staticmethod(time.time)
            lower = staticmethod(time.time)

        async def feedback(path):
            while True:
                yield await asyncio.Queue().get()

        def command(epoch, sequence):
            now = time.time()
            record = dict(type='desired', sequence=sequence, authority='node', generation=1,
                          epoch=epoch, issued_at=now-.05, expires_at=now+.6,
                          outputs=dict(type='spider.command', id=str(sequence), robot_id='spider',
                                       mode='pose', action='zero'))
            wire.loop.call_soon_threadsafe(wire.inbox.put_nowait, json.dumps(record))
            return acks.get(timeout=2)['response']

        streams = VisionStreams(Remote(), 'unused', motion_binding=('robot.motion', 'spider'))
        with patch('websockets.asyncio.client.connect', return_value=wire), \
                patch('biomerte.control_clock.ControlClock', Clock), \
                patch('actuator_control.feedback', feedback), \
                patch('biome_provider.VisionClient.query', return_value={'robot_id':'spider'}) as query:
            streams.update([session])
            try:
                self.assertTrue(attached.wait(2))
                self.assertEqual(command('epoch', 1)['type'], 'spider.result')
                streams.update([dict(session, expires_at=session['expires_at'] + 600)], resume_hint=True)
                self.assertEqual(streams.lane_grants['session:control'].active['expires_at'], session['expires_at'])
                streams.update([dict(session, expires_at=session['expires_at'] + 60)])
                time.sleep(max(0, session['expires_at'] - time.time()) + .03)
                self.assertEqual(command('epoch', 2)['type'], 'spider.result')
                self.assertEqual(command('old', 3)['reason'], 'stale_lease')
                self.assertFalse(getattr(wire, 'fail_closed', False))
                self.assertEqual(query.call_count, 2)
                self.assertEqual(sent, [('stream.attach', {'session':'session', 'role':'provider'})])
            finally:
                streams.close()

    def test_renewal_is_bound_to_live_identity_and_does_not_revive_an_expired_grant(self):
        hint = grant(expires_at=101.)
        with patch('leased_streams.time.time', return_value=100.):
            lane = PublisherGrant(hint)
            active = lane.attach(dict(hint, role='provider'))
            for change in ({'epoch':'other'}, {'generation':2}, {'provider':'other'},
                           {'lease':'other'}, {'authority':'other'}, {'resource':'other'}):
                self.assertFalse(lane.observe(dict(hint, expires_at=150., **change)))
            self.assertEqual(active['expires_at'], 101.)
        with patch('leased_streams.time.time', return_value=102.):
            self.assertTrue(lane.observe(dict(hint, expires_at=150.)))
            self.assertEqual(active['expires_at'], 101.)
            self.assertEqual(lane.attach(dict(hint, expires_at=150.))['expires_at'], 150.)

    def test_idle_vision_or_map_wire_retires_at_the_renewed_deadline(self):
        async def exercise():
            closed = asyncio.Event()
            disconnected = asyncio.Event()
            class Local:
                def abort(self): disconnected.set()
            class Wire:
                async def close(self):
                    self_test.assertTrue(disconnected.is_set())
                    closed.set()
            self_test = self
            deadline = time.time() + .04
            lane = PublisherGrant(grant(expires_at=deadline))
            active = lane.attach(dict(lane.hint, role='provider'))
            timer = asyncio.create_task(close_at_expiry(Wire(), active, Local()))
            await asyncio.sleep(0)
            lane.observe(dict(lane.hint, expires_at=deadline+.12))
            await asyncio.sleep(.065)
            self.assertFalse(closed.is_set())
            self.assertFalse(disconnected.is_set())
            await asyncio.wait_for(timer, 1)
            self.assertTrue(closed.is_set())
        asyncio.run(exercise())

    def test_real_lane_threads_share_one_provider_attachment_and_open_both_sockets(self):
        both_waiting = threading.Event()
        release = threading.Event()
        attached = threading.Barrier(3)
        sockets_opened = []
        authority_calls = []
        binding = grant()

        class JoiningFuture(Future):
            def result(self, *args, **kwargs):
                both_waiting.set()
                return super().result(*args, **kwargs)

        class Remote:
            def call(self, operation, args):
                authority_calls.append((operation, args))
                if len(authority_calls) == 2:
                    both_waiting.set()
                if not release.wait(5):
                    raise TimeoutError('test did not release authority')
                return dict(binding, role='provider', url='ws://localhost/session',
                            attachment_credential='scoped-credential')

        class Wire:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                pass

        def connect(url, *, additional_headers, **options):
            sockets_opened.append((url, additional_headers['Authorization']))
            attached.wait(5)
            publisher.running['session:' + url.rsplit('/', 1)[-1]][0].set()
            return Wire()

        publisher = VisionStreams(Remote(), 'unused')
        with patch('leased_streams.Future', JoiningFuture, create=True), \
                patch('websockets.asyncio.client.connect', side_effect=connect):
            publisher.update([binding])
            try:
                self.assertTrue(both_waiting.wait(5))
                release.set()
                attached.wait(5)
            finally:
                release.set()
                publisher.close()
        self.assertEqual(authority_calls, [('stream.attach', {'session': 'session', 'role': 'provider'})])
        self.assertCountEqual(sockets_opened, [
            ('ws://localhost/session/vision', 'Stream scoped-credential'),
            ('ws://localhost/session/map', 'Stream scoped-credential'),
        ])

    def test_failed_read_reaches_both_waiters_and_next_call_rechecks(self):
        joined = threading.Event()
        release = threading.Event()
        calls = []

        class JoiningFuture(Future):
            def result(self, *args, **kwargs):
                joined.set()
                return super().result(*args, **kwargs)

        class Remote:
            def call(self, *args):
                calls.append(args)
                if len(calls) == 1:
                    if not release.wait(5):
                        raise TimeoutError('unreleased test authority')
                    raise PermissionError('revoked')
                return {'revision': len(calls)}

        publisher = VisionStreams(Remote(), 'unused')
        with patch('leased_streams.Future', JoiningFuture), ThreadPoolExecutor(2) as workers:
            futures = [workers.submit(publisher.read_attachment, grant(lane=lane)) for lane in ('vision', 'map')]
            try:
                self.assertTrue(joined.wait(5))
            finally:
                release.set()
            for result in futures:
                with self.assertRaisesRegex(PermissionError, 'revoked'):
                    result.result(timeout=5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(publisher.read_attachment(grant()), {'revision': 2})
        self.assertEqual(publisher.read_attachment(grant()), {'revision': 3})

    def test_different_bindings_do_not_share_or_block_authority_reads(self):
        for change in ({'id':'another'}, {'authority':'another'}, {'provider':'another'},
                       {'lease':'other-lease'}, {'epoch':'next'}, {'generation':2}):
            with self.subTest(change=change):
                rendezvous = threading.Barrier(2)
                class Remote:
                    def call(self, operation, args):
                        slot = rendezvous.wait(5)
                        return {'independent': slot}

                publisher = VisionStreams(Remote(), 'unused')
                with ThreadPoolExecutor(2) as workers:
                    results = [workers.submit(publisher.read_attachment, binding)
                               for binding in (grant(), grant(**change))]
                    self.assertEqual({r.result(timeout=6)['independent'] for r in results}, {0, 1})

    def test_each_lane_checks_binding_role_and_expiry_after_the_shared_read(self):
        hint = grant()
        for change in ({'lease':'another'}, {'server':'someone-else'}, {'realm':'elsewhere'},
                       {'site':'elsewhere'}, {'role':'server'}, {'expires_at':time.time() - 10}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                publication_grant(dict(hint, lane='map'), dict(hint, **change))
        self.assertEqual(publication_grant(dict(hint,lane='map'), dict(hint,role='provider'))['lane'], 'map')


if __name__ == '__main__':
    unittest.main()
