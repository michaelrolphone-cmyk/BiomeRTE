import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).resolve().parents[1] / "providers/mac-storage/volumes.py"
spec = importlib.util.spec_from_file_location("mac_volume_reservation", path)
volume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(volume)

class Reservation(unittest.TestCase):
    def test_legacy_and_owner_config(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)/"volume.json"
            self.assertEqual(volume.workspace_reservation(state), 98*volume.GIB)
            state.write_text(json.dumps({"workspace_uuid":"existing"}))
            self.assertEqual(volume.workspace_reservation(state), 98*volume.GIB)
            state.write_text(json.dumps({"workspace_uuid":"existing","workspace_bytes":23*volume.GIB}))
            self.assertEqual(volume.workspace_reservation(state),23*volume.GIB)
    def test_invalid_reservation(self):
        with tempfile.TemporaryDirectory() as temp:
            state=Path(temp)/"volume.json"
            for value in [False,0,513,"23g"]:
                state.write_text(json.dumps({"workspace_bytes":value}))
                with self.assertRaises(ValueError):
                    volume.workspace_reservation(state)

if __name__ == "__main__": unittest.main()
