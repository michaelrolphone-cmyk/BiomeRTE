import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "deploy/configuration/upgrade_signer.py"
spec = importlib.util.spec_from_file_location("configuration_signer_upgrade", SCRIPT)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class SignerUpgradeTests(unittest.TestCase):
    def test_retry_preserves_candidate_and_activation_requires_matching_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = base / "runtime"
            runtime.mkdir()
            (base / "private").mkdir()
            live = runtime / "provider.json"
            old = dict(provider="a" * 64, key_file="/config/provider.key", state_dir="/state/provider")
            live.write_text(json.dumps(old))
            try:
                stage = migration.upgrade(base)
                self.assertEqual(migration.upgrade(base), stage)
                self.assertFalse(stage["active"])
                self.assertNotEqual(stage["actor"], old["provider"])
                wrong = dict(authentication="machine_key", provider=old["provider"], actor=old["provider"])
                with self.assertRaisesRegex(ValueError, "receipt"):
                    migration.upgrade(base, True, wrong)
                self.assertEqual(json.loads(live.read_text()), old)
                proof = dict(wrong, actor=stage["actor"])
                self.assertTrue(migration.upgrade(base, True, proof)["active"])
                self.assertTrue(migration.upgrade(base, True, proof)["active"])
                active = json.loads(live.read_text())
                self.assertEqual(active, dict(old, key_file="/config/signer.key", actor=stage["actor"]))
                self.assertEqual(json.loads((base / "private/provider.before-signer.json").read_text()), old)
            finally:
                runtime.chmod(0o700)
