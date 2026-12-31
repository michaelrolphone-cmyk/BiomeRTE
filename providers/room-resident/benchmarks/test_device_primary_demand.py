import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from device_interval_guard import PrimaryDemand


class DemandTests(unittest.TestCase):
    def test_current_inference_preempts_and_finished_allows(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "receipt.json"
            p.write_text(json.dumps({"workerPid": 333, "status": "complete"}))
            guard = PrimaryDemand(Path(d), {333})
            guard.check()
            p.write_text(json.dumps({"workerPid": 333, "status": "running"}))
            with self.assertRaisesRegex(RuntimeError, "Primary inference demand"):
                guard.check()
            p.write_text(json.dumps({"workerPid": 333, "status": "complete"}))
            guard.check()
            p.write_text(json.dumps({"workerPid": 332, "status": "running"}))
            guard.check()

if __name__ == "__main__":
    unittest.main()
