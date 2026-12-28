"""Owner-run neutral device-interval.mjs trial, never a release catalog.

Run from an isolated copy of the provider using PYTHONPATH=. and -B.
The owner supplies the source manifest, budget and current primary PID
receipts via stdin. Physical replays use only fixed, digest-pinned packets.
No executable paths, caller programs or renderer API are accepted.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import tempfile
import time

import rental_cpu_sandbox as fence
from native.textile_gpu.cuda_sanity_guard import gpu, measured, need
from textile_session_guard import CudaChild, NODE, SOLVER_PROTOCOL, sha
from textile_session_install import NODE_BINARY


class PrimaryDemand:
    """Read existing native inference receipts; never change or delay primary."""
    def __init__(self, directory, primary):
        self.directory = directory
        self.primary = set(primary)
        self.completed = {}

    def check(self):
        need(self.directory.is_dir(), "Primary demand receipts unavailable")
        with os.scandir(self.directory) as entries:
            for entry in entries:
                if not entry.name.endswith(".json"):
                    continue
                stamp = entry.stat().st_mtime_ns
                if self.completed.get(entry.name) == stamp:
                    continue
                try:
                    row = json.loads(Path(entry.path).read_text())
                except (OSError, ValueError) as exc:
                    raise RuntimeError("Primary demand receipt unavailable") from exc
                need(not (row.get("workerPid") in self.primary and
                          row.get("status") == "running"),
                     "Primary inference demand; auxiliary preempted")
                self.completed[entry.name] = stamp



def observe(cfg, primary, pid=None):
    sample = gpu(cfg["uuid"])
    need(sample["driver"] == cfg["driver"], "Device driver changed")
    apps = sample["apps"].copy()
    own = apps.pop(pid, 0)
    need(apps == {p: r["bytes"] for p, r in primary.items()}, "Primary allocation changed")
    for p, row in primary.items():
        state = fence.proc_state(p)
        need(state and state["start"] == row["start"], "Primary identity changed")
    need(pid is not None or sample["util"] == 0, "Primary GPU busy")
    need(0 <= own <= cfg["vram_bytes"],
         f"Helper VRAM {own} exceeds device allowance {cfg['vram_bytes']}")
    required = cfg["primary_gpu_reserve_bytes"] + cfg["vram_bytes"] - own
    need(sample["free"] >= required,
         f"Protected GPU headroom unavailable: {sample['free']} free, {required} needed, helper {own}")
    return sample, own


def enter(address, pids):
    os.nice(19)
    fence.write("/proc/self/oom_score_adj", 1000)
    resource.setrlimit(resource.RLIMIT_AS, (address, address))
    resource.setrlimit(resource.RLIMIT_NPROC, (pids, pids))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def fixture_args(cfg):
    fixture = cfg.get("fixture", "interval")
    need(fixture in ("interval", "box", "rollback", "samples", "capsule", "skin",
                     "coupled", "fine", "quilt", "rigid", "outer", "occupancy",
                     "cut", "fresh-order", "cross-clock", "colocated-native", "enrolled-packet"), "Unknown physical fixture")
    size = cfg.get("grid", 12)
    need(type(size) is int and size >= 2 and (fixture == "interval" or "grid" not in cfg),
         "Invalid grid for fixture")
    args = [str(size)] if fixture == "interval" else []
    # A plain quilt run is the authored control. Case 0 is a different
    # workload and must have the pinned, full-precision stored state.
    case = cfg.get("case")
    if "case" in cfg:
        cases = {"skin": 6, "cut": 6, "colocated-native": 3, "enrolled-packet": 5, "quilt": 1}
        need(type(case) is int and 0 <= case < cases.get(fixture, 0),
             "Invalid exact physical fixture case")
        args += ["--case", str(case)]
    return fixture, size, case, args


def run(cfg):
    root = Path(__file__).resolve().parents[1]
    fixture, size, case, args = fixture_args(cfg)
    profile=cfg.get("profile",False)
    trace=cfg.get("trace",False)
    need(type(trace) is bool and not (trace and profile),"Diagnostic launch synchronization and profiling cannot be combined")
    folded = fixture == "quilt" and case == 0
    need(type(profile) is bool and (not profile or fixture=="enrolled-packet" or folded),
         "Profiling requires a fixed physical replay")
    name = "benchmarks/device-" + fixture + ".mjs"
    host_trial=cfg.get("host_trial",False)
    need(type(host_trial) is bool and (not host_trial or fixture=="enrolled-packet" and type(case) is int),
         "Host timing requires a pinned enrolled packet")
    if host_trial:
        name="benchmarks/device-host-packet.mjs"
        if cfg.get("replay") is True:args.append("--replay")
        if cfg.get("chain") is True:
            need(case==2 and all("benchmarks/qualified-private/physical-frame-"+str(i)+".json" in cfg["files"] for i in (2,3,4)),
                 "Missing exact loaded trajectory")
            args.append("--chain")
    entry = root / name
    need(re.fullmatch("[a-f0-9]{64}", cfg["sha256"]), "Invalid helper digest")
    files = cfg["files"]
    if folded:
        need({"benchmarks/qualified-private/folded-quilt.json", "web/room_fabric.js",
              "web/objects.json", "web/textile_contact.js"} <= files.keys(),
             "Incomplete persisted quilt packet")
    if fixture=="enrolled-packet":need(type(case) is int and {"textile_session_worker.mjs","benchmarks/qualified-private/physical-frame-"+str(case)+".json"} <= files.keys(),"Incomplete exact enrolled physical packet")
    if fixture=="colocated-native":need({"textile_session_worker.mjs","benchmarks/device-local-callback.mjs","benchmarks/device-local-fine.mjs","web/textile_local_trial.js"} <= files.keys(),"Incomplete native callback fixture")
    need({name, "native/textile_gpu/solver.cpp",
          "native/textile_gpu/ordered_contact.hpp", "native/textile_gpu/kinematic_contact.hpp","native/textile_gpu/capsule_parallel.hpp","native/textile_gpu/ordered_parallel.hpp","native/textile_gpu/skin_parallel.hpp","native/textile_gpu/energy_parallel.hpp", "native/textile_gpu/skin_contact.hpp", "native/textile_gpu/coupled_contact.hpp", "native/textile_gpu/coupled_worker.hpp","native/textile_gpu/fine_history.hpp","native/textile_gpu/legacy_shell.hpp","native/textile_gpu/rigid_scene.hpp","native/textile_gpu/outer_interval.hpp","native/textile_gpu/outer_contact.hpp","native/textile_gpu/skin_interval.hpp","native/textile_gpu/occupancy_contact.hpp","web/textile_occupancy.js", "web/textile_device_solver.js",
          "textile_gpu.mjs", "web/textile_physics.js", "web/textile_shell.js", "web/textile_kinematic_surface.js",
          "node_modules/three/build/three.module.js"} <= files.keys(), "Incomplete trial")
    for name, digest in files.items():
        path = (root / name).resolve()
        path.relative_to(root)
        need(sha(path) == digest, "Trial source changed: " + name)
    need(sha(NODE) == NODE_BINARY, "Unverified Node runtime")
    for key in ("address_bytes", "host_bytes", "vram_bytes", "buffer_bytes",
                "primary_gpu_reserve_bytes", "node_bytes", "pids"):
        need(type(cfg[key]) is int and cfg[key] > 0, "Invalid " + key)
    need(cfg["buffer_bytes"] <= min(cfg["host_bytes"], cfg["vram_bytes"]) and
         cfg["host_bytes"] <= cfg["address_bytes"] <= 2**47, "Invalid memory budget")
    primary = {int(k): v for k, v in cfg["primary"].items()}
    demand = None
    if primary:
        lease_session = re.fullmatch(r"[0-9]+:room-decision-([a-f0-9]{32})-[a-f0-9]+", cfg["lease"])
        need(lease_session is not None, "Primary demand source unavailable for lease")
        demand = PrimaryDemand(Path("/workspace/sensenova-decision") /
                               lease_session.group(1) / "inference-receipts", primary)
        demand.check()
    marker = fence.marker_path(cfg["lease"])
    cg = fence.cgroup_root(False)
    generation = fence.epoch(marker)
    start = time.monotonic()
    baseline, _ = observe(cfg, primary)
    key = hashlib.sha256(cfg["operation"].encode()).hexdigest()
    receipt = marker / ("portable-" + key + ".json")
    child = CudaChild(dict(gpu_uuid=cfg["uuid"], sha256=cfg["sha256"],
                           host_reserve_bytes=cfg["host_bytes"], buffer_bytes=cfg["buffer_bytes"],
                           protocol=SOLVER_PROTOCOL,profile=profile,trace=trace,host_profile=host_trial and profile), marker, cfg["operation"])
    proc = row = None
    peak = dict(util=0, vram=0, node_rss=0, cuda_rss=0, cuda_vm=0, samples=0)
    def live():
        if demand is not None: demand.check()
        need(time.time() < cfg["deadline"] and fence.epoch(marker) == generation and
             not (marker / "preempt").exists(), "Lease expired or preempted")
    def sample_device():
        live()
        need(child.proc.poll() is None, "CUDA helper exited before accounting")
        sample, vram = observe(cfg, primary, child.proc.pid)
        need(child.proc.poll() is None, "CUDA helper exited during accounting")
        peak["vram"] = max(peak["vram"], vram)
        peak["util"] = max(peak["util"], sample["util"])
        peak["samples"] += 1
    def budget(before, events, extra=0):
        after, active, latest = fence.portable_sample(cg, marker)
        limits = fence.budget(before, after, fence.cpu_capacity(cg), cfg["primary_reserve_bytes"])
        need(not any(latest.get(k, 0) > events.get(k, 0) for k in ("high","max","oom","oom_kill"))
             and not limits["pressure"] and limits["cpu"] > 0
             and extra + sum(x[1]["memory"] for x in active) <= limits["memory"],
             "Primary CPU or RAM pressure")
        return after, active
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors, tempfile.TemporaryFile() as native_errors:
        try:
            with fence.lock(marker / "admission.lock"):
                live()
                need(not receipt.exists(), "Unreconciled trial")
                before, _, events = fence.portable_sample(cg, marker)
                time.sleep(.25)
                before, active = budget(before, events, cfg["host_bytes"] + cfg["node_bytes"])
                need(not any(x[1].get("gpu") == cfg["uuid"] for x in active), "Other GPU reservation")
                observe(cfg, primary)
                live()
                env, fds = child.start(lambda: enter(cfg["address_bytes"], cfg["pids"]),
                                       root, installation=root,diagnostic_stderr=native_errors)
                env.update(TEXTILE_GPU_POLICY="benchmark", PATH="/usr/bin:/bin", UV_THREADPOOL_SIZE="1")
                if fixture in ("colocated-native","enrolled-packet"):env["TEXTILE_PHYSICAL_LOCAL"]="1"
                if profile:env["TEXTILE_GPU_PROFILE"]="1"
                if host_trial and profile:env["TEXTILE_NATIVE_HOST_PROFILE"]="1"
                proc = subprocess.Popen([str(NODE), "--permission", "--allow-fs-read=" + str(root),
                                         "--v8-pool-size=1", str(entry), *args], cwd=root, env=env,
                                        preexec_fn=lambda: enter(cfg["node_bytes"], cfg["pids"]),
                                        pass_fds=fds, start_new_session=True, stdin=subprocess.DEVNULL,
                                        stdout=output, stderr=errors)
                # Pin the diagnostic writer until the last two-part GPU
                # observation. Node exiting between the device-free and
                # per-PID queries must not retire the CUDA context. Keep
                # no reader here, so helper failure still reaches Node.
                # CudaChild.close handles both normal and preempted exit.
                child.proc.stdout.close()
                state = fence.proc_state(proc.pid)
                need(state, "Cannot identify Node")
                row = dict(pid=proc.pid, start=state["start"], memory=cfg["node_bytes"])
                temp = receipt.with_suffix(".tmp")
                temp.write_text(json.dumps(row))
                os.replace(temp, receipt)
            launched = time.monotonic()
            last_gpu = launched
            while proc.poll() is None:
                live()
                before, _ = budget(before, events)
                node, helper = fence.proc_state(proc.pid), fence.proc_state(child.proc.pid)
                if not node and proc.poll() is not None:
                    break
                need(node and node["start"] == row["start"], "Lost Node identity")
                need(node["rss"] <= row["memory"], "Node memory pressure")
                peak["node_rss"] = max(peak["node_rss"], node["rss"])
                if helper:
                    need(helper["start"] == child.row["start"] and
                         helper["threads"] + node["threads"] <= cfg["pids"], "Process fence changed")
                    try:
                        info = measured(child.proc.pid)
                        peak["cuda_rss"] = max(peak["cuda_rss"], info.get("VmHWM", 0))
                        peak["cuda_vm"] = max(peak["cuda_vm"], info.get("VmPeak", 0))
                    except FileNotFoundError:
                        if child.proc.poll() is None:
                            raise
                    need(peak["cuda_rss"] <= cfg["host_bytes"], "CUDA RSS exceeded")
                if time.monotonic() - last_gpu >= .25:
                    sample_device()
                    last_gpu = time.monotonic()
                time.sleep(.05)
            if proc.returncode:
                errors.seek(0)
                raise RuntimeError(errors.read(1000).decode(errors="replace"))
            live()
            output.seek(0)
            result = json.loads(output.read(cfg["node_bytes"] // 4))
            elapsed = time.monotonic() - launched
            sample_device()
        except Exception as exc:
            def tail(file):
                file.seek(0,os.SEEK_END);n=file.tell();file.seek(max(0,n-4096))
                return file.read(4096).decode(errors="replace").strip()
            native_status=child.proc.poll() if child.proc is not None else None
            node_status=proc.poll() if proc is not None else None
            raise RuntimeError(f"{exc}; CUDA exit={native_status}; Node exit={node_status}; peak={json.dumps(peak,sort_keys=True)}; CUDA native diagnostic: {tail(native_errors)}; Node diagnostic: {tail(errors)}; Node output tail: {tail(output)}") from exc
        finally:
            try:
                if proc is not None:
                    if row is not None:
                        need(fence.portable_kill(row), "Unreconciled Node trial")
                    elif proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=5)
                    if row is not None:
                        receipt.unlink(missing_ok=True)
            finally:
                child.close()
        with fence.lock(marker / "admission.lock"):
            live()
            sample, _ = observe(cfg, primary, -1)
            live()
            return dict(fixture=fixture, fixture_sha256=files[entry.relative_to(root).as_posix()],
                        grid=size if fixture == "interval" else None, case=case, report=result, peak=peak, free_before=baseline["free"], free_after=sample["free"],
                        primary_vram_bytes=sum(x["bytes"] for x in primary.values()),
                        node_wall_s=elapsed, trial_wall_s=time.monotonic()-start,
                        binary=cfg["sha256"], driver=cfg["driver"],
                        gpu_sha256=hashlib.sha256(cfg["uuid"].encode()).hexdigest(),
                        native_source_sha256=hashlib.sha256(json.dumps(
                            {k: v for k, v in files.items() if k.startswith("native/textile_gpu/")},
                            sort_keys=True, separators=(",", ":")).encode()).hexdigest())


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin)), allow_nan=False))
