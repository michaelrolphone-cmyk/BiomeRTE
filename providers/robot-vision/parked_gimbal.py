"""Bracket a head exposure with signed observations of the drive's physical output epoch."""
import hashlib
import hmac
import json
from http.client import HTTPException
import secrets
import time
from threading import Lock, Thread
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
        self.latest = self.probe = None
        self.lock = Lock()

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
        except (OSError, URLError, HTTPException, ValueError, TypeError, KeyError):
            self.latest = None
            self.retry_after = time.monotonic() + 1.
            return None
        sample = self.latest = (value, started, time.monotonic())
        if self.observation is None or self.observation[0] != value or value[2]:
            self.anchor = None
            self.observation = sample
        return sample

    def baseline(self, map_id):
        # The C3 is optional. Resolving an offline .local host can outlast the
        # socket timeout. Neither a network read nor its lock belongs on Start.
        if not self.lock.acquire(blocking=False):
            return None, None
        try:
            sample = self.latest
            if not sample or time.monotonic() - sample[2] > 2.:
                return None, None
            anchor = self.anchor[2].copy() if self.anchor and self.anchor[:2] == (map_id, sample[0]) else None
            return sample, anchor
        finally:
            self.lock.release()

    def _prime(self):
        with self.lock:
            self.sample()

    def surveyed(self, map_id, pose):
        # The caller holds the graph lock after saving the survey anchor. A
        # drive probe can be stuck in DNS while holding its own lock; neither
        # that lock nor a new network read belongs on the zero acknowledgement.
        # Existing bracket proofs retain their anchor identity, so clearing it
        # also invalidates a capture that was being sampled during the reset.
        self.anchor = None
        self.last_target = None
        if not self.lock.acquire(blocking=False):
            return
        try:
            sample = self.latest
            if sample and 0 <= time.monotonic() - sample[2] <= 2. and not sample[0][2]:
                self.anchor = (map_id, sample[0], pose.copy())
                self.observation = sample
        finally:
            self.lock.release()

    def bracket(self, map_id, angle, interval):
        """A preceding reply and a following request enclose the entire capture interval."""
        if not self.lock.acquire(blocking=False):
            return None
        try:
            now = time.monotonic()
            if not self.anchor and (not self.latest or now-self.latest[2] > 2.):
                if self.key and now >= self.retry_after and not (self.probe and self.probe.is_alive()):
                    self.probe = Thread(target=self._prime, name="rover-drive-observation", daemon=True)
                    self.probe.start()
                return None
            return self._bracket(map_id, angle, interval)
        finally:
            self.lock.release()

    def _bracket(self, map_id, angle, interval):
        now = time.monotonic()
        if now < self.retry_after or interval[1] > now:
            return None
        # One read per new viewpoint and periodic checks at a held angle.
        if self.last_target and self.last_target[:2] == (map_id, angle) and now-self.last_target[2] < 1:
            if self.anchor and self.anchor[0] == map_id:
                return {"defer": True}
            return None
        self.last_target = map_id, angle, now
        before = self.observation
        after = self.sample()
        if (not before or not after or before[0] != after[0] or before[0][2] or
                before[2] > interval[0] or after[1] < interval[1]):
            return None
        anchor = self.anchor
        pose = anchor[2] if anchor and anchor[:2] == (map_id, after[0]) else None
        return {"drive": after[0], "angles": angle, "pose": pose, "anchor": anchor,
                "drive_bracket_s": (before[2], after[1])}

    def matched(self, map_id, proof, pose):
        with self.lock:
            if proof and self.observation and self.observation[0] == proof["drive"]:
                self.anchor = map_id, proof["drive"], pose.copy()
