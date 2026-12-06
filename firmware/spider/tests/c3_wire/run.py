"""Pass real C3-serialized samples through both Rover ingress validators."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

project = Path(__file__).resolve().parents[2]
provider = project.parents[1] / "providers" / "robot-vision"
sys.path.insert(0, str(provider))
from capture_packet import validate_packet
from rear_sensor_push import validate_packet as validate_rear
from sensor_profile import profile_packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arduinojson", type=Path,
                        default=project / ".pio/libdeps/spider-sensors-c3/ArduinoJson/src")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "emit"
        subprocess.run(["c++", "-std=c++11", "-Wall", "-Wextra", "-Werror",
                        "-I", str(args.arduinojson), "-I", str(project / "src"),
                        str(Path(__file__).with_name("emit.cpp")), "-o", str(exe)], check=True)
        samples = subprocess.check_output([exe], text=True).splitlines()
    assert len(samples) == 4
    rig = json.loads((provider / "spider-body-model.json").read_text())["rig"]
    for index, line in enumerate(samples):
        packet = json.loads(line)
        validate_packet(packet, allow_sensor_tick=True)
        validate_rear(packet, "spider-sensor-fixture")
        assert packet["camera_id"] == "rear" and packet["image_available"] is False
        assert not {"width", "height", "spider_motion", "ultrasonic"} & packet.keys()
        grid, = packet["lidar"]["sensors"]
        assert grid["id"] == "spider-tof-1"
        mapped, = profile_packet(rig, packet)["lidar"]["sensors"]
        assert mapped["id"] == "front"
        assert grid["valid"] is (index == 0)
        if index == 0:
            assert grid["distance_mm"] == list(range(1000, 1064))
            assert grid["target_status"] == [5] * 64
            assert grid["age_ms"] == 10
        else:
            assert "distance_mm" not in grid and "target_status" not in grid
    print("C3 sensor wire: both validators, forward profile, fresh/stale/future/absent passed")


if __name__ == "__main__":
    main()
