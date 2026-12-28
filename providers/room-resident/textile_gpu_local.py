"""Optional trusted local Metal peer for renderer-owned intervals.

The manifest and SHA-named executable are installed by the owner. No API
packet supplies a binary, path, device preference, budget or benchmark.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import threading

from textile_session import Channel, SessionUnavailable


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def eligible(manifest, memory, machine):
    """The qualification is bound to the exact code closure and host model."""
    try:
        device = manifest["metal"]
        if not isinstance(device, dict):
            return None
        q = device["qualification"]
        if not isinstance(q, dict):
            return None
        files = manifest["files"]
        digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        # This adapter speaks ordered candidate packets only. None of the
        # variational Metal arithmetic probes passed shell parity.
        if (device.get("protocol", "candidates-v1") != "candidates-v1" or
                q.get("protocol", "candidates-v1") != "candidates-v1" or
                device["machine"] != machine or not machine or
                device["kernel"] != manifest["kernel"] or digest != q["kernel"] or
                digest != manifest["kernel"] or "textile_gpu.mjs" not in files or
                device["source_sha256"] != files["native/textile_gpu/candidates.cpp"] or
                not re.fullmatch("[a-f0-9]{64}", device["sha256"]) or
                device["sha256"] != q["sha256"] or q["ordered_exact"] is not True or
                type(device["buffer_bytes"]) is not int or
                not 0 < device["buffer_bytes"] <= min(memory // 4, 64 << 20)):
            return None
        if not all(positive(q[k]) for k in ("metal_wall_ms", "cpu_wall_ms", "accepted_seconds")):
            return None
        if q["metal_wall_ms"] >= q["cpu_wall_ms"]:
            return None
        return device
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def machine_name():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return None
    return subprocess.check_output(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"],
                                   text=True, timeout=2).strip()


def local_preferred(spec, rental):
    """Only comparable end-to-end measurements can displace a local winner."""
    if not spec:
        return False
    try:
        local = spec["qualification"]
        if (rental["kernel"] != local["kernel"] or rental["ordered_exact"] is not True
                or not positive(rental["owner_wall_ms"]) or not positive(rental["accepted_seconds"])
                or not rental["workload"] or rental["workload"] != local["workload"]):
            return True
        return (local["metal_wall_ms"] / local["accepted_seconds"] <=
                rental["owner_wall_ms"] / rental["accepted_seconds"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return True


class MetalChannel(Channel):
    """No SSH or rental lease. The worker still uses ordinary batch custody."""
    def __init__(self, source, catalog, spec, idle, *, memory_bytes, timeout):
        self.idle = idle
        self.stopped = threading.Event()
        self.device = None
        node = shutil.which("node") or ("/usr/local/bin/node" if Path("/usr/local/bin/node").is_file() else None)
        if not node or not idle():
            raise SessionUnavailable("Local device busy or unavailable")
        folder = Path(catalog) / "gpu"
        binary = folder / spec["sha256"]
        mode = binary.lstat().st_mode
        if (not stat.S_ISREG(mode) or mode & 0o022 or not mode & 0o111 or folder.is_symlink() or
                hashlib.sha256(binary.read_bytes()).hexdigest() != spec["sha256"]):
            raise SessionUnavailable("Unverified Metal executable")
        self.device = subprocess.Popen(["/usr/bin/nice", "-n", "19", str(binary)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin", "TEXTILE_GPU_BUFFER_BYTES": str(spec["buffer_bytes"])})
        try:
            fds = self.device.stdout.fileno(), self.device.stdin.fileno()
            super().__init__([node, str(Path(source)/"textile_session_worker.mjs")],
                memory_bytes=memory_bytes, timeout=timeout, pass_fds=fds,
                device_env=dict(TEXTILE_GPU_DEVICE="metal", TEXTILE_GPU_POLICY="auto",
                                TEXTILE_GPU_READ_FD=str(fds[0]), TEXTILE_GPU_WRITE_FD=str(fds[1])))
        except BaseException:
            self._stop_device()
            raise
        finally:
            self.device.stdin.close()
            self.device.stdout.close()
        self.placement_limits = {"device": "metal", "bufferBytes": spec["buffer_bytes"]}
        threading.Thread(target=self._watch, daemon=True).start()

    def current(self):
        return (not self.stopped.is_set() and self.device.poll() is None and
                self.proc.poll() is None and self.idle())

    def _stop_device(self):
        self.stopped.set()
        if self.device.poll() is None:
            self.device.kill()
        self.device.wait()

    def _watch(self):
        try:
            while not self.stopped.wait(.25) and self.current():
                pass
        finally:
            self._stop_device()

    def call(self, q):
        if not self.current():
            raise SessionUnavailable("Metal preempted")
        r = super().call(q)
        if not self.current():
            raise SessionUnavailable("Local demand changed before acceptance")
        return r

    def close(self):
        self._stop_device()
        super().close()
