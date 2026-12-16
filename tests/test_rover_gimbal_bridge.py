import asyncio
import json
import os
import tempfile
from pathlib import Path
import sys
import unittest
from unittest.mock import call, AsyncMock, patch

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy/portable-services/source'))
from site_bridge import gimbal_control, local_map_page, native_gimbal, native_local_map


class GimbalBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_route_validates_then_submits_one_native_operation(self):
        pose = {'pan_deg': -60, 'tilt_deg': 30, 'scanning': False}
        query = AsyncMock(side_effect=lambda action, inputs: {'availability': 'available', 'gimbal': pose,
                                                            'request_id': inputs.get('request_id')})
        for action, inputs in [('status', {}), ('set', {'pan_deg': -60, 'tilt_deg': 30}),
                              ('scan', {'enabled': False})]:
            with self.subTest(action=action):
                reply = await gimbal_control(query, dict(type='gimbal', action=action, **inputs))
                self.assertEqual(200, reply.status)
                actual = query.await_args.args[1]
                if action == 'scan':
                    self.assertRegex(actual['request_id'], '^[0-9a-f]{32}$')
                    inputs = {**inputs, 'request_id': actual['request_id']}
                query.assert_awaited_once_with(action, inputs)
                query.reset_mock()
        for command in [{'action': 'set', 'pan_deg': 61, 'tilt_deg': 0},
                        {'action': 'set', 'pan_deg': True, 'tilt_deg': 0},
                        {'action': 'scan', 'enabled': 1}, {'action': 'scan', 'robot_id': 'spider', 'enabled': True}]:
            with self.assertRaises(web.HTTPBadRequest):
                await gimbal_control(query, {'type': 'gimbal', **command})
        query.assert_not_called()
        query.side_effect = asyncio.TimeoutError()
        reply = await gimbal_control(query, {'type': 'gimbal', 'action': 'scan', 'enabled': True})
        self.assertEqual(503, reply.status)
        self.assertEqual([c.args[0] for c in query.await_args_list], ['scan', 'status'])
        self.assertEqual(json.loads(reply.body)['error']['code'], 'GIMBAL_UNCONFIRMED')
        first_read = await gimbal_control(query, {'type': 'gimbal', 'action': 'status'})
        self.assertEqual(json.loads(first_read.body)['error'],
                         {'code': 'GIMBAL_UNAVAILABLE', 'message': 'Could not read the gimbal position.'})

    async def test_timed_out_scan_reconciles_only_its_own_receipt_without_reissuing(self):
        start = {'type': 'gimbal', 'action': 'scan', 'enabled': True}
        pose = {'pan_deg': 4, 'tilt_deg': 1, 'scanning': True}
        for match in (True, False):
            actions = []
            async def query(action, inputs):
                actions.append((action, inputs))
                if action == 'scan':
                    raise asyncio.TimeoutError()
                self.assertEqual(inputs['scan_request_id'], actions[0][1]['request_id'])
                return {'availability': 'available', 'gimbal': pose, 'map_id': 'new-scan',
                        'request_id': inputs['scan_request_id'] if match else '0' * 32}
            reply = await gimbal_control(query, start)
            self.assertEqual(reply.status, 200 if match else 503)
            if match:
                self.assertEqual(json.loads(reply.body)['map_id'], 'new-scan')
            self.assertEqual([action for action, _ in actions], ['scan', 'status'])

    async def test_archive_page_is_scoped_to_its_map_and_revision(self):
        page = {'world_id': 'bedroom', 'map_id': 'scan-4', 'revision': 8}
        response = {**page, 'next_cursor': None, 'lidar_surface': {'points': []}}
        query = AsyncMock(return_value=response)
        request = {**page, 'cursor': '8/1000'}
        self.assertEqual(json.loads((await local_map_page(query, request)).body), response)
        query.assert_awaited_once_with(request)
        for bad in [dict(request, cursor='7/1000'), dict(page, limit=9000),
                    dict(page, map_id='../other'), dict(page, revision=True)]:
            with self.assertRaises(web.HTTPBadRequest):
                await local_map_page(query, bad)
        query.return_value = {**response, 'map_id': 'other-map'}
        self.assertEqual((await local_map_page(query, request)).status, 503)

    async def test_source_owner_archive_survives_offline_original_provider(self):
        body = {'world_id':'carpet', 'map_id':'session', 'revision':3, 'robot_id':'spider'}
        page = {**body, 'limit':1000}
        with patch('site_bridge.paired_vision_query', new=AsyncMock(side_effect=[OSError(),{'ok':True}])) as query:
            self.assertEqual(await native_local_map(body), {'ok':True})
        self.assertEqual(query.await_args_list,[
            call('robot.map.obstacles',page,robot_id='spider'),call('robot.map.obstacles',page,robot_id='rover')])
        with self.assertRaises(web.HTTPBadRequest):
            await local_map_page(query, dict(body,robot_id='../unpaired'))
        query.reset_mock()
        query.return_value = {'world_id':'carpet', 'map_id':'session','revision':3,'lidar_surface':{}}
        query.side_effect = None
        self.assertEqual((await local_map_page(query,body)).status,200)
        query.assert_awaited_once_with(body)

    async def test_explicit_room_world_passes_cursor_and_rejects_wrong_map(self):
        from site_bridge import selected_world_page
        from aiohttp import web
        page = {'map': {'map_id': 'dining-room', 'revision': 8}, 'entities': [], 'next_cursor': None}
        body = {'world': True, 'world_id': 'dining-room', 'cursor': '8/500'}
        query = AsyncMock(return_value=page)
        result = await selected_world_page(query, body)
        self.assertEqual(json.loads(result.body)['data'], page)
        query.assert_awaited_once_with('robot.world.read', {'world_id': 'dining-room', 'limit': 500, 'cursor': '8/500'})
        with self.assertRaises(web.HTTPServiceUnavailable):
            await selected_world_page(query, dict(body, world_id='other'))
        with self.assertRaises(web.HTTPBadRequest):
            await selected_world_page(query, dict(body, world_id='../other'))

    async def test_scan_receipt_exposes_its_native_map(self):
        pose = {'pan_deg': 0, 'tilt_deg': 0, 'scanning': True}
        scan = {'map_id': 'local-scan-1', 'stationary_scan': {'active': True}}
        result = {'availability': 'available', 'gimbal': pose, **scan, 'private_detail': 'omit'}
        query = AsyncMock(side_effect=lambda action, inputs: {**result, 'request_id': inputs.get('request_id')})
        start = {'type': 'gimbal', 'action': 'scan', 'enabled': True}
        self.assertEqual(json.loads((await gimbal_control(query, start)).body), {'gimbal': pose, **scan})
        read = {'type': 'gimbal', 'action': 'status'}
        self.assertEqual(json.loads((await gimbal_control(query, read)).body), {'gimbal': pose})
        result.update(map_id=' ', stationary_scan=[])
        self.assertEqual(json.loads((await gimbal_control(query, start)).body), {'gimbal': pose})

    async def test_first_read_uses_paired_private_vision_query(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'provider-manifest.json').write_text(json.dumps({'robot_id': 'rover'}))
            received = []
            pose = {'pan_deg': 7, 'tilt_deg': -9, 'scanning': False, 'settled': True}

            async def read(request):
                received.append(await request.json())
                return web.json_response({'availability': 'available', 'gimbal': pose})

            app = web.Application()
            app.router.add_post('/v1/query', read)
            runner = web.AppRunner(app)
            await runner.setup()
            try:
                sock = state / 'vision.sock'
                await web.UnixSite(runner, str(sock)).start()
                sock.chmod(0o600)
                with patch.dict(os.environ, {'ROVER_NAVIGATION_STATE': directory}):
                    reply = await gimbal_control(native_gimbal, {'type': 'gimbal', 'action': 'status'})
                self.assertEqual(reply.status, 200)
                self.assertEqual(json.loads(reply.body), {'gimbal': pose})
                self.assertEqual(received, [{'operation': 'robot.gimbal.status', 'inputs': {}}])
            finally:
                await runner.cleanup()
