"""Replay actual controllers and package the comparisons for an offline browser."""

import argparse
import json
from pathlib import Path

from experiment import HERE
from skills import FAMILIES, read_run, scenarios, trial, summary
from train import lock


def package(folder):
    if json.loads((folder / "skills-config.json").read_text()).get("actions"):
        raise ValueError("Use spider-lab motion-report BANK for current full-catalog evidence; "
                         "this viewer requires the independent legacy navigation fixture")
    spec, state = read_run(folder)
    routes = json.loads((folder / "navigation.json").read_text())
    if (
        routes["generation"] != state["generation"]
        or routes["controllers"] != state["best"]
    ):
        raise ValueError("Run qualify on this checkpoint before generating the report")
    results = json.loads((folder / "maneuvers.json").read_text())
    frames = {}
    for family, names in FAMILIES.items():
        a = next(scenarios(spec, "holdout", family))
        for name in names:
            r = trial(a, name, state["best"][family]["params"], record=True)
            old = results[name][0]
            if (
                max(abs(r[k] - old[k]) for k in ("x_mm", "y_mm", "yaw_deg", "score"))
                > 0.01
            ):
                raise ValueError("Replay mismatch in " + name)
            frames[name] = a.trace
    demos = []
    for room in routes["environment"]["rooms"]:
        trials = [
            x for x in routes["routes"] if x["room"] == room["id"] and x["seed"] == 51
        ]
        x = next(t for t in trials if t["avoid"])
        direct = next(t for t in trials if not t["avoid"])
        demos.append(
            dict(
                room=room,
                points=x["occupied"],
                path=x["steps"],
                cell=x["cell_m"],
                hit=x["hit"],
                passed=x["passed"],
                error=x["goal_error_mm"],
                control=direct["steps"],
                control_hit=direct["hit"],
            )
        )
    return dict(
        results=results,
        summary=summary(results),
        frames=frames,
        demos=demos,
        routes=routes["summary"],
        env=routes["environment"],
        generation=state["generation"],
        candidates=spec["population"] * state["generation"] * len(FAMILIES),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    folder = p.parse_args().run
    with lock(folder):
        payload = package(folder)
        content = json.dumps(payload, separators=(",", ":"), allow_nan=False).replace(
            "<", "\\u003c"
        )
        page = (HERE / "skills.html").read_text().replace("__DATA__", content)
        target = folder / "skills.html"
        target.write_text(page)
        print(target, target.stat().st_size)


if __name__ == "__main__":
    main()
