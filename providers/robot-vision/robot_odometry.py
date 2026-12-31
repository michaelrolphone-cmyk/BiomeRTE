"""One body-frame delta per observation from calibrated actuator telemetry."""
import copy
import math
import threading
import time


def local_delta(old, new):
    x, y = new[0] - old[0], new[1] - old[1]
    c, s = math.cos(old[2]), math.sin(old[2])
    return [c*x + s*y, -s*x + c*y, math.remainder(new[2] - old[2], 2*math.pi)]


class RobotOdometry:
    def __init__(self, locomotion):
        self.model = locomotion
        self.lock = threading.RLock()
        self.tick = self.control = None
        self.last_neutral = None
        self.wheel_origin = 0
        self.sequence = 0
        self.value = {"availability": "unavailable", "continuity": False,
                      "reason": "awaiting_calibrated_odometry", "sequence": 0, "source": None,
                      "epoch": None, "body_pose": None, "delta_body_pose": None, "covariance": None}

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(self.value)

    def _record(self, pose, epoch, source, observed, covariance=None):
        if source == "applied_pulse_model":
            epoch = (*epoch, self.wheel_origin)
        same = self.value.get("epoch") == list(epoch) and self.value["availability"] == "available"
        delta = local_delta(self.value["body_pose"], pose) if same else None
        self.sequence += 1
        self.value = {"availability": "available", "sequence": self.sequence, "epoch": list(epoch),
                      "source": source, "body_pose": pose, "delta_body_pose": delta,
                      "covariance": covariance, "continuity": same, "observed_monotonic_s": observed}

    def observe(self, packet, observed=None):
        motion = packet.get("spider_motion")
        if not isinstance(motion, dict) or "servo_odometry" not in motion:
            return
        odom = motion["servo_odometry"]
        epoch = (packet.get("receiver_id"), packet.get("boot_id"), motion.get("session"),
                 odom.get("origin_epoch"), odom.get("calibration_revision"))
        tick = packet.get("capture_monotonic_us")
        if type(tick) is not int or None in epoch:
            return
        with self.lock:
            if self.tick and self.tick[0] == epoch and tick <= self.tick[1]:
                return
            self.tick = (epoch, tick)
            xyz = [odom.get(k) for k in ("x_mm", "y_mm", "heading_rad")]
            if (odom.get("calibration_valid") is not True or odom.get("continuous_from_origin") is not True
                    or any(type(x) not in (float, int) or not math.isfinite(x) for x in xyz)):
                self.value.update(availability="unavailable", continuity=False, reason="servo_odometry_discontinuous")
                return
            # Firmware reports cumulative pose even if intermediate ticks were dropped.
            # A whole-cycle slip covariance cannot be assigned to a partial-cycle delta.
            self._record([xyz[0]/1000, xyz[1]/1000, xyz[2]], epoch, "servo_targets_assumed_stance",
                         time.monotonic() if observed is None else observed, odom.get("covariance"))
            self.value["latest_firmware_delta"] = copy.deepcopy(odom.get("latest_body_delta"))
            self.value["slip_model"] = copy.deepcopy(self.model.get("slip_model"))

    def applied(self, event, now):
        if not self.model.get("kind", "").startswith("wheeled"):
            return
        with self.lock:
            if event.get("type") == "gap" or (event.get("type") == "state" and not event.get("ready")):
                self.control = None
                self.value.update(availability="unavailable", continuity=False, reason="control_gap")
                return
            if event.get("stage") != "applied":
                return
            epoch = tuple(event.get(k) for k in ("authority", "epoch", "generation"))
            seq, mask, timestamp = (event.get(k) for k in ("sequence", "commanded_mask", "provider_received_utc_ms"))
            if (None in epoch or type(seq) is not int or type(mask) is not int or not 0 <= mask < 64
                    or type(timestamp) not in (int, float) or not math.isfinite(timestamp)):
                return
            old = self.control
            if old and epoch == old[0] and seq <= old[1]:
                return
            self.last_neutral = now if mask == 0 else None
            if not old or old[0] != epoch or old[1] + 1 != seq or timestamp < old[3]:
                self.value.update(availability="unavailable", continuity=False, reason="awaiting_control_baseline")
                self.control = (epoch, seq, mask, timestamp)
                if mask == 0:
                    self._record([0., 0., 0.], epoch, "applied_pulse_model", now)
                return
            if mask == old[2]:
                self.control = (epoch, seq, mask, old[3])
                return
            self.control = (epoch, seq, mask, timestamp)
            if self.model.get("kind") == "wheeled_diff":
                if old[2] == 0:
                    return
                rows = self.model.get("output_pulses", {}).get(str(old[2]), [])
                duration_ms = timestamp-old[3]
                measurement = next((m for m in rows if m.get("qualification") == "measured"
                                    and m["min_ms"] <= duration_ms <= m["max_ms"]), None)
                if measurement is None or self.value.get("availability") != "available":
                    self.value.update(availability="unavailable",continuity=False,reason="pulse_measurement_required")
                    return
                x,y,yaw = self.value["body_pose"]
                dx,dy,dh = measurement["delta_body_pose"]
                c,s = math.cos(yaw),math.sin(yaw)
                self._record([x+c*dx-s*dy,y+s*dx+c*dy,yaw+dh],epoch,"applied_pulse_model",now,
                             measurement.get("covariance"))
                return
            drive = old[2] & 3
            if not drive:
                return
            direction = {1: "forward", 2: "reverse"}.get(drive)
            duration = timestamp-old[3]
            rows = self.model.get("distance_per_pulse_m", {}).get(direction, {})
            # Buckets have measured duration ranges. Never extrapolate.
            bucket = next((v for v in rows.values() if v["min_ms"] <= duration <= v["max_ms"]), None)
            steer = old[2] & 12
            side = {4: "left", 8: "right"}.get(steer)
            radius = self.model.get("turn_radius_m", {}).get(side, {}).get("value")
            if not bucket or self.value["availability"] != "available" or (steer and not radius):
                self.value.update(availability="unavailable", continuity=False, reason="pulse_measurement_required")
                return
            d = bucket["value"] * (1 if drive == 1 else -1)
            yaw = d/radius * (1 if side == "left" else -1) if steer else 0.
            x, y, h = self.value["body_pose"]
            if yaw:
                x += d/yaw*(math.sin(h+yaw) - math.sin(h))
                y += d/yaw*(math.cos(h) - math.cos(h+yaw))
            else:
                x += d*math.cos(h)
                y += d*math.sin(h)
            self._record([x, y, h+yaw], epoch, "applied_pulse_model", now, None if steer else bucket.get("covariance"))

    def reset_wheeled_origin(self, after):
        """Zero this model only on fresh applied neutral from the same control epoch."""
        with self.lock:
            if (self.control is None or self.control[2] != 0 or self.last_neutral is None
                    or not after <= self.last_neutral <= time.monotonic()
                    or self.value.get("availability") != "available"
                    or self.value.get("source") != "applied_pulse_model"):
                return False
            self.wheel_origin += 1
            self._record([0.,0.,0.], self.control[0], "applied_pulse_model", self.last_neutral)
            return True
