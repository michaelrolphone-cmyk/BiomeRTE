"""Offline benchmark tests. No model inputs, upstream code or GPU required."""
import hashlib
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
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

    def test_member_hashes_checked_before_pickle_loading(self):
        spec = dict(audit.MODELS["hood"])
        contents = (b"placeholder", b"obj", b"opaque motion")
        hashes = [hashlib.sha256(data).hexdigest() for data in contents]
        spec.update(checkpoint_sha=hashes[0], mesh_sha=hashes[1])
        with zipfile.ZipFile(io.BytesIO(), "w") as z, patch.object(audit, "MOTION_SHA", hashes[2]):
            for rel, data in zip(spec["files"], contents):
                z.writestr("hood_data/" + rel, data)
            result = audit.verified_files(z, spec)
            self.assertEqual(list(result.values()), hashes)
            with tempfile.TemporaryDirectory() as temp:
                self.assertEqual(audit.verified_files(z, spec, Path(temp)), result)
                self.assertEqual((Path(temp) / spec["files"][0]).read_bytes(), contents[0])
            with self.assertRaisesRegex(ValueError, "unverified demo file"):
                audit.verified_files(z, dict(spec, checkpoint_sha="0"*64))

    def test_history_and_failure_handling(self):
        # ContourCraft emits two history states and an initial collision count.
        data = dict(pred=[[[0., 1., 2.]]] * 4, obstacle=[[[1., 2., 3.]]] * 4,
                    metrics={"ncoll": [5, 3, 1], "fail_reason": "SUCCESS"})
        stats = audit.summarize(data, 2, 5)
        self.assertEqual(stats["ms_per_predicted_step"], 2.5)
        self.assertEqual(stats["peak_predicted_intersections"], 3)
        self.assertEqual(stats["initial_intersections"], 5)
        data["metrics"]["hood_time"] = [.5, 1.5]
        self.assertEqual(audit.summarize(data, 2, 5)["forward_cuda_ms"]["median"], 1.)
        for bad in ([.5], [-.5, 1.], [.5, float("inf")]):
            data["metrics"]["hood_time"] = bad
            with self.assertRaises(ValueError):
                audit.summarize(data, 2, 5)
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
            self.assertGreater(result["max_velocity_error_m_s"], 0.)
            self.assertGreater(result["max_total_energy_error_J"], 0.)
            self.assertTrue(math.isfinite(result["reference"]["final_total_J"]))
            frames[-1]["state"]["pieces"][0]["uv"][0][0] += .0005
            write()
            self.assertIn("unmatched uv", self.bench("compare", source, candidate, check=False).stderr)
            frames.pop()
            write()
            self.assertIn("short candidate", self.bench("compare", source, candidate, check=False).stderr)

    def test_seam_reconstruction_and_missing_history(self):
        trace = self.bench("capture", "jersey", "stitched", "2", ".05").stdout
        rows = [json.loads(line) for line in trace.splitlines()]
        with tempfile.TemporaryDirectory() as tmp:
            source, candidate = Path(tmp) / "native", Path(tmp) / "candidate"
            source.write_text(trace)

            def compare(check=True):
                candidate.write_text("".join(json.dumps(row) + "\n" for row in rows))
                return self.bench("compare", source, candidate, check=check)

            upper = rows[-1]["state"]["pieces"][1]
            for point in upper["p"]:
                point[1] += .003
            result = json.loads(compare().stdout)
            self.assertEqual(result["seam_sample_count"], 2)
            self.assertGreater(result["max_seam_extension_error_m"], .002)
            self.assertIsNone(result["end_to_end_saving_ms_per_step"])
            self.assertIsNone(result["candidate"]["fallback_rate"])
            self.assertEqual(result["reference"]["work_checked_steps"], 2)
            saved = upper.pop("relaxedStrain")
            self.assertIn("invalid strain history", compare(False).stderr)
            upper["relaxedStrain"] = saved
            rows[-1]["state"]["seams"][0]["a"]["uv"][0] += .001
            self.assertIn("unmatched seam", compare(False).stderr)

    def test_input_motion_and_inclusive_cost_accounting(self):
        # Synthetic timing inputs exercise arithmetic only, never model evidence.
        trace = self.bench("capture", "jersey", "sweep", "3", ".05").stdout
        rows = [json.loads(line) for line in trace.splitlines()]
        with tempfile.TemporaryDirectory() as tmp:
            source, candidate = Path(tmp) / "native", Path(tmp) / "candidate"

            def write(path):
                path.write_text("".join(json.dumps(row) + "\n" for row in rows))

            for row in rows[1:]:
                row.update(elapsed_ms=10, profile=dict(native=10, graph=0, transfer=0, inference=0,
                           correction=0, fallback=0, fell_back=False, render=2))
            write(source)
            for row in rows[1:]:
                reject = row["frame"] == 2
                row.update(elapsed_ms=5+10*reject, profile=dict(native=0, graph=1, transfer=1,
                           inference=2, correction=1, fallback=10*reject, fell_back=reject, render=3))
            write(candidate)
            stats = json.loads(self.bench("compare", source, candidate).stdout)
            self.assertAlmostEqual(stats["candidate"]["fallback_rate"], 1/3)
            self.assertEqual(stats["candidate"]["stages_ms"]["end_to_end"]["p99"], 18)
            self.assertAlmostEqual(stats["end_to_end_saving_ms_per_step"], 2/3)
            rows[-1]["profile"]["transfer"] = 100
            write(candidate)
            self.assertIn("inconsistent stage timings", self.bench("compare", source, candidate, check=False).stderr)
            rows[-1].pop("profile")
            write(candidate)
            self.assertIn("incomplete stage timings", self.bench("compare", source, candidate, check=False).stderr)
            rows[-1]["motion"]["current"][0] += .01
            write(candidate)
            self.assertIn("unmatched experiment", self.bench("compare", source, candidate, check=False).stderr)
