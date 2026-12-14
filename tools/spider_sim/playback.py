"""Deterministic GPIO-target replay of the firmware MotionEngine.

This models target interpolation, not sensed joint positions. Transport leases
are assumed to be renewed. Tests compare the implementation with the actual
C++ engine, including late ticks and its four-frame catch-up limit.
"""

import math


STAND = (60, 90, 90, 120, 120, 90, 90, 60)
LOW = (30, 39, 45, 45, 34, 45, 45, 30)
HIGH = (135, 135, 141, 150, 150, 135, 135, 135)
STATES = {"idle": 0, "walking": 1, "posing": 2, "returning": 3}


def validate_program(program):
    """Check the GPIO/time part of MB01; the packer also checks action names."""
    rows, loop = program["frames"], program.get("loop", 0)
    if not 1 <= len(rows) <= 255 or type(loop) is not int or not 0 <= loop < len(rows):
        raise ValueError("invalid program length or loop")
    for row in rows:
        if (len(row) != 9 or any(type(v) is not int for v in row)
                or not 20 <= row[8] <= 5000
                or any(not lo <= v <= hi for lo, v, hi in zip(LOW, row, HIGH))):
            raise ValueError("invalid GPIO target or duration")
    return rows, loop


def duration_ms(program, cycles=1):
    rows, loop = validate_program(program)
    if type(cycles) is not int or cycles < 1:
        raise ValueError("cycles must be a positive integer")
    return sum(row[8] for row in rows) + (cycles - 1) * sum(row[8] for row in rows[loop:])


def _program(q, loop=0, frame_ms=20):
    import numpy as np
    return {"frames": [row + [frame_ms] for row in np.rint(q).astype(int).tolist()],
            "loop": loop, "frame_ms": frame_ms}


def forward_program(robot, params, frame_ms=20):
    """One quantized cycle plus the generator's one-time 240 ms introduction."""
    from gaits import HZ, targets

    params = dict(params)
    if frame_ms not in (20, 40):
        raise ValueError("frame_ms must explicitly select 20 or 40")
    stride = frame_ms * HZ // 1000
    ticks = round(params["period_s"] * 1000 / frame_ms)
    params["period_s"] = ticks * frame_ms / 1000
    intro = 240 // frame_ms
    return _program(targets(robot, params, (ticks + intro) * stride)[::stride], intro, frame_ms)


