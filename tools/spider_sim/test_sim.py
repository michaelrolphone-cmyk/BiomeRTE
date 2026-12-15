import tempfile
from pathlib import Path
import unittest

import numpy as np

from experiment import cases, load_inputs, robust
from gaits import BOUNDS, STAND, targets
from train import config, lock, optimize


class SimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot, cls.suite = load_inputs()

    def test_firmware(self):
        carrier = targets(self.robot, "carpet", 330)
        factory = targets(self.robot, "factory", 330)
        np.testing.assert_array_equal(carrier[0], STAND)
        np.testing.assert_array_equal(carrier[110:220], carrier[220:])
        self.assertEqual(carrier[13, 6], 93)  # 60 ms rock before forward swing
        self.assertEqual(carrier[20, 0], 105)
        self.assertEqual(factory[20, 0], 90)

    def test_passive_and_driven(self):
        for a in cases(self.robot, self.suite, "train"):
            self.assertEqual(a.model.nu, 8)
            self.assertTrue((a.model.actuator_trnid[:, 0] > 0).all())
            self.assertLess(abs(a.run("stand", 2.2)["mm"]), 1)
            trial = a.run("carpet", 4.4)
            self.assertGreater(trial["mm"], 5)
            self.assertEqual(trial, a.run("carpet", 4.4))

    def test_parameter_limits(self):
        params = {k: v[2] for k, v in BOUNDS.items()}
        params["duty"] = 1.2
        with self.assertRaises(ValueError):
            targets(self.robot, params, 50)

    def test_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec = config(self.robot, self.suite, 21, 4, 2)
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            with lock(a):
                optimize(a, spec, 1, 1)
                with self.assertRaises(BlockingIOError):
                    with lock(a):
                        pass
                with self.assertRaises(ValueError):
                    optimize(a, {**spec, "seed": 5}, 2, 1)
                split = optimize(a, spec, 2, 2)
            with lock(b):
                self.assertEqual(split, optimize(b, spec, 2, 1))

    def test_holdout(self):
        self.assertFalse(
            {r["id"] for r in self.suite["train"]}
            & {r["id"] for r in self.suite["holdout"]}
        )
        self.assertLess(robust([{"score": 85}, {"score": -500}]), 0)


if __name__ == "__main__":
    unittest.main()
