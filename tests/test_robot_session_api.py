import unittest
from biomerte.store import Fault
from tests import test_runtime


class RobotSessionTests(unittest.TestCase):
    setUp = test_runtime.Runtime.setUp
    call = test_runtime.Runtime.call

    def test_exclusive_lease_reused_across_commands_and_provider_receipt(self):
        self.call('cap.define', {'name':'robot.session.control', 'inputs': {'action':'str',
                  'arguments':'obj?', 'ttl_s':'int?'}, 'outputs':{'result':'obj'}})
        self.call('cap.offer', {'provider':'device','contract':'robot.session.control:1',
                  'resource':'robot-a.session','capacity':1,
                  'configuration':{'robot_id':'robot-a', 'lease_class':'persistent'}})
        args = dict(robot='robot-a', task='survey', purpose='map the room')
        first = self.call('session.acquire', args, 'open')
        self.assertEqual(first, self.call('session.acquire', args, 'open'))
        with self.assertRaises(Fault) as held:
            self.call('session.acquire', dict(args,task='other'))
        self.assertEqual(held.exception.status, 409)
        key = dict(session_id=first['session_id'],generation=first['generation'])
        self.call('cap.fenced', dict(provider='device',lease=key['session_id'],generation=key['generation']))
        renew = self.call('session.renew', key, 'renew')
        self.assertEqual(renew, self.call('session.renew', key, 'renew'))
        command = self.call('session.invoke', dict(key,action='robot.explore.start',
            operation='map-room',arguments={'world_id':'house'}))
        self.assertEqual(command['session_id'], first['session_id'])
        with self.assertRaises(Fault):
            self.call('session.release', dict(key,generation=0))
        close = self.call('session.release', key, 'close')
        action = self.call('cap.status', {'operation': close['operation']})
        self.assertTrue(action['release_after_result'])
        self.assertEqual(action['inputs']['action'], 'close')
        with self.assertRaises(Fault):
            self.call('session.renew', key)


if __name__ == '__main__':
    unittest.main()
