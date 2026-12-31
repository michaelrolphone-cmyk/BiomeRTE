"""Audit or time the pinned upstream mesh demos, in separate Python processes.

No downloads, environment installation, Room writes or network dispatch. Only
--run executes the notebook and opens trusted, locally licensed pickle inputs.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile


# Zero-based cells include the published OBJ conversion and the original
# example's pins. HOOD's repeated second example uses a hard-coded local path.
MODELS = {
    "hood": dict(
        rev="9bc1076195979ac6c027fdd729c6e960cad62f2a",
        notebook="Inference_from_any_pose.ipynb",
        notebook_sha="02075fda0c694a88a2911f00696db74fe6e8ef0bfbf81fde166bd888cb3b76d7",
        archive_sha="3b68239bea3f298f9456680e34cf0204c90512ba1e43233febb375a90038a2a4",
        cells=(6, 7, 14, 15, 17), history=0,
        files=("trained_models/postcvpr.pth", "fromanypose/tshirt.obj",
               "fromanypose/mesh_sequence.pkl"),
        checkpoint_sha="155d2dd25e54756fc04b0d27996ebca3446b2a59d3a715bb1fb73407753ce5ea",
        mesh_sha="33d82264415a0bd30faf894ef0c8dcda4ce994d2e8682147d410990f95ae93bc",
        extra=(),
    ),
    "contourcraft": dict(
        rev="d606432c2f7e96b05664e6a4ffb9d1cb98705baf",
        notebook="Inference_from_mesh_sequence.ipynb",
        notebook_sha="2a679c08e5b6e75bc930f87472febe27f20620aa4b41ef9395362f986f56c064",
        archive_sha="e08cd1ec066c237bb72476d9bee64a5ac64ce593a0a204aa763487408e29d885",
        cells=(4, 5, 6, 10, 11, 13, 15), history=2,
        files=("trained_models/contourcraft.pth", "examples/fromanypose/skirt.obj",
               "examples/fromanypose/mesh_sequence.pkl"),
        checkpoint_sha="1ab8727a26652ce2f50965b89ddef1c8e1fc361ff05c820bf5d8d86d39ccc6df",
        mesh_sha="eb569031d4a660c4146efb0ee1ffecbdfff7585ca75ede6c53e1f52e2b3062a8",
        extra=("cccollisions", "cudf", "cugraph", "warp", "torch_scatter"),
    ),
}


# Same motion in both official archives. Hash streams without deserializing
# any executable pickle data, including during a CPU-only preflight.
MOTION_SHA = "1ad213334bf1bdb01bcc831f3c579afc063e832f0d7b99407a6f187d07b3059a"


def stream_sha256(src):
    digest = hashlib.sha256()
    for chunk in iter(lambda: src.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def sha256(path):
    with path.open("rb") as src:
        return stream_sha256(src)


def verified_files(archive, spec, root=None):
    selected = members(archive, spec["files"])
    expected = (spec["checkpoint_sha"], spec["mesh_sha"], MOTION_SHA)
    hashes = {}
    for (rel, item), pin in zip(selected.items(), expected, strict=True):
        with archive.open(item) as src:
            if root is None:
                digest = stream_sha256(src)
            else:
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                with dst.open("xb") as target:
                    shutil.copyfileobj(src, target)
                digest = sha256(dst)
        if digest != pin:
            raise ValueError("unverified demo file " + rel)
        hashes[rel] = digest
    return hashes


def source_cells(repo, spec):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    if git("rev-parse", "HEAD") != spec["rev"] or git("status", "--porcelain"):
        raise ValueError("expected a clean checkout at " + spec["rev"])
    path = repo / spec["notebook"]
    if sha256(path) != spec["notebook_sha"]:
        raise ValueError("unexpected notebook content")
    cells = json.loads(path.read_bytes())["cells"]
    return [compile("".join(cells[i]["source"]), f"{path}#{i}", "exec")
            for i in spec["cells"]]


def members(archive, required):
    """Only stream named inputs into fixed paths, never unpack arbitrary names."""
    inputs = {}
    for path in required:
        matches = [item for item in archive.infolist()
                   if item.filename == path or item.filename.endswith("/" + path)]
        if len(matches) != 1 or matches[0].file_size == 0:
            raise ValueError("missing, ambiguous or empty archive entry " + path)
        inputs[path] = matches[0]
    return inputs


def preflight(args):
    spec = MODELS[args.model]
    blockers = []
    result = dict(model=args.model, host=platform.system(), arch=platform.machine(),
                  python=platform.python_version(), expected_commit=spec["rev"],
                  notebook=spec["notebook"], blockers=blockers,
                  measurements=None, room_enabled=False)
    if args.repo:
        try:
            source_cells(args.repo, spec)
            result["verified_commit"] = spec["rev"]
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            blockers.append(str(exc))
    else:
        blockers.append("checkout not supplied")
    if args.archive and args.archive.is_file():
        result["archive_sha256"] = sha256(args.archive)
        if result["archive_sha256"] != spec["archive_sha"]:
            blockers.append("archive differs from the published Drive snapshot")
        else:
            try:
                with zipfile.ZipFile(args.archive) as z:
                    selected = members(z, spec["files"])
                    result["file_sha256"] = verified_files(z, spec)
                    result["file_bytes"] = {k: v.file_size for k, v in selected.items()}
                    result["possible_terms"] = [p for p in z.namelist() if any(
                        k in p.lower() for k in ("licen", "terms", "readme", "copyright", "eula", "notice"))]
            except (zipfile.BadZipFile, ValueError, OSError, RuntimeError) as exc:
                blockers.append(str(exc))
    else:
        blockers.append("official data ZIP not supplied")
    if args.model == "hood" and not (args.smpl and args.smpl.is_file() and args.smpl.stat().st_size):
        blockers.append("published HOOD config loads SMPL_FEMALE.pkl even in mesh mode")

    needed = ("torch", "torch_geometric", "pytorch3d", "smplx", "omegaconf",
              "munch", "trimesh", "numpy") + spec["extra"]
    missing = [name for name in needed if not importlib.util.find_spec(name)]
    if missing:
        blockers.append("missing imports: " + ", ".join(missing))
    try:
        import torch
        result.update(torch=torch.__version__, cuda_build=torch.version.cuda,
                      cuda_available=torch.cuda.is_available())
        if result["cuda_available"]:
            result["device"] = torch.cuda.get_device_name(0)
    except (ImportError, OSError, RuntimeError) as exc:
        result["torch_error"] = str(exc)
    if not result.get("cuda_available"):
        blockers.append("no usable PyTorch CUDA device for the official demo")
    return result


def summarize(out, history, wall_ms):
    import numpy as np
    p = np.asarray(out["pred"])
    body = np.asarray(out["obstacle"])
    if (p.ndim != 3 or p.shape[2] != 3 or not p.shape[1] or p.shape[0] <= history
            or body.ndim != 3 or len(body) != len(p) or body.shape[2] != 3 or not body.shape[1]
            or not np.isfinite(p).all() or not np.isfinite(body).all()):
        raise ValueError("invalid or empty rollout")
    if out["metrics"].get("fail_reason", "SUCCESS") != "SUCCESS":
        raise ValueError(out["metrics"]["fail_reason"])
    if not np.isfinite(wall_ms) or wall_ms <= 0:
        raise ValueError("invalid rollout duration")
    count = len(p) - history
    stats = dict(predicted_steps=count, initial_states=history, vertices=p.shape[1],
                 obstacle_vertices=body.shape[1], sample_to_save_ms=wall_ms,
                 ms_per_predicted_step=wall_ms / count, predicted_steps_s=count * 1000 / wall_ms)
    # ContourCraft records its model calls with CUDA events, in milliseconds.
    # Includes work inside model.forward. Excludes the separate collision count.
    timers = out["metrics"].get("hood_time")
    if timers is not None:
        values = np.asarray(timers, dtype=float)
        if values.shape != (count,) or not np.isfinite(values).all() or (values < 0).any():
            raise ValueError("invalid model timing series")
        stats["forward_cuda_ms"] = dict(zip(("median", "p95", "p99", "max"),
                                           np.percentile(values, (50, 95, 99, 100)).tolist()))
    collisions = out["metrics"].get("ncoll")
    if collisions is not None:
        # ContourCraft includes an initial measurement, before any prediction.
        if (len(collisions) != count + 1
                or any(not np.isfinite(c) or c < 0 or c != int(c) for c in collisions)):
            raise ValueError("incomplete collision series")
        stats.update(initial_intersections=int(collisions[0]),
                     peak_predicted_intersections=max(map(int, collisions[1:])),
                     final_intersections=int(collisions[-1]))
    return stats


def benchmark(args, root):
    """Use the original mesh example cells with only path configuration supplied."""
    spec = MODELS[args.model]
    cells = source_cells(args.repo, spec)
    with zipfile.ZipFile(args.archive) as z:
        verified_files(z, spec, root)
    if args.model == "hood":
        folder = root / "aux_data/smpl"
        folder.mkdir(parents=True)
        shutil.copyfile(args.smpl, folder / "SMPL_FEMALE.pkl")
        os.environ.update(HOOD_PROJECT=str(args.repo), HOOD_DATA=str(root))

    # Both projects import generic top-level packages. This runs once per CLI process.
    sys.path.insert(0, str(args.repo))
    sys.argv[1:] = []  # leave upstream OmegaConf's CLI overrides empty
    sys.dont_write_bytecode = True
    import numpy as np
    import torch
    if args.model == "contourcraft":
        from utils.defaults import DEFAULTS
        DEFAULTS.update(project_dir=str(args.repo), data_root=str(root),
                        aux_data=str(root / "aux_data"), experiment_root=str(root / "experiments"))

    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()
    start = time.perf_counter()
    ns = {"__name__": "__main__"}
    for cell in cells[:-1]:
        exec(cell, ns)
    if not Path(ns["checkpoint_path"]).samefile(root / spec["files"][0]):
        raise ValueError("unexpected upstream checkpoint selection")
    torch.cuda.synchronize()
    loaded = time.perf_counter()
    exec(cells[-1], ns)
    torch.cuda.synchronize()
    stop = time.perf_counter()
    stats = summarize(ns["trajectories_dict"], spec["history"], (stop - loaded) * 1e3)
    material = ns["runner"].cloth_obj.material
    stats["upstream_material"] = {
        key: float(getattr(material, key)) for key in
        ("density", "lame_mu", "lame_lambda", "bending_coeff", "bending_multiplier")
    }
    stats.update(setup_ms=(loaded - start) * 1e3, seed=args.seed,
                 checkpoint_sha256=sha256(root / spec["files"][0]),
                 peak_torch_bytes=torch.cuda.max_memory_allocated())
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--smpl", type=Path, help="licensed SMPL_FEMALE.pkl for HOOD")
    parser.add_argument("--run", action="store_true", help="execute the trusted upstream demo")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.repo:
        args.repo = args.repo.resolve()
    result = preflight(args)
    if args.run and not result["blockers"]:
        try:
            with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(sys.stderr):
                result["measurements"] = benchmark(args, Path(tmp))
        except Exception as exc:
            result["blockers"].append(f"{type(exc).__name__}: {exc}")
    print(json.dumps(result, allow_nan=False))
    return 2 if result["blockers"] else 0


if __name__ == "__main__":
    sys.exit(main())
