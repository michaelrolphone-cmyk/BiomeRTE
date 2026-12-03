import concurrent.futures
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sensor_board_status import SensorBoardStatus


class SensorBoardStatusTests(unittest.TestCase):
    def test_concurrent_receivers_preserve_each_others_last_seen_across_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            for name, identity in (("sensor-push.json", "a"), ("rear-sensor-push.json", "b")):
                (path / name).write_text(json.dumps({"receiver_id": identity, "token": "private"}))
            front, rear = SensorBoardStatus(path), SensorBoardStatus(path)
            cold = front.write({}, {"state": "listening", "packets": 0})
            self.assertEqual(cold["boards"], {
                "a": {"camera_role": "front", "last_seen_at": None},
                "b": {"camera_role": "rear", "last_seen_at": None},
            })
            with patch("sensor_board_status.time.time", side_effect=[10., 12.]):
                front.observe("a")
                rear.observe("b")
            with concurrent.futures.ThreadPoolExecutor() as pool:
                writes = [pool.submit(front.write, front.observed, {"packets": 2}),
                          pool.submit(rear.write, rear.observed)]
                for write in writes:
                    write.result()
            front.write({"a": 9.}, {"packets": 3})
            saved = json.loads(front.path.read_text())
            self.assertEqual(saved["packets"], 3)
            self.assertNotIn("private", front.path.read_text())
            self.assertEqual(saved["boards"]["a"]["last_seen_at"], 10.)
            self.assertEqual(saved["boards"]["b"]["last_seen_at"], 12.)
            restarted = SensorBoardStatus(path)
            self.assertEqual(restarted.write({}, {"packets": 0})["boards"], saved["boards"])
            (path / "sensor-push.json").write_text('{"receiver_id":"replacement"}')
            rebound = SensorBoardStatus(path).write({}, {"packets": 0})["boards"]
            self.assertNotIn("a", rebound)
            self.assertIsNone(rebound["replacement"]["last_seen_at"])
