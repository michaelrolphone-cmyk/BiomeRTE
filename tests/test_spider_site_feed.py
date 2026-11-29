"""The Spider feed subscribes to only its own vision service."""
import asyncio
import contextlib
from pathlib import Path
import sys
import unittest
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy/portable-services/source'))
from site_bridge import SiteBridge


class Feed:
    def __init__(self, name):
        self.name = name
        self.descriptors = {}
        self.control_ready = False
        self.started = self.closed = False
        self.subscriptions = 0

    async def start(self):
        self.started = True

    async def close(self):
        self.closed = True

    def discard_intent(self):
        pass

    @contextlib.asynccontextmanager
    async def subscribe(self):
        queue = asyncio.Queue(1)
        queue.put_nowait({'source': self.name})
        self.subscriptions += 1
        yield {'vision': queue, 'map':asyncio.Queue(8)}


class SpiderFeedTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_spider_and_rover_use_different_sources(self):
        rover, spider = Feed('rover'), Feed('spider')
        token = 'fixture-token-' * 4
        headers = {'Authorization': 'Bearer ' + token}
        app = SiteBridge(rover, token, {'forward':1,'reverse':2,'left':3,'right':4}, spider=spider).app()
        async with TestClient(TestServer(app)) as client:
            self.assertTrue(spider.started)
            async with client.get('/api/live/spider') as rejected:
                self.assertEqual(401, rejected.status)
            wire = await client.ws_connect('/api/live/spider', headers=headers)
            self.assertEqual({'source': 'spider'}, await wire.receive_json(timeout=2))
            self.assertEqual(0, rover.subscriptions)
            await wire.close()
            wire = await client.ws_connect('/api/live/vision', headers=headers)
            self.assertEqual({'source': 'rover'}, await wire.receive_json(timeout=2))
            await wire.close()
        self.assertTrue(rover.closed and spider.closed)
