"""Associate BNO085 rotation-vector reports with exposures on the same ESP clock."""
from collections import deque
import math
import threading


def _source(packet):
    value = packet.get("bno") or packet.get("bno085")
    if isinstance(value, dict) and value.get("schema") == "rover.bno085.v1":
        return value
    if isinstance(value, dict) and isinstance(value.get("game_rotation_wxyz"), dict):
        row = value["game_rotation_wxyz"]
        q = row.get("values")
        if not isinstance(q, list) or len(q) != 4:
            return None
        return {"ready": value.get("present") is True, "valid": row.get("valid"),
                "coordinate_frame": value.get("frame"), "report": "SH2_GAME_ROTATION_VECTOR",
                "quaternion": {**row, **dict(zip(("real", "i", "j", "k"), q))}}
    return None


def acceleration_vector(packet):
    value = packet.get("bno") or packet.get("bno085") or {}
    row = (value.get("accel_ms2") or value.get("acceleration_m_s2") or
           value.get("acceleration") or value.get("accelerometer"))
    if not isinstance(row, dict) or row.get("valid") is not True:
        return None
    tick, capture = row.get("observed_monotonic_us"), packet.get("capture_monotonic_us")
    if type(tick) is not int or type(capture) is not int or not 0 <= capture-tick <= 150000:
        return None
    return row.get("values") or [row.get(k) for k in ("x", "y", "z")]


def _identity(packet, source):
    # Tare, calibration and sensor resets can change the orientation reference.
    command = source.get("last_command")
    if not isinstance(command, dict):
        command = {}
    return (packet.get("receiver_id"), packet.get("boot_id"), source.get("resets"),
            command.get("command_id"), command.get("completed_monotonic_us"))


def observation(packet):
    source = _source(packet)
    if not source or source.get("valid") is not True or source.get("ready") is not True:
        return None
    report = source.get("quaternion")
    if not isinstance(report, dict):
        return None
    observed = report.get("observed_monotonic_us")
    captured = packet.get("capture_monotonic_us")
    if (report.get("valid") is not True or type(observed) is not int or type(captured) is not int
            or observed <= 0 or observed > captured or not packet.get("boot_id") or not packet.get("receiver_id")):
        return None
    quaternion = [report.get(key) for key in ("real", "i", "j", "k")]
    if (any(type(v) not in (float, int) or not math.isfinite(v) for v in quaternion)
            or abs(math.sqrt(sum(v*v for v in quaternion)) - 1.) > .01):
        return None
    return {"receiver_id": packet["receiver_id"], "boot_id": packet["boot_id"],
            "reference_epoch": _identity(packet, source), "observed_monotonic_us": observed,
            "report_sequence": report.get("sequence"), "quaternion_wxyz": quaternion,
            "product_part_number": (source.get("product") or {}).get("part_number"),
            "accuracy": report.get("accuracy"), "accuracy_rad": report.get("accuracy_rad"),
            "coordinate_frame": source.get("coordinate_frame"), "report": source.get("report", "SH2_ROTATION_VECTOR")}


class BnoCaptureHistory:
    def __init__(self):
        self.samples = deque(maxlen=64)
        self.lock = threading.Lock()

    def remember(self, packet):
        row = observation(packet)
        if row is None:
            return
        with self.lock:
            last = self.samples[-1] if self.samples else None
            if last and all(last[key] == row[key] for key in ("observed_monotonic_us", "reference_epoch")):
                return
            self.samples.append(row)

    def for_exposure(self, packet, max_age_s=.15):
        if not isinstance(packet, dict):
            return None
        source = _source(packet)
        capture = packet.get("capture_monotonic_us")
        if not source or source.get("ready") is not True or type(capture) is not int:
            return None
        epoch = _identity(packet, source)
        direct = observation(packet)
        with self.lock:
            cached = next((s for s in reversed(self.samples) if s["reference_epoch"] == epoch
                           and s["observed_monotonic_us"] <= capture), None)
        samples = [s for s in (direct, cached) if s is not None]
        if not samples:
            return None
        chosen = max(samples, key=lambda s: s["observed_monotonic_us"])
        age = (capture - chosen["observed_monotonic_us"]) / 1e6
        if age > max_age_s:
            return None
        return {**chosen, "frame_id": packet.get("frame_id"), "capture_age_s": age,
                "association": "same_capture" if chosen is direct else "causal_sensor_tick"}
