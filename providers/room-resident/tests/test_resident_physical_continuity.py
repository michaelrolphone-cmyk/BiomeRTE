import tempfile
import unittest
from pathlib import Path

import grasp
import resident_experience as history
from resident_context_data import action_evidence
from world import World


def result(before, after, **fields):
    return dict(kind='action result', worldBefore=history.state_facts(before),
                worldAfter=history.state_facts(after), **fields)


class PhysicalContinuity(unittest.TestCase):
    def test_energy_change_does_not_count_as_a_light_adjustment(self):
        state = dict(energy=.7, ringLight=dict(kelvin=3200))
        effect = history.physical_effect(result(state, dict(state, energy=.6), action='ring_light'))
        self.assertEqual(effect['status'], 'unchanged')
        self.assertEqual(effect['changes'], {})
        self.assertEqual(effect['energy'], dict(before=.7, after=.6))
        self.assertEqual(history.physical_effect(result({'energy':.5}, {'energy':.7}))['status'], 'unknown')
        self.assertIsNone(history.physical_effect(result(state, state, action='phone')))

    def test_first_move_failure_and_return_use_actual_endpoints(self):
        start = dict(objects={})
        floor = [2., grasp.OBJECTS['brush']['size'][1]/2, 2.43, 0.]
        moved = dict(objects={'brush':floor})
        row = result(start, moved, action='move_object', target='brush', confidence='observed failure')
        # A later movement cannot rewrite the first movement's stored outcome.
        moved['objects']['brush'][0] = 1.
        effect = action_evidence({'observations':[row]})[0]
        self.assertEqual(effect['confidence'], 'observed failure')
        change = effect['physicalEffect']['changes']['objects']
        self.assertEqual(change['before']['brush'], dict(pose=grasp.pose(start,'brush'), on='vanity'))
        self.assertEqual(change['after']['brush']['pose'][0], 2.)
        self.assertEqual(change['after']['brush']['on'], 'floor')
        self.assertEqual(history.physical_effect(result(moved, start))['changes']['objects']['after'],
                         change['before'])
        # Starting to store an explicit sample of the same pose is not movement.
        same = dict(objects={'brush':grasp.pose(start,'brush') + [0.]})
        self.assertEqual(history.physical_effect(result(start, same))['status'], 'unchanged')

    def test_summary_includes_only_changed_entities_across_all_views(self):
        before = dict(objects={k:grasp.pose({}, k) for k in grasp.OBJECTS},
                      placement={'compact':'vanity','brush':'vanity'}, hairSet={'left_side':'tuck'})
        after = dict(objects=dict(before['objects'], brush=[2.,.1,2.43,0.]),
                     placement={'compact':'vanity','brush':'floor'}, hairSet={})
        row = result(before, after, action='move_object', operation='move1')
        with tempfile.TemporaryDirectory() as td:
            world = World(Path(td)/'room.sqlite', 0, silk=True)
            self.addCleanup(world.db.close)
            with world.db:
                history.put(world.db, row)
            recent = history.activity_continuity(world.db, None, None, None, 10000)['recent'][0]
            critical = history.recent_for_assessment(world.db, 10000)['events'][0]
            deep = history.paired_review(world.db, 0, 10000)['events'][0]['records'][0]
            for view in (recent, critical, deep):
                self.assertNotIn('compact', history.encode(view))
                self.assertEqual(view['physicalEffect']['changes']['placement']['after'], {'brush':'floor'})
                self.assertEqual(view['physicalEffect']['changes']['hairSet']['after'], {'left_side':None})
                self.assertNotIn('objects', view.get('worldChanges', {}))
            self.assertIn('compact', history.review(world.db, 0, 10000)['events'][0]['worldAfter']['objects'])

    def test_real_world_groom_release_and_object_receipts_survive_restart(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'room.sqlite'
            world = World(path, 0, silk=True)
            try:
                world.autonomous_resident = True
                operations = []
                for decision in (dict(action='groom', target='left_temple_tuck'),
                                 dict(action='groom', target='left_temple_release'),
                                 dict(action='move_object', target='brush', destination='floor')):
                    now = world.s['time']+1
                    operations.append(world.begin(decision, now, resident=True))
                    world.tick(now+world.s['activity']['duration']+.1)
                settled = world.observe(world.s['time'])['placement']['brush']['on']
            finally:
                world.db.close()
            world = World(path, 100, silk=True)
            try:
                rows = history.review(world.db, 0, 100000)['events']
                effects = {e['operation']:history.physical_effect(e) for e in rows if e['kind']=='action result'}
                tuck, release, move = (effects[k] for k in operations)
                self.assertEqual(tuck['changes']['hairSet']['after'], {'left_temple':'tuck'})
                self.assertEqual(release['changes']['hairSet']['after'], {'left_temple':None})
                self.assertNotIn('hairFit', tuck['changes'])
                self.assertEqual(move['changes']['objects']['after']['brush']['on'], settled)
            finally:
                world.db.close()
