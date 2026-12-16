"""Read-only battery evidence from an authenticated robot output stream."""
from dataclasses import dataclass
import math
import time


CONTRACT = 'device.outputs.stream:1'


@dataclass(frozen=True)
class BatterySample:
    fence: tuple
    sequence: int
    observed_at: float
    monotonic_start: float
    percent: float


class OutputBattery:
    """Passive observer of the enrolled output stream, independent of navigation custody."""
    def __init__(self, rover, robot_id, resource):
        self.rover, self.robot_id, self.resource = rover, robot_id, resource
        self.battery_sample = None
        self.battery_connected = False

    def battery_fence(self):
        grant = self.rover.descriptors.get(CONTRACT, {})
        if grant.get('resource', self.resource) == self.resource:
            fence = tuple(grant.get(k) for k in ('authority', 'epoch', 'generation'))
            if None not in fence:
                return fence
        return None

    def observe(self, meta):
        level = meta.get('battery_percent')
        if meta.get('type') != 'ack' or type(level) not in (int, float) or not 0 <= level <= 100:
            return
        if meta.get('robot_id', self.robot_id) != self.robot_id or meta.get('resource', self.resource) != self.resource:
            return
        fence = self.battery_fence()
        if not self.rover.control_ready or fence is None or fence != tuple(
                meta.get(k) for k in ('authority', 'epoch', 'generation')):
            return
        sequence = meta.get('sequence')
        previous = self.battery_sample
        if type(sequence) is not int or (previous and previous.fence == fence and sequence <= previous.sequence):
            return
        # The ACK's sequence proves message order, not the age of a cached gauge.
        sampled = meta.get('battery_observed_at')
        now = time.time()
        if type(sampled) not in (float, int) or not math.isfinite(sampled) or not 0 < sampled <= now:
            return
        if previous and sampled < previous.observed_at:
            return
        self.battery_sample = BatterySample(fence, sequence, sampled,
                                            time.monotonic() - (now - sampled), level)
        self.battery_connected = True

    def battery_status(self, max_age=5):
        sample = self.battery_sample
        fresh = (sample is not None and self.battery_connected and self.rover.control_ready and
                 sample.fence == self.battery_fence() and
                 0 <= time.time() - sample.observed_at < max_age and
                 0 <= time.monotonic() - sample.monotonic_start < max_age)
        return {'robot_id': self.robot_id, 'resource': self.resource,
                'percent': sample.percent if fresh else None,
                'observed_at': sample.observed_at if sample else None,
                'valid_until': sample.observed_at + max_age if fresh else None}
