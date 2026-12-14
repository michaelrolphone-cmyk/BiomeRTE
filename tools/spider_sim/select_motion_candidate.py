"""Select a saved travel candidate by exact compressed-program qualification.

This never updates the original training run or changes its acceptance criteria.
Failed screens and full evaluations remain in the output directory. The saved
training source and the current qualification source have separate provenance.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    allow_nan=False).encode()).hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def saved_candidates(run, action):
    """Deduplicate exact parameter dictionaries while retaining every occurrence."""
    candidates = {}
    for path in sorted(Path(run).glob("round-*.json")):
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        for index, row in enumerate(json.loads(path.read_text()).get(action, [])):
            key = digest(row["params"])
            origin = {"file": path.name, "sha256": file_hash, "index": index}
            if key not in candidates:
                candidates[key] = {"id": key, "training_result": row, "occurrences": []}
            candidate = candidates[key]
            candidate["occurrences"].append(origin)
            if row["score"] > candidate["training_result"]["score"]:
                candidate["training_result"] = row
    return sorted(candidates.values(), key=lambda c: (
        -c["training_result"].get("passes", 0), -c["training_result"]["score"], c["id"]))


def initialize(source, spec, action, frame_ms, max_error_deg):
    global context
    sys.path.insert(0, str(source))
    context = dict(spec=spec, action=action, frame_ms=frame_ms, max_error_deg=max_error_deg)


def evaluate_case(robot, suite, action, program, case, group, substeps):
    """The same integer target timeline and final hold used by the export gate."""
    import numpy as np
    from gaits import PLANT
    from maneuvers import Body, score_trial
    from playback import sample_program

    scene = {"qualification": suite.get("qualification", {}),
             **suite["terrains"][case["terrain"]], **case}
    body = Body(robot, scene, substeps).reset()
    sampled = sample_program(program, cycles=4, repeat=True, tick_ms=10)
    commands = np.asarray(sampled["targets_deg"], dtype=float)
    for i, row in enumerate(commands[:-1]):
        if body.failed:
            break
        target = (row - PLANT)[body.channels] * body.sign
        body.tick(target, dt=(sampled["times_ms"][i + 1] - sampled["times_ms"][i]) / 1000)
    final_target = (commands[-1] - PLANT)[body.channels] * body.sign
    for _ in range(25):
        if body.failed:
            break
        body.tick(final_target)
    direction = {"backward": "back", "shift_left": "left", "shift_right": "right",
                 "turn_left": "ccw", "turn_right": "cw"}.get(action, action)
    result = score_trial(body, direction)
    result.update(group=group, integration_ms=body.model.opt.timestep * 1000, servo_tick_ms=10)
    return result


def run_case(job):
    program, group, case, substeps = job
    return evaluate_case(context["spec"]["robot"], context["spec"]["suite"],
                         context["action"], program, case, group, substeps)


def screen_candidate(job):
    from export_bank import pack
    from playback import compress_program, maneuver_program

    candidate, screen = job
    action, spec = context["action"], context["spec"]
    result = {"id": candidate["id"], "params": candidate["training_result"]["params"],
              "original_training": candidate, "stage": "screen"}
    try:
        program = compress_program(maneuver_program(spec["robot"], action, result["params"],
                                                    frame_ms=context["frame_ms"]),
                                   max_error_deg=context["max_error_deg"], repeat=True, tick_ms=10)
        binary = pack({action: program})
        result.update(program=program, program_sha256=digest(program), frames=len(program["frames"]),
                      bytes=len(binary), artifact_sha256=hashlib.sha256(binary).hexdigest())
        result["cases"] = [run_case((program, group, case, substeps))
                           for group, case in screen for substeps in (10, 20)]
        result["passed"] = bool(result["cases"]) and all(r["passed"] for r in result["cases"])
    except (ArithmeticError, KeyError, ValueError) as exc:
        result.update(passed=False, error=str(exc))
    return result


def summary(rows):
    return [{key: row[key] for key in ("group", "case", "integration_ms", "passed", "speed_mm_s",
                                     "yaw_deg", "tilt_deg") if key in row}
            | {"foot_passed": row["foot_clearance"]["passed"]} for row in rows]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source", type=Path, required=True, help="Pinned current tools/spider_sim directory")
    parser.add_argument("--training-source", type=Path, required=True, help="Original pinned training source")
    parser.add_argument("--action", default="shift_right", choices=("forward", "backward", "shift_left",
                                                                   "shift_right", "turn_left", "turn_right"))
    parser.add_argument("--frame-ms", type=int, choices=(20, 40), default=20)
    parser.add_argument("--max-error-deg", type=float, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int, default=30, help="Maximum original fully trained candidates")
    parser.add_argument("--screen", nargs="+", default=("known-v2-low-output", "v3-long-loaded"))
    args = parser.parse_args()
    if args.workers < 1 or args.limit < 1:
        parser.error("workers and candidate limit must be positive")
    if (args.output / "selection.json").exists():
        raise ValueError("Selection evidence already exists; choose a new output directory")
    spec = json.loads((args.run / "skills-config.json").read_text())
    state = json.loads((args.run / "skills-state.json").read_text())
    training_source = {name: hashlib.sha256((args.training_source / name).read_bytes()).hexdigest()
                       for name in spec["source"]}
    if training_source != spec["source"]:
        raise ValueError("Historical training source does not match its saved hashes")
    initialize(args.source.resolve(), spec, args.action, args.frame_ms, args.max_error_deg)
    from export_bank import pack, source_fingerprint, runtime_versions

    runtime = runtime_versions()
    if any(runtime[key] != spec[key] for key in ("numpy", "mujoco")):
        raise ValueError("Runtime differs from the training configuration")
    commits = {label: subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"],
                                               text=True).strip()
               for label, path in (("training", args.training_source), ("qualification", args.source))}
    source = source_fingerprint()
    declared = [(group, row) for group, key in (("training", "train"), ("verification", "holdout"))
                for row in spec["suite"][key]]
    ids = [row["id"] for _, row in declared]
    if len(ids) != len(set(ids)) or not spec["suite"]["train"] or not spec["suite"]["holdout"]:
        raise ValueError("Declared groups must be nonempty with unique case IDs")
    screen = [(group, row) for group, row in declared if row["id"] in args.screen]
    if {row["id"] for _, row in screen} != set(args.screen):
        raise ValueError("A screening case is absent from the declared suite")
    all_candidates = saved_candidates(args.run, args.action)
    candidates = [c for c in all_candidates if c["training_result"].get("passes") == len(spec["suite"]["train"])
                  and c["training_result"].get("total") == len(spec["suite"]["train"])][:args.limit]
    if not candidates:
        raise ValueError("No saved candidate passed every original training condition")
    save(args.output / "candidate-index.json", {"all": all_candidates, "considered": [c["id"] for c in candidates]})
    save(args.output / "training-config.json", spec)
    provenance = dict(action=args.action, training_run=str(args.run.resolve()), source_commits=commits,
                      training_source=training_source, qualification_source=source, runtime=runtime,
                      training_config_sha256=digest(spec), training_state_sha256=digest(state),
                      selection_helper_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                      frame_ms=args.frame_ms, max_error_deg=args.max_error_deg,
                      declared_cases={group: [row["id"] for g, row in declared if g == group]
                                      for group in ("training", "verification")},
                      screening_cases=list(args.screen), candidate_limit=args.limit,
                      selection_policy="Original training ranking; first candidate passing every exact compressed case at both steps",
                      verification_use="Declared verification cases are used for selection; no untouched external validation is claimed",
                      acceptance_changed=False, hardware_status="unverified")
    save(args.output / "provenance.json", provenance)
    start = time.monotonic()
    print(json.dumps({"stage": "start", "candidates": len(candidates), "declared_cases": len(declared),
                      "source_commits": commits}), flush=True)
    screens, full = {}, []
    selected = None
    with ProcessPoolExecutor(args.workers, initializer=initialize,
                             initargs=(args.source.resolve(), spec, args.action, args.frame_ms, args.max_error_deg)) as pool:
        futures = [pool.submit(screen_candidate, (candidate, screen)) for candidate in candidates]
        for future in as_completed(futures):
            result = future.result()
            screens[result["id"]] = result
            save(args.output / "candidates" / (result["id"] + ".json"), result)
            print(json.dumps({"stage": "screen", "id": result["id"], "passed": result["passed"],
                              "frames": result.get("frames"), "cases": summary(result.get("cases", [])),
                              "error": result.get("error")}), flush=True)
        for candidate in candidates:
            screened = screens[candidate["id"]]
            if not screened["passed"]:
                continue
            program = screened["program"]
            jobs = [(program, group, case, step) for group, case in declared for step in (10, 20)]
            rows = list(pool.map(run_case, jobs))
            result = {"id": candidate["id"], "cases": rows, "passed": all(row["passed"] for row in rows)}
            full.append({"id": result["id"], "passed": result["passed"]})
            save(args.output / "full" / (candidate["id"] + ".json"), result)
            print(json.dumps({"stage": "full", "id": result["id"], "passed": result["passed"],
                              "passes": sum(row["passed"] for row in rows), "total": len(rows),
                              "cases": summary(rows)}), flush=True)
            if result["passed"]:
                selected = screened
                break
    receipt = {**provenance, "passed": selected is not None,
               "screened": [{"id": c["id"], "passed": screens[c["id"]]["passed"]} for c in candidates],
               "full_evaluations": full, "elapsed_s": time.monotonic() - start,
               "selected": selected, "final_unified_source_requalification_required": True}
    if selected:
        program = selected["program"]
        save(args.output / "selected-program.json", {args.action: program})
        (args.output / "selected-candidate.mb01").write_bytes(pack({args.action: program}))
        save(args.output / "selected" / "skills-config.json", spec)
        save(args.output / "selected" / "skills-state.json", {
            "generation": state["generation"], "best": {args.action: selected["original_training"]["training_result"]},
            "selection": {"source_run": str(args.run.resolve()), "method": "saved trained candidate selection",
                          "candidate_id": selected["id"], "occurrences": selected["original_training"]["occurrences"],
                          "qualification_source": source, "program_sha256": selected["program_sha256"]}})
    save(args.output / "selection.json", receipt)
    print(json.dumps({"stage": "complete", "passed": receipt["passed"], "output": str(args.output),
                      "elapsed_s": receipt["elapsed_s"], "selected_id": selected["id"] if selected else None,
                      "frames": selected["frames"] if selected else None,
                      "params": selected["params"] if selected else None,
                      "receipt_sha256": hashlib.sha256((args.output / "selection.json").read_bytes()).hexdigest()}), flush=True)


if __name__ == "__main__":
    main()
