"""Offline benchmark tests. No model inputs, upstream code or GPU required."""
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from benchmarks import learned_textiles as audit

ROOT = Path(__file__).resolve().parents[1]


class OfficialBaseline(unittest.TestCase):
    def test_incomplete_demo_does_not_emit_timings(self):
        for model, spec in audit.MODELS.items():
            run = subprocess.run([sys.executable, "benchmarks/learned_textiles.py", model, "--run"],
                                 cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(run.returncode, 2, run.stderr)
            result = json.loads(run.stdout)
            self.assertIsNone(result["measurements"])
            self.assertIn("official data ZIP not supplied", result["blockers"])
            self.assertEqual(result["expected_commit"], spec["rev"])
            self.assertFalse(result["room_enabled"])

    def test_only_unambiguous_archive_members(self):
        rel = "trained_models/postcvpr.pth"
        with zipfile.ZipFile(io.BytesIO(), "w") as z:
            with self.assertRaises(ValueError):
                audit.members(z, [rel])
            z.writestr("hood_data/" + rel, "test name only")
            self.assertEqual(audit.members(z, [rel])[rel].filename, "hood_data/" + rel)
            z.writestr("other/" + rel, "ambiguous")
            with self.assertRaises(ValueError):
                audit.members(z, [rel])

    def test_history_and_failure_handling(self):
        # ContourCraft emits two history states and an initial collision count.
        data = dict(pred=[[[0., 1., 2.]]] * 4, obstacle=[[[1., 2., 3.]]] * 4,
                    metrics={"ncoll": [5, 3, 1], "fail_reason": "SUCCESS"})
        stats = audit.summarize(data, 2, 5)
        self.assertEqual(stats["ms_per_predicted_step"], 2.5)
        self.assertEqual(stats["peak_predicted_intersections"], 3)
        self.assertEqual(stats["initial_intersections"], 5)
        data["metrics"] = {}
        self.assertEqual(audit.summarize(data, 0, 5)["predicted_steps"], 4)
        data["pred"][0][0][0] = float("nan")
        with self.assertRaises(ValueError):
            audit.summarize(data, 2, 5)


class NativeComparator(unittest.TestCase):
    def bench(self, *args, check=True):
        return subprocess.run(["node", "benchmarks/learned_rollout.mjs", *args],
                              cwd=ROOT, text=True, check=check, capture_output=True)

    def test_passive_impact_stays_within_release_energy(self):
        # Numerical regression only. No assertion about real material calibration.
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "sphere"
            trace.write_text(self.bench("capture", "cotton", "sphere", "12", ".04").stdout)
            result = json.loads(self.bench("summary", trace).stdout)
            with trace.open() as lines:
                material = json.loads(next(lines))["state"]["pieces"][0]["material"]
            self.assertAlmostEqual(result["initial_total_J"], .30 * .24 * material["density"] * 9.81 * .17)
            self.assertLess(result["peak_energy_gain_J"], 1e-6)
            self.assertLess(result["max_sphere_penetration_m"], material["thickness"] / 2)
            self.assertGreater(result["final_kinetic_J"], 0.)

    def test_real_cut_follows_id_and_compares_in_si(self):
        trace = self.bench("capture", "cotton", "cut", "3", ".05").stdout
        frames = list(map(json.loads, trace.splitlines()))
        self.assertEqual(len(frames[1]["state"]["pieces"]), 2)
        with tempfile.TemporaryDirectory() as tmp:
            source, candidate = Path(tmp) / "native", Path(tmp) / "candidate"
            source.write_text(trace)

            def write():
                candidate.write_text("".join(json.dumps(row) + "\n" for row in frames))

            for frame in frames[1:]:
                frame["state"]["pieces"].reverse()
                for piece in frame["state"]["pieces"]:
                    for p in piece["p"]:
                        p[0] += .002
            write()
            result = json.loads(self.bench("compare", source, candidate).stdout)
            self.assertAlmostEqual(result["mass_weighted_rms_position_m"], .002)
            dt = frames[1]["state"]["pieces"][0].get("stepSeconds", 1 / 45)
            self.assertAlmostEqual(result["mass_weighted_rms_velocity_m_s"], .002 / dt)
            self.assertAlmostEqual(result["max_edge_strain_error"], 0.)
            self.assertTrue(math.isfinite(result["reference"]["final_total_J"]))
            frames[-1]["state"]["pieces"][0]["uv"][0][0] += .0005
            write()
            self.assertIn("unmatched uv", self.bench("compare", source, candidate, check=False).stderr)
            frames.pop()
            write()
            self.assertIn("short candidate", self.bench("compare", source, candidate, check=False).stderr)
