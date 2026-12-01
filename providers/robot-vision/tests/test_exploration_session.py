import pathlib
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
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

    def test_restored_lease_fences_existing_owners_at_send_and_after_restart(self):
        from robot_motion import validate_intent
        token = dict(service_id="controller", boot_epoch="one-09", grant_generation=44)
        newer = dict(token, boot_epoch="two-10", grant_generation=1)
        captured = dict(lease="lease", generation=6, created_at=time.time(), controller_fence=token)
        move = dict(robot_id="spider", mode="walk", action="forward")
        old = dict(move, session_id="lease", generation=6, controller_fence=token)
        with tempfile.TemporaryDirectory() as state:
            actor, dispatcher = RobotSessions(state), RobotSessions(state)
            actor.apply({"action":"open"}, captured)
            before = dispatcher.allow_motion(old)
            self.assertEqual(validate_intent(before, {"robot_id":"spider"}, {"modes":{"walk":["forward"]}})["controller_fence"], token)
            actor.apply({"action":"renew"}, dict(captured, controller_fence=newer))
            for stale in (old, dict(old,controller_fence=None), move):
                with self.assertRaisesRegex(ValueError,"fence"):
                    with dispatcher.motion_guard(stale): self.fail("obsolete placement reached the wire")
            self.assertFalse(dispatcher.current("lease",6,token))
            self.assertTrue(dispatcher.current("lease",6,newer))
            with self.assertRaisesRegex(ValueError,"superseded"):
                RobotSessions(state).apply({"action":"close"},captured)
            with self.assertRaisesRegex(ValueError,"held"):
                dispatcher.allow_motion(dict(move,controller_fence=newer))
            self.assertEqual(dispatcher.allow_motion(dict(mode="stop",action="none")),dict(mode="stop",action="none"))
            actor.apply({"action":"close"},dict(captured,controller_fence=newer))
            self.assertEqual(dispatcher.allow_motion(dict(move,controller_fence=newer))["controller_fence"],newer)
            with self.assertRaisesRegex(ValueError,"superseded"):
                dispatcher.allow_motion(dict(move,controller_fence=token))

    def test_empty_authenticated_poll_supersedes_a_running_placement(self):
        from biome_provider import Remote
        granted = dict(service_id="controller",boot_epoch="controller-3",grant_generation=5)
        later = dict(granted,grant_generation=6)
        reply = dict(controller_fence=dict(granted),fences=[],streams=[],actions=[])
        remote = Remote(dict(provider="node",site="site"), SimpleNamespace(invoke_provider=lambda *args:reply))
        with tempfile.TemporaryDirectory() as state:
            remote.robot_sessions = RobotSessions(state)
            self.assertEqual(remote.robot_sessions.allow_motion({"mode":"walk"}),{"mode":"walk"})
            self.assertEqual(remote.call("provider.poll",{}), reply)
            with self.assertRaisesRegex(ValueError,"fence"):
                remote.robot_sessions.allow_motion({"mode":"walk"})
            remote.robot_sessions.apply({"action":"open"},dict(lease="same",generation=7,created_at=time.time(),controller_fence=granted))
            self.assertTrue(remote.robot_sessions.current("same",7,granted))
            reply["controller_fence"] = later
            remote.call("provider.poll",{})
            self.assertFalse(RobotSessions(state).current("same",7,granted))
            self.assertTrue(remote.robot_sessions.current("same",7,later))

    def test_migrated_legacy_session_and_spoofed_user_placement(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as state:
            with sqlite3.connect(str(pathlib.Path(state,"robot-session.sqlite"))) as db:
                db.execute("CREATE TABLE custody(slot INTEGER PRIMARY KEY,lease TEXT,generation INTEGER,opened REAL,until REAL,closed INTEGER)")
                db.execute("INSERT INTO custody VALUES(1,'old',2,?,?,0)",(time.time()-1,time.time()+10))
            service = RobotSessions(state)
            self.assertTrue(service.current("old",2))
            with self.assertRaisesRegex(ValueError,"exclude_fence"):
                service.query(None, {"action":"robot.motion.command", "arguments":{"controller_fence":{}}},
                              dict(lease="old",generation=2,created_at=time.time()))
