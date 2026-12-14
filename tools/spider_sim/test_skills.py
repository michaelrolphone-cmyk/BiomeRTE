import unittest
import json

import numpy as np

from experiment import HERE, load_inputs
from maneuvers import Body, Flight, LEGACY_WALK, gait, initial, trial
from navigation import Grid, navigate
from recovery import motion_alarm, recovery_trial


class SkillsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot, cls.suite = load_inputs()
        cls.env = json.loads((HERE / "profiles/rooms.json").read_text())
        cls.surface = dict(id="rug", **cls.suite["terrains"]["rug"])

    def test_legacy_signed_motion_moves_but_fails_foot_clearance(self):
        # Freeze the original six-parameter control. A new optimizer default
        # must not silently replace this historical negative control.
        a = Body(self.robot, self.surface)
        for k in ("left", "right", "ccw", "cw"):
            with self.subTest(k=k):
                r = trial(a, k, initial(LEGACY_WALK))
                self.assertFalse(r["failed"])
                if k in ("left", "right"):
                    self.assertGreater(r["lateral_mm"], 100)
                    self.assertGreater(r["y_mm"] * (1 if k == "left" else -1), 100)
                    self.assertLess(abs(r["x_mm"]), 20)
                    self.assertLess(abs(r["yaw_deg"]), 15)
                else:
                    self.assertGreater(r["turn_deg"], 80)
                    self.assertGreater(r["yaw_deg"] * (1 if k == "ccw" else -1), 80)
                    self.assertLess(r["drift_mm"], 60)
                feet = r["foot_clearance"]
                self.assertTrue(all(leg["completed_swings"] >= 2 for leg in feet["legs"]))
                self.assertTrue(any(
                    swing["low_clearance_motion_fraction"]
                    > feet["requirements"]["max_low_clearance_motion_fraction"]
                    for leg in feet["legs"] for swing in leg["swings"]
                    if not swing["exclusion"]
                ))
                self.assertFalse(feet["passed"])
                self.assertFalse(r["passed"])

    def test_standing_is_not_flight(self):
        a = Body(self.robot, self.surface).reset()
        f = Flight(a)
        a.execute(np.tile(a.stand, (50, 1)), f)
        self.assertFalse(f.evaluate(a)["passed"])
        self.assertEqual(f.longest, 0)

    def test_historical_jump_loses_required_gap_in_firmware_playback(self):
        p = dict(
            crouch=25.471615,
            extension=15.706788,
            soften=0.172616,
            thrust=0.086247,
            tuck=21.901536,
        )
        # The old simulator held each generated target for 20 ms. Keep that
        # positive control to expose why its accepted jump was not evidence
        # about the bank that the firmware actually interpolates.
        for substeps in (10, 20):
            with self.subTest(integration_ms=20 / substeps):
                held = Body(self.robot, self.surface, substeps).reset()
                flight = Flight(held)
                held.execute(gait("jump", p), flight)
                historical = flight.evaluate(held)
                self.assertTrue(historical["passed"])
                self.assertGreaterEqual(historical["gap_mm"], 2)
                exact = trial(Body(self.robot, self.surface, substeps), "jump", p)
                self.assertFalse(exact["failed"])
                self.assertTrue(exact["stable"])
                self.assertGreaterEqual(exact["air_ms"], 20)
                self.assertGreaterEqual(exact["rise_mm"], 2)
                self.assertLess(exact["rise_mm"], 30)
                self.assertLess(exact["gap_mm"], 2)
                self.assertFalse(exact["passed"])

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
            {"turn": {"params": initial(LEGACY_WALK)}},
        )
        self.assertFalse(run["steps"])
        self.assertFalse(run["passed"])