def maneuver_program(robot, name, params, frame_ms=20):
    """Use the same skill waveform for training, qualification, and MB01."""
    import numpy as np
    from gaits import PLANT, HZ
    from maneuvers import gait

    direction = {"turn_left": "ccw", "turn_right": "cw", "shift_left": "left",
                 "shift_right": "right", "backward": "back"}.get(name, name)
    if frame_ms not in (20, 40):
        raise ValueError("frame_ms must explicitly select 20 or 40")
    stride = frame_ms * HZ // 1000
    params = dict(params)
    if direction != "jump":
        params["period"] = round(params["period"] * 1000 / frame_ms) * frame_ms / 1000
    q = gait(direction, params, cycles=2)
    intro = 0 if direction == "jump" else int(np.ceil(len(q) * .13 / stride)) * stride
    if direction != "jump":
        q = q[:len(q) // 2 + intro]
    gpio = np.tile(PLANT, (len(q), 1))
    for i, leg in enumerate(robot["legs"]):
        hip, knee = leg["channels"]
        gpio[:, hip] += q[:, 2 * i]
        gpio[:, knee] += leg["lift_sign"] * q[:, 2 * i + 1]
    return _program(gpio[::stride], intro // stride, frame_ms)


def _divide(numerator, denominator):
    # C++ integer division truncates toward zero, unlike Python // for negatives.
    return (1 if numerator >= 0 else -1) * (abs(numerator) // denominator)


class RuntimePlayback:
    def __init__(self, program, *, repeat=True, cycles=None, start_angles=STAND):
        rows, self.loop = validate_program(program)
        if cycles is not None and (type(cycles) is not int or cycles < 1 or not repeat):
            raise ValueError("bounded cycles require repeating walking playback")
        if len(start_angles) != 8 or any(type(v) is not int or not 1 <= v <= 180 for v in start_angles):
            raise ValueError("invalid starting GPIO targets")
        self.frames = [list(row) for row in rows]
        self.angles = list(start_angles)
        self.origin = self.angles.copy()
        self.frame = self.started = self.completed_cycles = self.now = 0
        self.state = "walking" if repeat else "posing"
        self.learned = True
        self.cycles = cycles

    def _begin(self, now):
        self.origin = self.angles.copy()
        self.started = now

    def stop(self, now):
        """Begin the firmware's compiled 500 ms return to stand."""
        if self.state == "returning" or (self.state == "idle" and not self.learned):
            return
        self.frames = [list(STAND) + [500]]
        self.frame = 0
        self.state = "returning"
        self.learned = False
        self._begin(now)

    def tick(self, now):
        if type(now) is not int or now < self.now:
            raise ValueError("tick times must be increasing nonnegative integers")
        self.now = now
        if self.state == "idle":
            return self.snapshot()
        skipped = 0
        while True:
            key = self.frames[self.frame]
            elapsed = now - self.started
            if elapsed < key[8]:
                self.angles = [a + _divide((b - a) * elapsed, key[8])
                               for a, b in zip(self.origin, key[:8])]
                return self.snapshot()
            self.angles = key[:8].copy()
            self.frame += 1
            if self.frame == len(self.frames):
                if self.state != "walking":
                    self.state = "idle"
                    return self.snapshot()
                self.completed_cycles += 1
                if self.cycles is not None and self.completed_cycles == self.cycles:
                    self.stop(now)
                    return self.snapshot()
                self.frame = self.loop
            if not self.learned or skipped >= 3:
                self._begin(now)
                return self.snapshot()
            self._begin(self.started + key[8])
            skipped += 1

    def snapshot(self):
        return {"targets_deg": self.angles.copy(), "state": self.state,
                "keyframe": 255 if self.state == "idle" else self.frame,
                "completed_cycles": self.completed_cycles,
                "learned": self.learned and self.state != "idle"}


def sample_program(program, *, seconds=None, cycles=None, tick_ms=10,
                   tick_times_ms=None, start_angles=STAND, repeat=True,
                   include_return=True):
    """Replay from t=0 at actual GPIO-write ticks, returning targets and times.

    A finite named action holds its final pose. Bounded walks return to compiled
    stand; an unbounded walk needs seconds or explicit tick_times_ms. Set
    include_return=False to sample only the requested walking cycles. The first
    row is the unchanged start pose at t=0, before the first target is reached.
    """
    if type(tick_ms) is not int or tick_ms <= 0:
        raise ValueError("tick_ms must be a positive integer")
    if tick_times_ms is not None:
        if seconds is not None:
            raise ValueError("choose seconds or explicit tick times")
        times = list(tick_times_ms)
        if not times or times[0] != 0:
            raise ValueError("explicit tick times must start at zero")
    else:
        if seconds is None:
            if repeat and cycles is None:
                raise ValueError("repeating playback needs a duration or cycle count")
            end = duration_ms(program, cycles or 1)
            if repeat and include_return:
                end += 500
        else:
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("seconds must be finite and positive")
            end = round(seconds * 1000)
        times = list(range(0, end + 1, tick_ms))
        if times[-1] != end:
            times.append(end)
    runtime = RuntimePlayback(program, repeat=repeat, cycles=cycles, start_angles=start_angles)
    states = [runtime.tick(t) for t in times]
    return {"times_ms": times, "targets_deg": [s["targets_deg"] for s in states],
            "keyframes": [s["keyframe"] for s in states],
            "states": [s["state"] for s in states],
            "cycle_counts": [s["completed_cycles"] for s in states],
            "completed_cycles": runtime.completed_cycles,
            "final_state": runtime.state, "tick_ms": tick_ms,
            "position_source": "commanded_gpio_target"}
