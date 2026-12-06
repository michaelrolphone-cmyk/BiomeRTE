"""Bracket a head exposure with signed observations of the drive's physical output epoch."""
import hashlib
import hmac
import json
import math
import secrets
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from camera_telemetry import _NoRedirect


class ParkedGimbal:
    def __init__(self, settings):
        self.host = settings.get("drive_host", "rover-step-280f94.local")
        self.key = bytes.fromhex(settings["drive_state_key"]) if settings.get("drive_state_key") else None
        self.resource = "stepper.c3.146393940f28"
        self.http = build_opener(ProxyHandler({}), _NoRedirect())
        self.observation = self.anchor = self.last_target = None
        self.retry_after = 0.

    def read_drive(self):
        if self.key is None:
            raise ValueError("drive observation key unavailable")
        challenge = f"{int(time.time())}.{secrets.token_hex(16)}"
        def mac(data):
            return hmac.new(self.key, data.encode(), hashlib.sha256).hexdigest()
        req = Request(f"http://{self.host}/api/drive-state?challenge={challenge}",
                      headers={"Authorization": "RoverState " + mac("read:"+challenge), "Cache-Control":"no-store"})
        with self.http.open(req, timeout=.65) as response:
            raw = response.read(1025)
        if len(raw) > 1024:
            raise ValueError("oversized drive state")
        row = json.loads(raw)
        boot, epoch, mask = row["boot_id"], row["motion_epoch"], row["physical_mask"]
        if (row.get("resource") != self.resource or not isinstance(boot, str) or len(boot) != 32
                or any(c not in "0123456789abcdef" for c in boot) or type(epoch) is not int
                or epoch < 0 or type(mask) is not int or not 0 <= mask <= 15):
            raise ValueError("invalid drive state")
        proof = mac("\n".join(["drive-state-v1", challenge, self.resource, boot, str(epoch), str(mask)]))
        if not hmac.compare_digest(proof, row["proof"]):
            raise ValueError("unverified drive state")
        return boot, epoch, mask

    def sample(self):
        started = time.monotonic()
        try:
            value = self.read_drive()
        except (OSError, URLError, ValueError, TypeError, KeyError):
            self.retry_after = started + 1.
            return None
        sample = (value, started, time.monotonic())
        if self.observation is None or self.observation[0] != value or value[2]:
            self.anchor = None
            self.observation = sample
        return sample

    def surveyed(self, map_id, pose):
        sample = self.sample()
        if sample and not sample[0][2]:
            self.anchor = (map_id, sample[0], pose.copy())
            self.observation = sample
            self.last_target = None

    def bracket(self, map_id, angle, interval):
        """A preceding reply and a following request enclose the entire capture interval."""
        now = time.monotonic()
        if now < self.retry_after or interval[1] > now:
            return None
        # One read per new viewpoint and periodic checks at a held angle.
        if self.last_target and self.last_target[:2] == (map_id, angle) and now-self.last_target[2] < 1:
            return None
        self.last_target = map_id, angle, now
        before = self.observation
        after = self.sample()
        if (not before or not after or before[0] != after[0] or before[0][2] or
                before[2] > interval[0] or after[1] < interval[1]):
            return None
        pose = self.anchor[2] if self.anchor and self.anchor[:2] == (map_id, after[0]) else None
        return {"drive": after[0], "angles": angle, "pose": pose}

    def matched(self, map_id, proof, pose):
        if proof and self.observation and self.observation[0] == proof["drive"]:
            self.anchor = map_id, proof["drive"], pose.copy()
