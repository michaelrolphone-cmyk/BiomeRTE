"""Replayable paired evaluations. No firmware or hardware connections."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import statistics

from experiment import HERE
from navigation import navigate
from maneuvers import Body
from recovery import recovery_trial
from skills import read_run, summary
from train import save, lock


def obstacle(job):
    robot, env, room, champions, seed, avoid = job
    r = navigate(robot, env, room, champions, seed=seed, avoid=avoid)
    r.update(seed=seed, avoid=avoid)
    return r


def snag(job):
    robot, terrain, leg, height = job
    a = Body(robot, terrain)
    return dict(
        height=height,
        baseline=recovery_trial(a, leg, False, height),
        adaptive=recovery_trial(a, leg, True, height),
    )


def overview(routes, snags):
    obstacles = [x for x in routes if x["room"] != "open"]
    out = {}
    for flag, title in [(True, "mapping"), (False, "direct")]:
        group = [x for x in obstacles if x["avoid"] == flag]
        if not group:
            continue
        out[title] = dict(
            trials=len(group),
            hits=sum(x["hit"] for x in group),
            goals=sum(x["passed"] for x in group),
            median_error_mm=round(
                statistics.median(x["goal_error_mm"] for x in group), 1
            ),
        )
    for height in [31, 39]:
        rows = [x for x in snags if x["height"] == height and x["adaptive"]["leg"]]
        out[str(height)] = dict(
            trials=len(rows),
            adaptive=sum(x["adaptive"]["recovered"] for x in rows),
            released_without_action=sum(x["baseline"]["released"] for x in rows),
            median_retry_mm=[
                round(statistics.median(x[k]["retry_mm"] for x in rows), 1)
                for k in ("baseline", "adaptive")
            ],
        )
    out["false_alarms"] = sum(
        x["adaptive"]["attempted"] for x in snags if x["adaptive"]["leg"] is None
    )
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--rooms", type=Path, default=HERE / "profiles/rooms.json")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    folder = args.run
    with lock(folder):
        if json.loads((folder / "skills-config.json").read_text()).get("actions"):
            parser.error("Current action searches use export_bank.py for exact bank qualification; "
                         "this command retains the independent legacy navigation fixtures")
        spec, state = read_run(folder)
        env = json.loads(args.rooms.read_text())
        if env["schema"] != 1 or not 0 <= env["dropout"] <= 1:
            raise ValueError("Invalid rooms")
        robot = spec["robot"]
        jobs = [
            (robot, env, room, state["best"], seed, avoid)
            for room in env["rooms"]
            for seed in [9, 51, 101]
            for avoid in (True, False)
        ]
        faults = [
            (robot, dict(id=k, **v), i, height)
            for k, v in spec["suite"]["terrains"].items()
            for height in (31, 39)
            for i in (0, 1, 2, 3, None)
            if height == 31 or i is not None
        ]
        with ProcessPoolExecutor(args.workers) as pool:
            routes = list(pool.map(obstacle, jobs))
            snags = list(pool.map(snag, faults))
        data = dict(
            generation=state["generation"],
            controllers=state["best"],
            environment=env,
            summary=overview(routes, snags),
            routes=routes,
            snags=snags,
        )
        save(folder / "navigation.json", data)
        print(json.dumps(data["summary"]))
        for r in routes:
            if r["avoid"]:
                print(
                    r["room"],
                    r["seed"],
                    r["passed"],
                    r["hit"],
                    r["interventions"],
                    round(r["goal_error_mm"]),
                )


if __name__ == "__main__":
    main()
