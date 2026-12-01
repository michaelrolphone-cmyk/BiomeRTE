import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from robot_sessions import RobotSessions


class RobotSessionTests(unittest.TestCase):
    def test_hour_of_renewals_reconnect_and_generation_fence(self):
        with tempfile.TemporaryDirectory() as state:
            start = time.time()
            service = RobotSessions(state)
            actuator = RobotSessions(state)
            command = dict(robot_id='spider', mode='walk', action='forward')
            for elapsed in range(0, 3601, 30):
                now = start + elapsed
                with patch('time.time', return_value=now):
                    if elapsed == 1800:
                        service = RobotSessions(state)
                    fence = dict(lease='a', generation=1,created_at=now)
                    reply = service.apply({'action':'renew' if elapsed else 'open'}, fence)
                    self.assertEqual(reply['state'], 'active')
                    self.assertTrue(actuator.current('a', 1))
                    self.assertEqual(actuator.allow_motion(dict(command,session_id='a',generation=1)),command)
                    with self.assertRaisesRegex(ValueError,'held'):
                        actuator.allow_motion(command)
            with patch('time.time',return_value=start+3650):
                service.apply({'action':'close'},dict(fence,created_at=start+3650))
                service.apply({'action':'open'},dict(fence,lease='b',generation=2,created_at=start+3650))
                with self.assertRaisesRegex(ValueError,'stale'):
                    service.apply({'action':'open'},dict(fence,created_at=start+3650))
            with patch('time.time',return_value=start+3750):
                self.assertFalse(actuator.current('b',2))
                with self.assertRaisesRegex(ValueError, 'expired'):
                    actuator.allow_motion(dict(command,session_id='b',generation=2))
