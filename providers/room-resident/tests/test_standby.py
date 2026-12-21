"""Arbitrate two independent cloth simulations without touching a live resident."""
import tempfile
import unittest
from pathlib import Path

import appearance
from world import World


class StandbyFit(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.now = 100.
        self.world = World(Path(home.name)/'room.sqlite', self.now, silk=True)
        self.addCleanup(self.world.db.close)

    def advance(self, seconds):
        self.now += seconds
        self.world.tick(self.now)

    def report(self, source='renderer', delay=.8, waist=-44, **changes):
        self.advance(delay)
        w = self.world
        with w.lock:
            view = w.snapshot(self.now)
            data = dict(clock=view['clock'], revision=view['roomRevision'],
                        outfit=view['outfit'], actionId=view['actionId'],
                        fitMotionId=view.get('fitMotion', {}).get('id', ''),
                        offsets={'waist':[waist, 0]}, held=False, gripped=False,
                        hair=dict(style=view['hair'], leftFront=10, rightFront=10,
                                  leftBack=40, rightBack=40))
            data.update(changes)
            return appearance.receive(w, data, self.now, source=source)

    def source(self):
        return appearance.diagnostics(self.world, self.now)['source']

    def sustain(self, source):
        for _ in range(6):
            self.assertTrue(self.report(source))
        self.assertEqual(self.source(), source)
        self.assertIsNotNone(self.world.fit.plan(self.world.s, self.now))

    def test_fresh_renderer_wins_then_standby_supplies_fit_without_camera(self):
        w = self.world
        self.assertIsNone(self.source())
        self.assertTrue(self.report(waist=-4))
        self.assertFalse(self.report('standby', delay=1.4))
        self.assertEqual(self.source(), 'renderer')
        self.assertEqual(w.fit.offsets['waist'], [-4, 0])
        self.assertTrue(self.report('standby', delay=.25))
        self.assertEqual(self.source(), 'standby')
        feedback = w.appearance(self.now)
        self.assertEqual(feedback['clothingFit']['millimetres']['waist']['at'], [-44, 0])
        self.assertEqual(feedback['hairFit']['status'], 'measured')
        self.assertIsNone(w.frame_seen)
        self.assertFalse(w.snapshot(self.now)['rendering'])
        self.assertTrue(self.report(delay=.1, waist=-5))
        self.assertEqual(self.source(), 'renderer')
        self.assertEqual(w.fit.offsets['waist'], [-5, 0])

    def test_hair_only_update_does_not_claim_fresh_renderer_cloth(self):
        self.assertTrue(self.report())
        self.report(delay=1.2, offsets={})
        self.assertTrue(self.report('standby', delay=.5, waist=-7))
        self.assertEqual(self.source(), 'standby')
        self.assertEqual(self.world.fit.offsets['waist'], [-7, 0])

    def test_viewer_grip_survives_a_gap_in_renderer_samples(self):
        w = self.world
        self.assertTrue(self.report(held=True))
        self.assertFalse(self.report('standby', delay=1.8, waist=-3))
        self.assertTrue(w.fit.held)
        self.assertFalse(w.comfort_turn(self.now))
        self.assertTrue(self.report(held=False))
        self.assertFalse(w.fit.held)
        self.assertTrue(self.report('standby', delay=1.8))

    def test_each_crossover_requires_new_settling_and_sustained_drift(self):
        w = self.world
        self.sustain('renderer')
        for source, gap in [('standby', 1.7), ('renderer', .1)]:
            self.assertTrue(self.report(source, delay=gap))
            self.assertFalse(w.comfort_turn(self.now))
            self.assertTrue(self.report(source, delay=.9))
            self.assertFalse(w.comfort_turn(self.now))
            self.sustain(source)

    def test_another_solver_cannot_take_credit_for_gripping(self):
        w = self.world
        self.sustain('standby')
        self.assertTrue(w.comfort_turn(self.now))
        self.assertFalse(self.report('renderer', delay=1.3, waist=-7, gripped=True))
        self.assertEqual(self.source(), 'standby')
        self.assertFalse(w.fit.motion['gripped'])
        self.assertTrue(self.report('standby', delay=1.4, waist=-7))
        self.advance(.05)
        self.assertFalse(w.fit.history[-1]['gripped'])
        self.assertEqual(w.fit.last['result'], 'unconfirmed')

    def test_another_solver_cannot_confirm_the_release(self):
        w = self.world
        self.sustain('renderer')
        self.assertTrue(w.comfort_turn(self.now))
        self.assertTrue(self.report(delay=1, gripped=True))
        self.assertFalse(self.report('standby', delay=1.7, waist=-3, gripped=True))
        self.advance(.05)
        self.assertIsNotNone(w.fit.motion)
        self.assertEqual(self.source(), 'renderer')
        self.assertTrue(self.report(delay=.1, waist=-43, gripped=True))
        self.advance(.05)
        self.assertEqual(w.fit.last['result'], 'unchanged')
        self.assertEqual(w.fit.history[-1]['after'], 43)

    def test_late_grip_from_previous_motion_is_not_reused(self):
        w = self.world
        self.sustain('standby')
        self.assertTrue(w.comfort_turn(self.now))
        previous = w.fit.motion['id']
        w.fit.cancel(self.now)
        self.sustain('standby')
        self.assertTrue(w.comfort_turn(self.now))
        self.assertNotEqual(previous, w.fit.motion['id'])
        self.assertFalse(self.report('standby', fitMotionId=previous, gripped=True))
        self.assertFalse(self.report('standby', actionId='old', gripped=True))
        self.assertFalse(w.fit.motion['gripped'])
        self.assertTrue(self.report('standby', delay=1.1, waist=-6, gripped=True))
        self.advance(.05)
        self.assertEqual(w.fit.last['result'], 'comfortable')
        self.assertFalse(w.snapshot(self.now)['rendering'])

    def test_obsolete_samples_do_not_claim_an_inactive_source(self):
        w = self.world
        self.assertTrue(self.report('standby'))
        for stale in (dict(revision='old'), dict(actionId='old'), dict(clock=-1)):
            self.assertFalse(self.report('renderer', **stale))
            self.assertEqual(self.source(), 'standby')
        w.pause(True, self.now)
        self.assertFalse(self.report('standby'))
        self.assertFalse(w.comfort_turn(self.now))
