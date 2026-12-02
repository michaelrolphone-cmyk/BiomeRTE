import asyncio
import json
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

PORTABLE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PORTABLE), str(PORTABLE/'source'), str(PORTABLE.parents[1]/'providers/robot-vision')]
from biomerte.rover import Rover
from bounded_drive_owner import CONTRACT, DriveOwner
from robot_descriptor import descriptor
from rover_events import MotionEvents
from site_bridge import SiteBridge


class BatteryTests(unittest.TestCase):
    def setUp(self):
        self.clock = patch('time.time', return_value=100.0).start()
        self.monotonic = patch('time.monotonic', return_value=15.0).start()
        self.addCleanup(patch.stopall)
        self.resource = 'relay-test'
        self.rover = Rover(None, {CONTRACT: self.resource})
        self.rover.control_ready = True
        self.fence = dict(authority='owner', epoch='session', generation=3)
        self.rover.descriptors[CONTRACT] = dict(self.fence, resource=self.resource)
        self.owner = DriveOwner(self.rover, '/unused', 'rover', self.resource,
                               dict(forward=1, turn_left=2, turn_right=4))
        self.rover.drive_guard = self.owner.authorize
        self.bridge = SiteBridge(self.rover, 'key-' * 10, dict(forward=1, reverse=2, left=3, right=4))

    def ack(self, **fields):
        data = dict(self.fence, type='ack', stage='applied', sequence=7,
                    robot_id='rover', resource=self.resource)
        self.rover.broadcast('control', json.dumps(dict(data, **fields)))

    def test_missing_and_cross_robot_fences(self):
        for override in ({'robot_id': 'spider'}, {'resource': 'other'}, {'generation': 1},
                         {'type': 'desired'}, {'battery_percent': True}, {'battery_percent': 101}):
            self.ack(**dict(dict(battery_percent=0, battery_observed_at=99), **override))
            self.assertIsNone(self.bridge.state()['battery']['observed_at'])
        self.ack()
        self.assertIsNone(self.bridge.state()['battery']['percent'])

    def test_valid_zero_pushes_without_control_rotation_then_expires(self):
        self.bridge.synchronize()
        epoch, generation = self.bridge.epoch, self.bridge.stop_generation
        state_changes = asyncio.Queue()
        self.bridge.clients.add(state_changes)
        self.ack(battery_percent=0, battery_observed_at=99.5)
        self.bridge.synchronize()
        observed = state_changes.get_nowait()['battery']
        self.assertEqual(observed, dict(robot_id='rover', resource=self.resource, percent=0,
                                        observed_at=99.5, valid_until=104.5))
        self.clock.return_value = 105
        self.ack(battery_percent=37, battery_observed_at=105)
        self.bridge.synchronize()
        self.assertEqual(state_changes.get_nowait()['battery'], dict(observed, percent=None, valid_until=None))
        self.assertEqual((self.bridge.epoch, self.bridge.stop_generation), (epoch, generation))

    def test_untimestamped_ack_does_not_refresh_cached_gauge(self):
        self.rover.desired(0)
        self.ack(battery_percent=8, intent_sequence=self.rover.sequence)
        self.assertIsNone(self.owner.output_battery.battery_status()['observed_at'])
        self.ack(battery_percent=0, battery_observed_at=99)
        self.clock.return_value = 101.5
        self.ack(battery_percent=8, sequence=8, intent_sequence=self.rover.sequence)
        self.assertEqual(self.owner.output_battery.battery_status()['percent'], 0)
        self.assertEqual(self.owner.output_battery.battery_status()['observed_at'], 99)
        self.assertEqual(self.owner.output_battery.battery_status()['valid_until'], 104)
        self.assertIsNone(self.owner.output_battery.battery_status(max_age=1)['percent'])
        self.rover.control_ready = False
        self.rover.control_ready = True
        self.assertIsNone(self.owner.output_battery.battery_status()['percent'])
        self.rover.descriptors[CONTRACT]['generation'] = 4
        self.ack(battery_percent=33, sequence=9, battery_observed_at=101)
        self.assertIsNone(self.owner.output_battery.battery_status()['percent'])

    def test_installed_and_portable_observation_implementations_match(self):
        core = PORTABLE.parents[1]/'biomerte/output_battery.py'
        self.assertEqual(core.read_bytes(), (PORTABLE/'source/biomerte/output_battery.py').read_bytes())

    def test_standard_console_observes_signed_output_without_bounded_motion_owner(self):
        rover = Rover(None, {CONTRACT: self.resource})
        rover.control_ready = True
        rover.descriptors[CONTRACT] = dict(self.fence, resource=self.resource)
        bridge = SiteBridge(rover, 'key-' * 10, dict(forward=1, reverse=2, left=3, right=4))
        self.assertFalse(hasattr(rover, 'drive_owner'))
        self.assertEqual(bridge.state()['battery']['resource'], self.resource)
        rover.broadcast('control', json.dumps(dict(self.fence, type='ack', sequence=8, battery_percent=0,
                                                    battery_observed_at=99)))
        self.assertEqual(bridge.state()['battery']['percent'], 0)
        rover.control_ready = False
        self.assertIsNone(bridge.state()['battery']['percent'])

    def test_cached_descriptor_matches_fitted_resource_and_preserves_gap_time(self):
        events = MotionEvents()
        service = SimpleNamespace(robot_definition={'control': {'actuation': 'binary_on_off_relays'}},
            inventory=SimpleNamespace(lock=events.lock, samples={}), sensor_profile={'sensors': []},
            sensor_ticks=SimpleNamespace(_push_snapshot=None), robot_identity={'robot_id':'rover','model':'car'},
            navigation=SimpleNamespace(drive={'resource': self.resource}), motion_events=events,
            robot_sessions=SimpleNamespace(occupancy=lambda: {}), config={})
        self.ack(battery_percent=0, battery_observed_at=99)
        events.control(self.bridge.state())
        self.assertEqual(descriptor(service)['battery'], 0)
        self.assertEqual(descriptor(service)['power'], 'unknown')
        service.navigation.drive = None
        service.robot_definition['control']['resource'] = self.resource
        self.assertEqual(descriptor(service)['battery'], 0)
        service.robot_definition['control']['resource'] = 'different-relay'
        self.assertIsNone(descriptor(service)['battery_observed_at'])
        service.robot_definition['control']['resource'] = self.resource
        service.robot_identity['robot_id'] = 'spider'
        self.assertIsNone(descriptor(service)['battery_observed_at'])
        service.robot_identity['robot_id'] = 'rover'
        events.control({'type': 'gap'})
        result = descriptor(service)
        self.assertIsNone(result['battery'])
        self.assertEqual(result['battery_observed_at'], 99)
