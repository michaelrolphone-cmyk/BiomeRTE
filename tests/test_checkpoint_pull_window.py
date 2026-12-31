"""The next bounded fetch can overlap a slow durable write without escaping failure."""
import asyncio
import base64
import hashlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from biomerte import checkpoint_peer
from biomerte.checkpoint_chunks import BLOCK_BYTES, ChunkStore
from biomerte.service_checkpoint import CheckpointError


class PullWindowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = {}
        for index in range(12):
            raw = bytes([index]) * BLOCK_BYTES
            self.data[hashlib.sha256(raw).hexdigest()] = raw
        sizes = {key: len(raw) for key, raw in self.data.items()}
        self.helper = SimpleNamespace(store=Mock(), _chunk_call=AsyncMock(return_value=list(sizes)))
        self.helper.store.begin_witnessed_pull.return_value = sizes
        self.requests = []
        self.second_started = asyncio.Event()
        self.third_started = asyncio.Event()
        self.release_write = asyncio.Event()

    async def fetch(self, helper, target, operation, binding, *, blocks, offered_checkpoint):
        self.assertEqual(operation, 'chunk-get-many')
        self.assertEqual(len(blocks), 4)
        self.assertEqual(sum(block['bytes'] for block in blocks), 1024 * 1024)
        self.requests.append(blocks[0]['digest'])
        if len(self.requests) == 2:
            self.second_started.set()
        if len(self.requests) == 3:
            self.third_started.set()
        return {'status': 200, 'result': {'blocks': [
            dict(block, data=base64.b64encode(self.data[block['digest']]).decode())
            for block in blocks]}}

    def start(self):
        return asyncio.create_task(checkpoint_peer.pull_blocks(
            self.helper, {}, {}, {'worker_id': 'owner'}, progress={}, offered_ref={}))

    async def test_free_lane_starts_next_page_before_slow_durable_write_finishes(self):
        with tempfile.TemporaryDirectory() as temp:
            chunks = ChunkStore(temp)

            async def persist(blocks, *, peer):
                self.assertTrue(peer)
                key = blocks[0]['digest']
                await self.second_started.wait()
                if key == self.requests[1]:
                    await self.release_write.wait()
                return await asyncio.to_thread(chunks.put_many, {
                    block['digest']: base64.b64decode(block['data'], validate=True) for block in blocks})

            self.helper.store_batch = persist
            with patch.object(checkpoint_peer, 'call', self.fetch):
                task = self.start()
                try:
                    await asyncio.wait_for(self.third_started.wait(), 5)
                    self.assertFalse(task.done())
                finally:
                    self.release_write.set()
                    await asyncio.wait_for(task, 5)
            self.assertEqual(len(self.requests), 3)
            self.assertEqual({key: chunks.get(key) for key in self.data}, self.data)

    async def test_failure_stops_unstarted_pages_and_waits_for_other_started_write(self):
        rejected = asyncio.Event()
        wrote = []

        async def persist(blocks, *, peer):
            key = blocks[0]['digest']
            await self.second_started.wait()
            if key == self.requests[1]:
                rejected.set()
                raise CheckpointError('Injected durability failure')
            await self.release_write.wait()
            wrote.append(key)
            return [dict(digest=b['digest'], bytes=b['bytes'], durable=True) for b in blocks]

        self.helper.store_batch = persist
        with patch.object(checkpoint_peer, 'call', self.fetch):
            task = self.start()
            try:
                await asyncio.wait_for(rejected.wait(), 5)
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                self.release_write.set()
                with self.assertRaisesRegex(CheckpointError, 'Injected durability failure'):
                    await asyncio.wait_for(task, 5)
        self.assertEqual(wrote, self.requests[:1])
        self.assertEqual(len(self.requests), 2)
