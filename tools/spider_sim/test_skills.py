import unittest
import json

import numpy as np

from experiment import HERE, load_inputs
from maneuvers import Body, Flight, WALK, initial, trial
from navigation import Grid, navigate
from recovery import motion_alarm, recovery_trial


class SkillsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot, cls.suite = load_inputs()
        cls.env = json.loads((HERE / "profiles/rooms.json").read_text())
        cls.surface = dict(id="rug", **cls.suite["terrains"]["rug"])

    def test_signed_motion(self):
        a = Body(self.robot, self.surface)
        for k in ("left", "right", "ccw", "cw"):
            with self.subTest(k=k):
                r = trial(a, k, initial(WALK))
                self.assertTrue(r["passed"])
                if k in ("left", "right"):
                    self.assertGreater(r["lateral_mm"], 100)
                else:
                    self.assertGreater(r["turn_deg"], 80)

    def test_standing_is_not_flight(self):
        a = Body(self.robot, self.surface).reset()
        f = Flight(a)
        a.execute(np.tile(a.stand, (50, 1)), f)
        self.assertFalse(f.evaluate(a)["passed"])
        self.assertEqual(f.longest, 0)

    def test_takeoff_and_landing(self):
        a = Body(self.robot, self.surface)
        p = dict(
            crouch=25.471615,
            extension=15.706788,
            soften=0.172616,
            thrust=0.086247,
            tuck=21.901536,
        )
        result = trial(a, "jump", p)
        self.assertTrue(result["passed"])
        self.assertGreaterEqual(result["air_ms"], 20)
        self.assertLess(result["rise_mm"], 30)

    def test_missing_ranges(self):
        g = Grid()
        g.scan(np.zeros(2), 0, np.full(8, np.nan))
        self.assertFalse(g.votes)
        self.assertEqual(motion_alarm((0, None), (0, None), 65), "unknown")
        self.assertEqual(motion_alarm((0, None), (0.4, None), 65), "yaw")

    def test_gap_is_not_body_width(self):
        g = Grid()
        g.occupied.update([(16, 3), (16, -3)])
        path = g.plan(np.zeros(2), np.array([1, 0]))
        self.assertTrue(len(path))
        self.assertGreater(np.abs(path[:, 1]).max(), 0.2)

    def test_snag_releases_only_with_sufficient_lift(self):
        a = Body(self.robot, self.surface)
        self.assertFalse(recovery_trial(a, None, True)["attempted"])
        self.assertFalse(recovery_trial(a, 0, False)["released"])
        self.assertTrue(recovery_trial(a, 0, True)["recovered"])
        self.assertFalse(
            recovery_trial(a, 0, True, release_mm=float("inf"))["recovered"]
        )

    def test_direct_collides_grid_detours(self):
        # Use a fixed controller so new optimizer versions can be checked independently.
        p = dict(
            stride=45.092223,
            lift=22.44732,
            period=0.62,
            duty=0.51,
            offset=-0.001573,
            sweep=5.437726,
        )
        args = (self.robot, self.env, self.env["rooms"][1], {"turn": {"params": p}})
        self.assertTrue(navigate(*args, avoid=False)["hit"])
        run = navigate(*args)
        self.assertTrue(run["passed"])
        self.assertFalse(run["hit"])
        self.assertGreater(len(run["occupied"]), 10)

    def test_no_range_no_motion(self):
        run = navigate(
            self.robot,
            dict(self.env, dropout=1),
            self.env["rooms"][0],
            {"turn": {"params": initial(WALK)}},
        )
        self.assertFalse(run["steps"])
        self.assertFalse(run["passed"])
