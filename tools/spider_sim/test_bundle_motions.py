import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from bundle_motions import bundle


class BundleTests(unittest.TestCase):
    def test_failed_run_cannot_bundle_a_stale_successful_bank(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stem = root / "complete"
            stem.with_suffix(".mb01").write_bytes(b"stale bank must remain excluded")
            stem.with_suffix(".qualification.json").write_text(json.dumps({
                "passed": False, "exported": False,
                "coverage": {"complete_motion_set": True}}))
            stem.with_suffix(".candidate.json").write_text('{"qualified": false, "programs": {}}')
            output = root / "evidence.zip"
            result = bundle(stem, [], output)
            self.assertFalse(result["qualification_passed"])
            with zipfile.ZipFile(output) as archive:
                self.assertNotIn("bank/motions.mb01", archive.namelist())
                self.assertIn("bank/unqualified-candidate.json", archive.namelist())
                manifest = json.loads(archive.read("manifest.json"))
                for name, entry in manifest["files"].items():
                    self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), entry["sha256"])

    def test_changed_export_bytes_reject_packaging(self):
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "complete"
            stem.with_suffix(".mb01").write_bytes(b"changed")
            stem.with_suffix(".qualification.json").write_text(json.dumps({
                "passed": True, "exported": True,
                "artifact_sha256": hashlib.sha256(b"accepted").hexdigest()}))
            with self.assertRaisesRegex(ValueError, "do not match"):
                bundle(stem, [], Path(tmp) / "must-not-exist.zip")
            self.assertFalse((Path(tmp) / "must-not-exist.zip").exists())

    def test_selection_and_rejected_trials_are_retained_with_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stem = root / "complete"
            fingerprint = {"physics.py": "evaluated-source"}
            stem.with_suffix(".qualification.json").write_text(json.dumps({
                "passed": False, "exported": False,
                "qualification_source": fingerprint,
                "runtime_versions": {"python": "3.12.1"}}))
            stem.with_suffix(".candidate.json").write_text('{"qualified": false, "programs": {}}')
            run = root / "selected-run"
            run.mkdir()
            (run / "selection.json").write_text('{"kind":"bounded-selection"}')
            (run / "historical-training-state.json").write_text('{"generation":12}')
            (run / "selection-all-attempts.json.gz").write_bytes(b"preserved attempts")
            trials = root / "diagnostics"
            (trials / "rejected").mkdir(parents=True)
            (trials / "rejected" / "trial.json").write_text('{"passed":false}')
            output = root / "evidence.zip"
            bundle(stem, [run], output, evidence=[trials])
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(archive.read("training/1-selected-run/selection.json"),
                                 (run / "selection.json").read_bytes())
                self.assertIn("training/1-selected-run/historical-training-state.json", archive.namelist())
                self.assertIn("training/1-selected-run/selection-all-attempts.json.gz", archive.namelist())
                self.assertEqual(archive.read("evidence/1-diagnostics/rejected/trial.json"),
                                 b'{"passed":false}')
                manifest = json.loads(archive.read("manifest.json"))
                self.assertEqual(manifest["qualification_source"], fingerprint)
                self.assertEqual(manifest["source_revision_role"], "packaging checkout")
                for name, entry in manifest["files"].items():
                    self.assertEqual(len(archive.read(name)), entry["bytes"])
                    self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), entry["sha256"])

    def test_selected_directory_does_not_follow_an_external_evidence_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stem = root / "complete"
            stem.with_suffix(".qualification.json").write_text('{"passed":false,"exported":false}')
            stem.with_suffix(".candidate.json").write_text('{"qualified":false,"programs":{}}')
            external = root / "unselected.txt"
            external.write_text("not selected for this bundle")
            evidence = root / "selected"
            evidence.mkdir()
            (evidence / "link.txt").symlink_to(external)
            output = root / "must-not-exist.zip"
            with self.assertRaisesRegex(ValueError, "escapes"):
                bundle(stem, [], output, evidence=[evidence])
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
