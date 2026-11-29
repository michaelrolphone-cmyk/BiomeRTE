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

    async def test_blocked_camera_write_and_media_disconnect_leave_motion_connected(self):
        import json
        import struct
        from unittest.mock import patch
        from aiohttp import web

        blocked = asyncio.Event()
        camera_header = json.dumps(dict(robot_id='spider', type='frame')).encode()
        jpeg = struct.pack('!I',len(camera_header)) + camera_header + b'image'

        class Spider(Feed):
            @contextlib.asynccontextmanager
            async def subscribe(self):
                queue = asyncio.Queue()
                queue.put_nowait(jpeg)
                yield {'vision': queue, 'map': asyncio.Queue()}

            @contextlib.asynccontextmanager
            async def motion_updates(self):
                yield asyncio.Queue()

            async def motion_request(self, message):
                return dict(type='spider.result', robot_id='spider', id=message['id'])

        async def blocked_write(socket, data, *args, **kwargs):
            self.assertEqual(data, jpeg)
            blocked.set()
            await asyncio.Future()

        token = 'fixture-token-' * 4
        headers = {'Authorization': 'Bearer ' + token}
        bridge = SiteBridge(Feed('rover'), token, dict(forward=1,reverse=2,left=3,right=4), spider=Spider('spider'))
        async with TestClient(TestServer(bridge.app())) as client:
            async with client.get('/api/live/spider-control') as unsigned:
                self.assertEqual(unsigned.status,401)
            async with client.ws_connect('/api/live/spider-control',headers=headers) as controls:
                with patch.object(web.WebSocketResponse,'send_bytes',blocked_write):
                    camera = await client.ws_connect('/api/live/spider',headers=headers)
                    await asyncio.wait_for(blocked.wait(),1)
                    for identity in ('while-camera-blocked','after-camera-closed'):
                        await controls.send_json(dict(type='spider.status',id=identity))
                        self.assertEqual((await controls.receive_json(timeout=.5))['id'],identity)
                        if identity == 'while-camera-blocked':
                            await camera.close()
