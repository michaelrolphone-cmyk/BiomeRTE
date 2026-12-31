import tempfile
import time
import unittest
from types import SimpleNamespace

from biomerte import discovery
from biomerte.store import Store, Fault


class RobotDiscovery(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.store = Store(self.home.name, 'site')
        self.ctx = SimpleNamespace(app=SimpleNamespace(controller_runtime={}))
        self.now = time.time()
        self.robot('rover', 4, 90)
        self.robot('spider', 1, None)

    def robot(self, robot, x, battery, fresh=True, motor=True):
        pose = [[1, 0, 0, x], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        descriptor = dict(robot_id=robot, locomotion='legs' if robot == 'spider' else 'wheels',
                          sensors=[dict(id='front', type='lidar', ready=True)], localized_in='house',
                          pose=pose, covariance=[[.1]], battery=battery, motion=dict(ready=motor,
                          reason=None if motor else 'servos_unpowered'), observed_at=self.now - (0 if fresh else 90))
        def publish(tx):
            for kind, contract, resource in [('read', 'robot.descriptor:1', robot),
                    ('session', 'robot.session.control:1', robot + '.session')]:
                key = robot + '.' + kind
                tx.put('offers', key, dict(id=key, provider=robot+'-provider', contract=contract, resource=resource,
                       service='robot-vision', state='ready', configuration=dict(robot_id=robot, robot_descriptor=descriptor)))
        self.store.execute(publish)

    def page(self, **kwargs):
        return self.store.execute(lambda tx: discovery.page(tx, self.ctx, **kwargs), read_only=True)

    def test_battery_expires_on_measurement_time_and_stays_robot_scoped(self):
        def publish(**fields):
            def update(tx):
                offer = tx.get('offers', 'rover.read')
                offer['configuration']['robot_descriptor'].update(fields)
                tx.put('offers', 'rover.read', offer)
            self.store.execute(update)
            return next(r for r in self.page(section='robots')['items'] if r['robot_id'] == 'rover')

        self.assertIsNone(publish(battery=83)['battery'])
        row = publish(battery=0, battery_observed_at=self.now)
        self.assertEqual((row['battery'], row['battery_observed_at']), (0, self.now))
        row = publish(battery=83, battery_observed_at=self.now-6)
        self.assertTrue(row['fresh'])
        self.assertIsNone(row['battery'])
        self.assertEqual(row['battery_observed_at'], self.now-6)
        self.assertIsNone(publish(battery_observed_at=self.now+100)['battery_observed_at'])
        self.assertIsNone(publish(robot_id='spider', battery_observed_at=self.now)['battery_observed_at'])

    def test_rank_filtered_available_robots_and_keep_selection_across_pages(self):
        req = dict(sensors=['lidar'], locomotion='any', localized_in='house')
        goal = dict(world_id='house', x_m=0, y_m=0)
        first = self.page(section='robots', requirements=req, goal=goal, limit=1)
        self.assertEqual(first['items'][0]['robot_id'], 'spider')
        self.assertIsNone(first['items'][0]['battery'])
        self.assertEqual(first['items'][0]['session']['state'], 'free')
        self.assertEqual(first['items'][0]['distance_m'], 1)
        following = self.page(cursor=first['next_cursor'])
        self.assertEqual(following['items'][0]['robot_id'], 'rover')
        self.assertTrue(following['complete'])
        with self.assertRaises(Fault):
            self.page(cursor=first['next_cursor'], requirements={'sensors': ['camera']})

    def test_stale_observations_unpowered_actuators_and_held_sessions(self):
        self.robot('spider', 1, None, motor=False)
        self.robot('rover', 4, 90, fresh=False)
        rows = self.page(section='robots')['items']
        by_id = {r['robot_id']: r for r in rows}
        self.assertEqual(by_id['spider']['motion']['reason'], 'servos_unpowered')
        self.assertIsNone(by_id['rover']['localized_in'])
        self.assertFalse(by_id['rover']['sensors'][0]['ready'])
        self.assertEqual(self.page(section='robots', requirements={'sensors': ['lidar']})['items'], [])
        self.robot('rover', 4, 90)
        self.store.execute(lambda tx: tx.put('leases', 'reservation', dict(id='reservation', state='fencing', contract='robot.session.control:1',
                              resource='rover.session', owner='operator', task='survey')))
        row = next(r for r in self.page(section='robots')['items'] if r['robot_id'] == 'rover')
        self.assertEqual(row['session']['held_by'], 'operator')
        self.assertFalse(row['eligible'])

    def test_upgraded_store_backfills_older_unindexed_robot_offers(self):
        with self.store.connect() as db:
            db.execute("DELETE FROM record_lookup WHERE kind='offers'")
            db.execute("DELETE FROM record_lookup_version WHERE version=3")
        self.store = Store(self.home.name, 'site')
        self.assertEqual(self.page(section='robots')['section_total'], 2)

    def test_retained_drive_evidence_does_not_restore_stale_readiness(self):
        history = dict(device_id='recorded-board', last_presence_check='unreachable',
                       last_presence_check_at='2026-12-01T09:11:57Z')
        self.robot('rover', 4, 90, fresh=False)
        def publish(tx):
            offer = tx.get('offers', 'rover.read')
            offer['configuration']['robot_descriptor']['drivetrain_verification'] = history
            tx.put('offers', 'rover.read', offer)
        self.store.execute(publish)
        rows = {row['robot_id']: row for row in self.page(section='robots')['items']}
        self.assertEqual(rows['rover']['drivetrain_verification'], history)
        self.assertFalse(rows['rover']['eligible'])
        self.assertFalse(rows['rover']['motion']['ready'])
        self.assertNotIn('drivetrain_verification', rows['spider'])
