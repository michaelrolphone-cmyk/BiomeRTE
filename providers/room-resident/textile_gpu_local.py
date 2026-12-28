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


def eligible(manifest, memory, machine, *, explicit=False):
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
        protocol = device.get("protocol", "candidates-v1")
        if protocol not in ("candidates-v1", "variational-v2") or protocol!=q.get("protocol","candidates-v1"):
            return None
        variational=protocol=="variational-v2"
        source="native/textile_gpu/solver_metal.mm" if variational else "native/textile_gpu/candidates.cpp"
        if (device["machine"] != machine or not machine or
                device["kernel"] != manifest["kernel"] or digest != q["kernel"] or
                digest != manifest["kernel"] or "textile_gpu.mjs" not in files or
                device["source_sha256"] != files[source] or
                not re.fullmatch("[a-f0-9]{64}", device["sha256"]) or
                device["sha256"] != q["sha256"] or q["ordered_exact"] is not True or
                type(device["buffer_bytes"]) is not int or device["buffer_bytes"]<=0):
            return None
        if not all(positive(q[k]) for k in ("metal_wall_ms", "cpu_wall_ms", "accepted_seconds")):
            return None
        if device.get("manual_only") and not explicit:return None
        if variational:
            # The explicit same-host trial accepts exactly the original
            # CPU reference's measured signed contact residual, without
            # requiring artificial absolute zero where the actual CPU
            # endpoint has the same residual. Auto remains unchanged.
            signed=q.get("signed_deficits")
            same_reference=(explicit and device.get("manual_only") is True and
                            type(signed) is int and signed>=0 and signed==q.get("reference_signed_deficits") and
                            type(q.get("signed_deficit_max_m")) in (int,float) and
                            math.isfinite(q["signed_deficit_max_m"]) and q["signed_deficit_max_m"]>=0 and
                            q["signed_deficit_max_m"]==q.get("reference_signed_deficit_max_m"))
            if not (type(signed) is int and signed==0 or same_reference):return None
            # A full common numerical interval is distinct from the earlier
            # candidate-only qualification and partial Metal shell receipt.
            required=("textile_session_worker.mjs","web/textile_device_solver.js","web/textile_shell.js","web/textile_physics.js","web/room_fabric.js","web/textile_contact.js","web/textile_attachment_geometry.js","web/textile_kinematic_surface.js","web/textile_occupancy.js",
                      "native/textile_gpu/solver.cpp","native/textile_gpu/solver_metal.mm","native/textile_gpu/metal_runtime.hpp","native/textile_gpu/metal_binary64.hpp","native/textile_gpu/ordered_contact.hpp","native/textile_gpu/kinematic_contact.hpp","native/textile_gpu/capsule_parallel.hpp","native/textile_gpu/ordered_parallel.hpp","native/textile_gpu/skin_parallel.hpp","native/textile_gpu/energy_parallel.hpp","native/textile_gpu/skin_contact.hpp","native/textile_gpu/coupled_contact.hpp","native/textile_gpu/coupled_worker.hpp","native/textile_gpu/fine_history.hpp","native/textile_gpu/legacy_shell.hpp","native/textile_gpu/rigid_scene.hpp","native/textile_gpu/outer_interval.hpp","native/textile_gpu/outer_contact.hpp","native/textile_gpu/skin_interval.hpp","native/textile_gpu/occupancy_contact.hpp","benchmarks/metal_shell_source.py","benchmarks/metal_precision.py")
            if (not all(name in files for name in required) or q["device"]!="metal" or q["precision"]!="binary64" or
                    q["machine"]!=machine or not isinstance(q["workload"],str) or not q["workload"].strip() or
                    not re.fullmatch("[a-f0-9]{64}",q["asset_sha256"]) or
                    not all(q[k] is True for k in ("accepted_work_exact","contact_receipts_exact","history_exact")) or
                    type(q["fallbacks"]) is not int or q["fallbacks"]!=0 or
                    type(q["metal_full_intervals"]) is not int or q["metal_full_intervals"]<=0 or
                    type(q["verified_intervals"]) is not int or q["verified_intervals"]!=q["metal_full_intervals"] or
                    type(q["reference_seconds"]) not in (int,float) or q["reference_seconds"]!=q["accepted_seconds"] or
                    not all(type(q[k]) is int and q[k]==0 for k in ("swept_failures","dense_mismatches","material_address_mismatches","tactile_mismatches")) or
                    type(device["host_reserve_bytes"]) is not int or
                    type(q["rss_bytes"]) is not int or
                    not 0<q["rss_bytes"]<=device["host_reserve_bytes"]<memory or
                    not 0<device["buffer_bytes"]<=device["host_reserve_bytes"]):
                return None
        elif not (device["buffer_bytes"]<=min(memory//4,64<<20) and q["metal_wall_ms"]<q["cpu_wall_ms"]):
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
        if local["metal_wall_ms"]>=local["cpu_wall_ms"]:return False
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
    def __init__(self, source, catalog, spec, idle, *, memory_bytes, timeout, physical_local=False, physical_asset=None):
        self.idle = idle
        self.reserve=spec.get("host_reserve_bytes")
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
            variational=spec.get("protocol")=="variational-v2"
            device_env=dict(TEXTILE_GPU_DEVICE="metal",TEXTILE_GPU_POLICY="qualified" if variational else "auto",
                            TEXTILE_GPU_READ_FD=str(fds[0]),TEXTILE_GPU_WRITE_FD=str(fds[1]))
            if variational:
                device_env.update(TEXTILE_GPU_PROTOCOL="variational-v2",TEXTILE_GPU_ASSET=spec["qualification"]["asset_sha256"])
            if physical_local:
                if not variational or not isinstance(physical_asset,str) or not re.fullmatch("[a-f0-9]{64}",physical_asset):raise SessionUnavailable("Full native local physical solver required")
                device_env["TEXTILE_PHYSICAL_LOCAL"]="1"
                device_env["TEXTILE_GPU_ASSET"]=physical_asset
            super().__init__([node, str(Path(source)/"textile_session_worker.mjs")],
                memory_bytes=memory_bytes-(self.reserve or 0), timeout=timeout, pass_fds=fds,device_env=device_env)
        except BaseException:
            self._stop_device()
            raise
        finally:
            self.device.stdin.close()
            self.device.stdout.close()
        self.placement_limits = {"device": "metal", "bufferBytes": spec["buffer_bytes"]}
        threading.Thread(target=self._watch, daemon=True).start()

    def current(self):
        if self.stopped.is_set() or self.device.poll() is not None or self.proc.poll() is not None or not self.idle():return False
        if self.reserve is None:return True
        try:
            # Unified memory: the helper allocation ceiling is enforced
            # inside the native process; also check measured total RSS.
            rss=subprocess.check_output(["/bin/ps","-o","rss=","-p",str(self.device.pid)],text=True,timeout=.75).strip()
            return 0<int(rss)*1024<=self.reserve
        except (OSError,ValueError,subprocess.SubprocessError):return False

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
