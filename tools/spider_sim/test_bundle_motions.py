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


if __name__ == "__main__":
    unittest.main()
