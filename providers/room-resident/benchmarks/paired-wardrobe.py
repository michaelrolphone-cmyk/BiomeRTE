"""Prepare transient replay sources with an identical durable controller.

Run at the room-resident root with its Python modules and JS dependencies
installed. The existing benchmark owns all state recovery. This script
touches neither the running catalog nor the working tree.
"""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DURABLE = "0978e3a1154c04fca0c17e9d78956d80b96b793c"
CONTROL = "abb002acadce64006d9fdb61bd88ecd36be83345"
CANDIDATE = "755ffb114cae1810c3fa33eaf2238adf17577151"
WARM_SETS = "190bb1909edb31747f3635a387c73f4592866a8e"
MODULES = ("web/textile_physics.js", "web/textile_device_solver.js",
           "web/textile_contact.js", "web/physical_lod.js", "web/adaptive_garment.js",
           "web/textile_local_trial.js", "textile_gpu.mjs")


def sources(side, revision):
    side.mkdir()
    for sha, paths in [(DURABLE, ["web"]), (revision, ["native/textile_gpu", *MODULES])]:
        with tempfile.TemporaryFile() as f:
            subprocess.run(["git", "archive", sha + ":providers/room-resident", *paths],
                           cwd=ROOT.parents[1], stdout=f, check=True)
            f.seek(0)
            subprocess.run(["tar", "-xf", "-"], stdin=f, cwd=side, check=True)
    common = side / "web/wardrobe_textiles.js"
    src = subprocess.check_output(["git", "show", revision +
                                   ":providers/room-resident/web/wardrobe_textiles.js"],
                                  cwd=ROOT, text=True)
    out = common.read_text()
    for token in ["export function coarsenSewnChart(", "function conditionSites("]:
        assert out.count(token) == src.count(token) == 1
        i, j = out.index(token), src.index(token)
        out = out[:i] + src[j:src.index("\n}\n", j)] + out[out.index("\n}\n", i):]
    common.write_text(out)
    if revision in (CANDIDATE, WARM_SETS):
        path = side / "web/ivory-cloud.js"
        src = path.read_text()
        target = "preferIterations:true,captureMaterialSubsteps"
        assert src.count(target) == 1
        path.write_text(src.replace(target, "preferIterations:true,strictLocalWork:true,captureMaterialSubsteps"))
    for name in ("package.json", "train_movement.mjs", "benchmarks/accepted-interval.mjs",
                 "benchmarks/accepted-profile.mjs", "benchmarks/attention-support.mjs",
                 "benchmarks/room-textile-lod.mjs", "benchmarks/fixtures/stitched-cut.json"):
        path = side / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, path)
    (side / "node_modules").symlink_to(ROOT / "node_modules", target_is_directory=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--spacing", type=float, nargs="+", default=[0, .06])
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--warm-sets", action="store_true", help="Use the follow-up equal-set optimization")
    parser.add_argument("--support-only", action="store_true", help="Inspect retained contact charts without stepping")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        sides = [Path(temp) / sha for sha in (CONTROL, WARM_SETS if args.warm_sets else CANDIDATE)]
        for side in sides:
            sources(side, side.name)
        subprocess.run([sys.executable, ROOT / "benchmarks/accepted-interval.py",
                        *(["--support-only"] if args.support_only else []),
                        "--data", args.data.resolve(), "--side", *sides,
                        "--count", str(args.count), "--spacing", *map(str, args.spacing)],
                       cwd=ROOT, check=True)
