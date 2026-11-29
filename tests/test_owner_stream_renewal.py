"""Persistent control owners keep their existing grant across its original expiry."""
import asyncio
import importlib.util
from pathlib import Path
import time
import unittest

from biomerte.rover import Rover

portable = Path(__file__).resolve().parents[1] / 'deploy/portable-services/source/biomerte/rover.py'
spec = importlib.util.spec_from_file_location('biomerte.portable_rover', portable)
portable_rover = importlib.util.module_from_spec(spec)
spec.loader.exec_module(portable_rover)


class StreamOwnerRenewalTests(unittest.IsolatedAsyncioTestCase):
    async def test_control_stays_on_existing_lease_epoch_and_lane_across_original_deadline(self):
        for implementation in (Rover, portable_rover.Rover):
            for contract in ('device.outputs.stream:1', 'robot.motion.stream:1'):
                with self.subTest(implementation=implementation.__module__, contract=contract):
                    original_deadline = time.time() + .16
                    calls, attachments = [], []
                    renewed = asyncio.Event()

                    class Owner(implementation):
                        async def call(self, operation, **args):
                            calls.append((operation, args))
                            if operation == 'cap.acquire':
                                return dict(id='subscription', state='bound')
                            if operation == 'stream.open':
                                expires = original_deadline
                                if args.get('renew'):
                                    self_test.assertLess(time.time(), expires)
                                    self_test.assertEqual({'lease': 'subscription', 'renew': True}, args)
                                    expires += 3600
                                    renewed.set()
                                return dict(id='session', epoch='same-epoch', lanes=['control'],
                                            lease='subscription', expires_at=expires)
                            return {}

                        async def maintain_lane(self, grant, lane):
                            attachments.append((grant['id'], grant['epoch'], lane))
                            await asyncio.Future()

                    self_test = self
                    owner = Owner(None, {contract: 'robot'})
                    await owner.start()
                    try:
                        await asyncio.wait_for(renewed.wait(), 1)
                        await asyncio.sleep(max(0, original_deadline - time.time()) + .01)
                        self.assertGreater(owner.descriptors[contract]['expires_at'], time.time())
                        self.assertEqual(attachments, [('session', 'same-epoch', 'control')])
                        self.assertEqual([operation for operation, args in calls],
                                         ['cap.acquire', 'stream.open', 'stream.open'])
                        self.assertTrue(owner.intent.empty())
                    finally:
                        await owner.close()

    async def test_expired_grant_never_renews_or_opens_a_replacement(self):
        for implementation in (Rover, portable_rover.Rover):
            owner = implementation(None, {})
            await owner.renew_grant(dict(id='expired', subscription_lease='old', expires_at=time.time()-1))
