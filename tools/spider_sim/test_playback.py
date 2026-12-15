import copy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from export_bank import qualify_programs, write_qualified
from motion_bank import pack
from playback import STAND, STATES, compress_program, duration_ms, forward_program, sample_program


HERE = Path(__file__).resolve().parent


def fixture(loop=2):
    rows = []
    for a in (63, 67, 73, 61, 66, 60):
        pose = list(STAND)
        pose[0], pose[3] = a, 180 - a
        rows.append(pose + [20])
    return {"frames": rows, "loop": loop}


class PlaybackParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which("c++") or shutil.which("g++")
        if not compiler:
            raise unittest.SkipTest("C++17 compiler required for actual MotionEngine parity")
        cls.temp = tempfile.TemporaryDirectory()
        cls.binary = Path(cls.temp.name) / "playback"
        subprocess.run([compiler, "-std=c++17", "-O2",
                        "-I", str(HERE.parents[1] / "firmware/spider/src"),
                        str(HERE / "playback_reference.cpp"), "-o", str(cls.binary)],
                       check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def assert_native(self, program, *, repeat=True, cycles=None, times=None, **kwargs):
        sampled = sample_program(program, repeat=repeat, cycles=cycles,
                                 tick_times_ms=times, **kwargs)
        name = "forward" if repeat else "probe_step"
        bank = Path(self.temp.name) / "test.mb"
        bank.write_bytes(pack({name: program}))
        result = subprocess.run(
            [str(self.binary), str(bank), name, str(int(repeat)), str(cycles or 0)],
            input="\n".join(map(str, sampled["times_ms"])) + "\n",
            check=True, capture_output=True, text=True)
        actual = [[int(x) for x in line.split(",")] for line in result.stdout.splitlines()]
        expected = [[t, *angles, STATES[state], frame, count]
                    for t, angles, state, frame, count in zip(
                        sampled["times_ms"], sampled["targets_deg"], sampled["states"],
                        sampled["keyframes"], sampled["cycle_counts"])]
        self.assertEqual(actual, expected)
        return sampled

    def test_negative_integer_rounding_and_finite_action(self):
        p = fixture(loop=0)
        r = self.assert_native(p, repeat=False, times=[0, 1, 7, 10, 19, 20, 33, 40, 60, 80, 100, 120, 500])
        self.assertEqual(r["targets_deg"][3][0], 61)
        self.assertEqual(r["targets_deg"][3][3], 119)
        self.assertEqual(r["final_state"], "idle")

    def test_intro_skipped_then_bounded_return_to_stand(self):
        p = fixture()
        r = self.assert_native(p, cycles=4)
        self.assertEqual(r["completed_cycles"], 4)
        self.assertEqual(r["targets_deg"][-1], list(STAND))
        self.assertEqual(r["final_state"], "idle")
        wrap = r["times_ms"].index(duration_ms(p))
        self.assertEqual(r["keyframes"][wrap], p["loop"])
        self.assertEqual(r["keyframes"][wrap + 2], p["loop"] + 1)

    def test_jitter_and_bounded_catchup_match_firmware(self):
        self.assert_native(fixture(), cycles=5,
                           times=[0, 3, 11, 35, 41, 43, 221, 222, 237, 250,
                                  291, 333, 701, 710, 740, 900, 1000, 1200, 1500, 1800])

    def test_forever_held_control_wraps_intro(self):
        self.assert_native(fixture(), seconds=1.2)

    def test_historical_forward_at_both_explicit_resolutions(self):
        robot = json.loads((HERE / "profiles/lafvin.json").read_text())
        params = dict(duty=.592702, front_ratio=1.109426, lift_deg=21.097267,
                      period_s=.56, rear_phase=-.118556, stance_deg=-6,
                      stride_deg=48, sweep_deg=.573381)
        for frame_ms in (20, 40):
            with self.subTest(frame_ms=frame_ms):
                p = forward_program(robot, params, frame_ms)
                self.assertEqual(p["loop"] * frame_ms, 240)
                self.assertEqual(duration_ms(p, 2) - duration_ms(p), 560)
                self.assert_native(p, cycles=3)

    def test_compressed_walking_and_finite_action_match_native_firmware(self):
        robot = json.loads((HERE / "profiles/lafvin.json").read_text())
        params = dict(duty=.592702, front_ratio=1.109426, lift_deg=21.097267,
                      period_s=.56, rear_phase=-.118556, stance_deg=-6,
                      stride_deg=48, sweep_deg=.573381)
        walking = compress_program(forward_program(robot, params), max_error_deg=1)
        self.assert_native(walking, cycles=4)
        # Late ticks exercise the compressed frame count and actual catch-up
        # semantics, which must not be mistaken for the uncompressed schedule.
        self.assert_native(walking, cycles=4,
                           times=[0, 7, 19, 39, 88, 177, 251, 403, 701, 999,
                                  1001, 1451, 2109, 2500, 3000, 3500, 4000])
        finite = compress_program(fixture(loop=0), max_error_deg=1, repeat=False)
        self.assert_native(finite, repeat=False,
                           times=[0, 7, 10, 19, 20, 33, 40, 61, 99, 120, 500])


class ExportQualificationTests(unittest.TestCase):
    def setUp(self):
        self.robot = {"fixture": True}
        self.suite = {"holdout": [{"id": "carpet-a"}, {"id": "carpet-b"}]}
        self.programs = {"forward": fixture()}

    def evidence(self, robot, suite, name, program):
        rows = [{"case": r["id"], "group": "verification", "passed": True, "minimum_toe_clearance_mm": 12}
                for r in suite["holdout"]]
        return {"passed": True, "cases": rows, "fine_cases": copy.deepcopy(rows),
                "assumptions": ["synthetic evaluator used to test artifact handling"]}

    def test_known_training_failure_or_missing_exact_replay_blocks_export(self):
        suite = {**self.suite, "train": [{"id": "known-low-output"}]}
        def exact_evidence(*args):
            result = self.evidence(*args)
            row = {"case": "known-low-output", "group": "training", "passed": True}
            result.update(training_cases=[row], training_fine_cases=[copy.deepcopy(row)])
            return result
        full = qualify_programs(self.robot, suite, self.programs, evaluator=exact_evidence)
        self.assertTrue(full["passed"])
        for fault in ("missing", "fails", "wrong_group", "missing_fine"):
            def incomplete(*args):
                result = exact_evidence(*args)
                if fault == "missing":
                    del result["training_cases"]
                elif fault == "fails":
                    result["training_fine_cases"][0]["passed"] = False
                elif fault == "wrong_group":
                    result["training_fine_cases"][0]["group"] = "verification"
                else:
                    del result["training_fine_cases"]
                return result
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as tmp:
                report = qualify_programs(self.robot, suite, self.programs, evaluator=incomplete)
                self.assertFalse(report["passed"])
                self.assertTrue(all(r["passed"] for r in report["actions"]["forward"]["cases"]))
                with self.assertRaises(ValueError):
                    write_qualified(self.programs, Path(tmp) / "rejected.mb01", report)
                self.assertFalse(list(Path(tmp).iterdir()))

    def test_failing_leg_or_missing_case_cannot_create_install_files(self):
        def bad(*args):
            r = self.evidence(*args)
            r["fine_cases"][1]["passed"] = False
            return r
        for evaluator in (bad, lambda *a: {"passed": True, "cases": [], "fine_cases": []}):
            with self.subTest(evaluator=evaluator), tempfile.TemporaryDirectory() as tmp:
                report = qualify_programs(self.robot, self.suite, self.programs, evaluator=evaluator)
                self.assertFalse(report["passed"])
                target = Path(tmp) / "rejected.mb"
                with self.assertRaises(ValueError):
                    write_qualified(self.programs, target, report)
                self.assertFalse(list(Path(tmp).iterdir()))

    def test_failed_jump_is_explicit_and_not_silently_omitted(self):
        programs = {**self.programs, "jump": fixture(loop=0)}
        def mixed(*args):
            r = self.evidence(*args)
            if args[2] == "jump":
                r["passed"] = False
            return r
        report = qualify_programs(self.robot, self.suite, programs, evaluator=mixed)
        self.assertFalse(report["passed"])
        self.assertEqual(set(report["actions"]), {"forward", "jump"})
        self.assertTrue(report["actions"]["forward"]["passed"])
        self.assertFalse(report["actions"]["jump"]["passed"])

    def test_changed_byte_or_source_rejects_old_qualification(self):
        report = qualify_programs(self.robot, self.suite, self.programs, evaluator=self.evidence)
        changed = copy.deepcopy(self.programs)
        changed["forward"]["frames"][0][0] += 1
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "result.mb"
            with self.assertRaises(ValueError):
                write_qualified(changed, target, report)
            stale = copy.deepcopy(report)
            stale["qualification_source"]["playback.py"] = "outdated"
            with self.assertRaises(ValueError):
                write_qualified(self.programs, target, stale)
            self.assertFalse(list(Path(tmp).iterdir()))
            write_qualified(self.programs, target, report)
            self.assertEqual(target.read_bytes(), pack(self.programs))
            saved = json.loads(target.with_suffix(".qualification.json").read_text())
            self.assertTrue(saved["exported"])
            self.assertEqual(saved["hardware_status"], "unverified")

    def test_over_capacity_is_reported_without_hidden_resampling(self):
        programs = {}
        for name in ("forward", "backward", "shift_left"):
            programs[name] = {"frames": [list(STAND) + [20] for _ in range(200)], "loop": 1}
        report = qualify_programs(self.robot, self.suite, programs,
                                  evaluator=lambda *a: self.fail("should reject packing first"))
        self.assertFalse(report["passed"])
        self.assertIn("512", report["packing_error"])
        self.assertFalse(report["actions"])


if __name__ == "__main__":
    unittest.main()
