"""Native inventory and actual device ticks survive the shared leased vision router."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from biomerte.stream_router import Session, frame
from rover_wire import envelope
from test_stream_sequence_recovery import grant


class SpiderVisionLaneTests(unittest.TestCase):
    def test_bootstrap_manifest_then_camera_and_actuator_ticks(self):
        binding = grant()
        router = Session(binding)
        records = [
            {"type": "sensor_manifest", "revision": "rig-a", "sensors": []},
            {"type": "sensor_tick", "frame_id": "imu:1", "map_revision": 0,
             "receive_decode_timestamp": "2026-11-29T20:00:00Z", "camera_id": "rear"},
            {"type": "sensor_tick", "frame_id": "actuator:2", "map_revision": 0,
             "sensor_packet": {"spider_motion": {"actuator_ready": True}}},
        ]
        for sequence, record in enumerate(records):
            record.update(sequence=sequence, authority=binding["authority"],
                          generation=binding["generation"], epoch=binding["epoch"])
            wire = envelope(record, binding["resource"])
            decoded, payload = router.check("provider", "vision", frame(wire, b""))
            self.assertEqual(decoded["type"], record["type"])
            self.assertEqual(payload, b"")
            self.assertIsNone(decoded["source_timestamp"])
            self.assertEqual(decoded["processing_timestamp"], record.get("receive_decode_timestamp"))
