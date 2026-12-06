import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy/portable-services/source'))
from site_bridge import gimbal_control


class GimbalBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_route_validates_then_submits_one_native_operation(self):
        pose = {'pan_deg': -60, 'tilt_deg': 30, 'scanning': False}
        rover = AsyncMock()
        rover.read_capability.return_value = {'availability': 'available', 'gimbal': pose}
        for action, inputs in [('set', {'pan_deg': -60, 'tilt_deg': 30}),
                               ('scan', {'enabled': False}), ('status', {})]:
            with self.subTest(action=action):
                reply = await gimbal_control(rover, dict(type='gimbal', action=action, **inputs))
                self.assertEqual(200, reply.status)
                rover.read_capability.assert_awaited_once_with('robot.gimbal.' + action + ':1', inputs)
                rover.read_capability.reset_mock()
        for command in [{'action': 'set', 'pan_deg': 61, 'tilt_deg': 0},
                        {'action': 'set', 'pan_deg': True, 'tilt_deg': 0},
                        {'action': 'scan', 'enabled': 1}, {'action': 'scan', 'robot_id': 'spider', 'enabled': True}]:
            with self.assertRaises(web.HTTPBadRequest):
                await gimbal_control(rover, {'type': 'gimbal', **command})
        rover.read_capability.assert_not_called()
        rover.read_capability.side_effect = asyncio.TimeoutError()
        reply = await gimbal_control(rover, {'type': 'gimbal', 'action': 'scan', 'enabled': True})
        self.assertEqual(503, reply.status)
        rover.read_capability.assert_awaited_once()
