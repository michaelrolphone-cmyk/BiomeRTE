"""Isolated CPU replay. Input can be a frozen Room state or folded-quilt.json."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--authored-supports", action="store_true", help="Use actual visible Room rigid colliders")
    parser.add_argument("--subdivision", type=int, default=1, help="Divide physical time and imposed hand distance equally")
    parser.add_argument("--binary", type=Path, help="Use an existing matching portable helper")
    parser.add_argument("--count", type=int, default=8)
    parser.add_argument("--spacing", type=float, nargs="+", default=[.06, .22, .28])
    parser.add_argument("--cases", nargs="+", choices=["passive", "moving", "grip", "release", "construction"])
    args = parser.parse_args()
    env = {k: v for k, v in os.environ.items() if not k.startswith("TEXTILE_")}
    env.update(TEXTILE_GPU_DEVICE="portable", TEXTILE_GPU_PROTOCOL="variational-v2",
               TEXTILE_GPU_POLICY="benchmark", TEXTILE_NATIVE_HOST_PROFILE="1",
               TEXTILE_PHYSICAL_LOCAL="1")
    if args.subdivision < 1 or args.subdivision != 1 and (not args.cases or "construction" in args.cases):
        parser.error("Use positive subdivisions. Recorded construction requires 1.")
    env.update(ROOM_LOD_ROOM="1" if args.authored_supports else "0",ROOM_LOD_SUBDIVISION=str(args.subdivision))
    if args.snapshot:
        env["QUILT_SNAPSHOT"] = str(args.snapshot.resolve())
    if args.cases:
        env["ROOM_LOD_CASES"] = ",".join(args.cases)
    with tempfile.TemporaryDirectory() as directory:
        binary = args.binary.resolve() if args.binary else Path(directory) / "solver"
        if not args.binary:
            subprocess.run(["c++", "-std=c++17", "-O3", "-ffp-contract=off",
                            "native/textile_gpu/solver.cpp", "-o", binary], cwd=ROOT, check=True)
        with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              env=env, cwd=ROOT) as worker:
            fds = worker.stdout.fileno(), worker.stdin.fileno()
            env.update(TEXTILE_GPU_READ_FD=str(fds[0]), TEXTILE_GPU_WRITE_FD=str(fds[1]))
            try:
                subprocess.run(["node", "benchmarks/room-textile-lod.mjs", str(args.count),
                                *map(str, args.spacing)], pass_fds=fds, cwd=ROOT, env=env, check=True)
            finally:
                worker.stdin.close()
            if worker.wait(timeout=10):
                raise RuntimeError("Portable numerical helper failed")


if __name__ == "__main__":
    main()
