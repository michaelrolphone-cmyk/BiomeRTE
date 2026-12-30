"""Current renderer work custody, distinct from accepted sensory feedback."""
from contextlib import contextmanager
import subprocess
import math
import threading
import time

ACTIVE = frozenset(("loading", "preparing", "physical", "publishing"))


def process_cpu(pid):
    """Accumulated CPU of the exact browser tree, not the Room process group."""
    try:
        rows = {}
        for line in subprocess.check_output(
                ["ps", "-Ao", "pid=,ppid=,time="], text=True).splitlines():
            p, parent, stamp = line.split()
            days, sep, clock = stamp.rpartition("-")
            seconds = float(days) * 86400 if sep else 0
            for i, part in enumerate(reversed(clock.split(":"))):
                seconds += float(part) * 60 ** i
            rows[int(p)] = (int(parent), seconds)
        descendants = {pid}
        while True:
            expanded = descendants | {p for p, (parent, _) in rows.items()
                                      if parent in descendants}
            if expanded == descendants:
                break
            descendants = expanded
        return {p:rows[p][1] for p in descendants if p in rows}
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


class RendererProgress:
    def __init__(self):
        self.lock = threading.Lock()
        self.begin(None)

    def begin(self, session):
        with self.lock:
            self.session = session
            self.seq = -1
            self.phase = "starting"
            self.stage = ""
            self.at = 0
            self.started = 0
            self.cpu = None
            self.cpu_at = 0
            self.requests = 0
            self.frame_timing = None

    def record(self, payload, now=None):
        now = time.time() if now is None else now
        with self.lock:
            seq = payload.get("seq")
            phase = payload.get("phase")
            stage = payload.get("stage")
            if (not self.session or payload.get("session") != self.session
                    or type(seq) is not int or seq <= self.seq
                    or phase not in ACTIVE | {"idle", "error"}
                    or not isinstance(stage, str)):
                return False
            if self.phase not in ACTIVE or phase not in ACTIVE:
                self.started = now
            timing=payload.get('frameTiming')
            if isinstance(timing,dict):
                measured={k:v for k,v in timing.items() if isinstance(k,str) and type(v) in (int,float) and math.isfinite(v) and v>=0}
                if 'bodyClock' in measured and 'totalMs' in measured:self.frame_timing=measured
            self.seq, self.phase, self.stage, self.at = seq, phase, stage, now
            return True

    @contextmanager
    def request(self):
        with self.lock:
            session = self.session
            self.requests += 1
        try:
            yield
        finally:
            with self.lock:
                if self.session == session:
                    self.requests -= 1
                    self.at = time.time()

    def preserve(self, pid, now, horizon, sample=process_cpu):
        # Called only when the existing frame watchdog would restart.
        # A pending authenticated numerical request, a recent real phase
        # receipt, or actual browser-tree CPU progress is evidence of live
        # work, not a new accepted photograph or a successful cloth frame.
        with self.lock:
            if self.phase not in ACTIVE:
                return False
            session = self.session
            if self.requests or now - self.at <= horizon:
                return True
        cpu = sample(pid)
        with self.lock:
            if self.session != session or self.phase not in ACTIVE or cpu is None:
                return False
            previous = self.cpu
            self.cpu = cpu
            if previous is None or any(value>previous.get(p,0) for p,value in cpu.items()):
                self.cpu_at = now
                return True
            return False

    def snapshot(self, now=None):
        now = time.time() if now is None else now
        with self.lock:
            return dict(phase=self.phase, stage=self.stage,
                        working=self.phase in ACTIVE,
                        progressAgeSeconds=max(0, now-self.at) if self.at else None,
                        workSeconds=max(0, now-self.started) if self.started else 0,
                        outstandingRequests=self.requests,frameTiming=self.frame_timing,
                        cpuActivityAgeSeconds=max(0, now-self.cpu_at) if self.cpu_at else None)
