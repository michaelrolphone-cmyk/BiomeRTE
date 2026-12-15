"""Generate and qualify exact MB01 trajectories. No device interaction."""
import argparse
import hashlib
import importlib.metadata
import json
import math
from pathlib import Path
import platform
import sys

from playback import forward_program, maneuver_program, compress_program
import named_actions

TRAVEL_ACTIONS = ("forward", "backward", "shift_left", "shift_right", "turn_left", "turn_right")
ALL_ACTIONS = (*TRAVEL_ACTIONS, "jump", *named_actions.NAMES)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "firmware/spider/tools"))
from motion_bank import pack, save


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    allow_nan=False).encode()).hexdigest()


def source_fingerprint():
    names = ("physics.py", "gaits.py", "maneuvers.py", "playback.py", "clearance.py",
             "export_bank.py", "exported_qualification.py", "named_actions.py",
             "experiment.py", "requirements.txt")
    paths = {name: HERE / name for name in names}
    for name in ("motion_engine.h", "motion_bank.h", "factory_keyframes.h", "spider_uart.h",
                 "motion.cpp", "servo_output.h", "leg_channels.h"):
        relative = "firmware/spider/src/" + name
        paths[relative] = HERE.parents[1] / relative
    relative = "firmware/spider/tools/motion_bank.py"
    paths[relative] = HERE.parents[1] / relative
    relative = "providers/robot-vision/spider_factory_routines.py"
    paths[relative] = HERE.parents[1] / relative
    return {name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name, path in paths.items()}


def runtime_versions():
    versions = {"python": platform.python_version()}
    for package in ("numpy", "mujoco"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = "unavailable"
    return versions


def skill_sources(paths, robot, selections=None):
    """Combine disjoint action searches without losing their source provenance."""
    if paths is None:
        return {}, {}
    if isinstance(paths, (str, Path)):
        paths = [Path(paths)]
    choices = {}
    selected_paths = {name: str(Path(path).resolve()) for name, path in (selections or {}).items()}
    for path in map(Path, paths):
        spec = json.loads((path / "skills-config.json").read_text())
        if spec["robot"] != robot:
            raise ValueError("forward and skill robot profiles differ")
        state = json.loads((path / "skills-state.json").read_text())
        for name, winner in state["best"].items():
            if name not in ALL_ACTIONS:
                raise ValueError("unregistered skills action: " + name)
            choices.setdefault(name, []).append((winner, {
                "run": str(path.resolve()), "config_sha256": digest(spec),
                "generation": state["generation"], "spec": spec}))
    if set(selected_paths) - set(choices):
        raise ValueError("explicit action source has no trained winner")
    best, sources = {}, {}
    for name, options in choices.items():
        if name in selected_paths:
            options = [x for x in options if x[1]["run"] == selected_paths[name]]
            if not options:
                raise ValueError("explicit action source was not supplied for " + name)
        if len(options) != 1:
            raise ValueError("ambiguous action appears in multiple skills runs: " + name)
        best[name], sources[name] = options[0]
    return best, sources


def generate(forward, skills=None, include_jump=False, frame_ms=20, actions=None,
             max_error_deg=None, action_sources=None, action_errors=None):
    """Inspect historical winners without claiming qualification or writing a bank."""
    config = json.loads((forward / "config.json").read_text())
    robot = config["robot"]
    reference = json.loads((HERE / "profiles/lafvin.json").read_text())
    if robot["legs"] != reference["legs"]:
        raise ValueError("unexpected actuator mapping")
    out = {}
    if skills:
        best, _ = skill_sources(skills, robot, action_sources)
        # A complete bank is the default. A missing action is an error, never
        # an implicit factory fallback advertised as a trained replacement.
        requested = ALL_ACTIONS if actions is None else actions
        for name in requested:
            if name not in best:
                if name == "forward":
                    continue
                raise ValueError("skills run is missing requested action: " + name)
            if name in named_actions.NAMES:
                out[name] = named_actions.program(robot, name, best[name]["params"])
            else:
                out[name] = maneuver_program(robot, name, best[name]["params"], frame_ms)
    elif include_jump:
        raise ValueError("jump requires a skills run")
    # A selected forward maneuver can use the wider locomotion family. Do
    # not construct an unused legacy-forward fallback before that selection;
    # its different parameter bounds can reject an otherwise valid bank.
    if "forward" not in out and (actions is None or "forward" in actions):
        params = json.loads((forward / "state.json").read_text())["best"]["params"]
        out["forward"] = forward_program(robot, params, frame_ms)
    if actions is not None:
        if not actions or len(set(actions)) != len(actions) or set(actions) - set(out):
            raise ValueError("requested actions must be unique available trained actions")
        out = {name: out[name] for name in actions}
    overrides = action_errors or {}
    if set(overrides) - set(out):
        raise ValueError("compression override must name an included action")
    tolerances = {name: overrides.get(name, max_error_deg) for name in out}
    if any(value is not None and (not math.isfinite(value) or value < 0)
           for value in tolerances.values()):
        raise ValueError("compression tolerances must be finite and nonnegative")
    out = {name: (program if tolerances[name] is None else
                  compress_program(program, tolerances[name], repeat=name in TRAVEL_ACTIONS))
           for name, program in out.items()}
    return out


def _covered(result, suite):
    if not suite.get("holdout") or result.get("passed") is not True:
        return False
    for group, keys, label in (("holdout", ("cases", "fine_cases"), "verification"),
                               ("train", ("training_cases", "training_fine_cases"), "training")):
        expected = {r["id"] for r in suite.get(group, [])}
        if len(expected) != len(suite.get(group, [])):
            return False
        for key in keys:
            rows = result.get(key, [] if not expected else None)
            if (not isinstance(rows, list) or len(rows) != len(expected)
                    or {r.get("case") for r in rows} != expected
                    or any(r.get("passed") is not True or r.get("group") != label for r in rows)):
                return False
    return True


def _physics_action(job):
    robot, suite, name, program, bank = job
    from exported_qualification import evaluate_exported_program
    try:
        return evaluate_exported_program(robot, suite, name, program, bank=bank)
    except Exception as exc:
        return {"passed": False, "error": f"{type(exc).__name__}: {exc}"}


def qualify_programs(robot, suite, programs, *, evaluator=None, action_suites=None, workers=1):
    """Evaluate these exact frames, including interpolation and repeated loops."""
    if type(workers) is not int or workers < 1:
        raise ValueError("qualification workers must be a positive integer")
    if evaluator is not None and workers != 1:
        raise ValueError("parallel qualification requires the built-in physical evaluator")
    report = {"schema": 1, "kind": "exact_motion_bank_simulation",
              "passed": False, "exported": False, "hardware_status": "unverified",
              "qualification_source": source_fingerprint(),
              "runtime_versions": runtime_versions(),
              "robot_sha256": digest(robot), "requested_actions": sorted(programs),
              "inputs": {"robot": robot, "suites": {
                  digest(selected): selected for selected in
                  [suite, *(action_suites or {}).values()]}},
              "actions": {}}
    try:
        data = pack(programs)
    except ValueError as exc:
        report["packing_error"] = str(exc)
        return report
    report.update(artifact_sha256=hashlib.sha256(data).hexdigest(), artifact_bytes=len(data),
                  total_frames=sum(len(p["frames"]) for p in programs.values()))
    evaluated = None
    if workers > 1:
        from concurrent.futures import ProcessPoolExecutor
        jobs = [(robot, (action_suites or {}).get(name, suite), name, program, programs)
                for name, program in programs.items()]
        with ProcessPoolExecutor(workers) as pool:
            evaluated = dict(zip(programs, pool.map(_physics_action, jobs)))
    elif evaluator is None:
        from functools import partial
        from exported_qualification import evaluate_exported_program
        evaluator = partial(evaluate_exported_program, bank=programs)
    for name, program in programs.items():
        selected = (action_suites or {}).get(name, suite)
        try:
            result = (evaluated[name] if evaluated is not None
                      else evaluator(robot, selected, name, program))
            if not isinstance(result, dict):
                raise ValueError("qualification did not return evidence")
            result = dict(result)
            result["passed"] = _covered(result, selected)
        except Exception as exc:
            result = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}
        result.update(program_sha256=hashlib.sha256(pack({name: program})).hexdigest(),
                      suite_sha256=digest(selected), frame_ms=program.get("frame_ms", 20))
        report["actions"][name] = result
    report["passed"] = bool(report["actions"]) and all(r["passed"] for r in report["actions"].values())
    return report


def write_qualified(programs, path, report):
    """A report for different bytes or missing action evidence cannot authorize export."""
    data = pack(programs)
    if (report.get("passed") is not True
            or report.get("artifact_sha256") != hashlib.sha256(data).hexdigest()
            or set(report.get("actions", {})) != set(programs)
            or any(r.get("passed") is not True for r in report["actions"].values())
            or report.get("qualification_source") != source_fingerprint()
            or report.get("runtime_versions") != runtime_versions()):
        raise ValueError("the exact current-source motion bank has not passed qualification")
    save(programs, path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != report["artifact_sha256"]:
        raise IOError("written bank digest mismatch")
    report["exported"] = True
    path.with_suffix(".json").write_text(json.dumps(programs, indent=2) + "\n")
    path.with_suffix(".qualification.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("forward", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--skills", type=Path, nargs="+",
                   help="One or more disjoint action searches; every action keeps its original provenance")
    p.add_argument("--action-source", action="append", default=[], metavar="NAME=RUN",
                   help="Explicit winner selection when independently updated runs overlap")
    p.add_argument("--include-jump", action="store_true")
    p.add_argument("--max-error-deg", type=float,
                   help="Explicit keyframe compression tolerance; compressed bytes are requalified")
    p.add_argument("--action-error", action="append", default=[], metavar="NAME=DEGREES",
                   help="Explicit per-action compression tolerance; each changed program is requalified")
    p.add_argument("--workers", type=int, default=4,
                   help="Independent action qualification processes; physics and acceptance are unchanged")
    p.add_argument("--frame-ms", choices=(20, 40), type=int, default=20,
                   help="Explicit target resolution; every selected resolution is qualified again")
    p.add_argument("--actions", nargs="+", help="Explicit subset of generated action names")
    p.add_argument("--inspect-only", action="store_true",
                   help="Write candidate JSON only; do not qualify or create device-install files")
    args = p.parse_args()
    if args.include_jump and not args.skills:
        p.error("jump requires --skills")
    if not args.skills and args.actions is None and not args.inspect_only:
        p.error("a complete bank requires --skills; use --actions for an explicit subset")
    selections = {}
    for item in args.action_source:
        name, separator, path = item.partition("=")
        if not separator or not path or name not in ALL_ACTIONS or name in selections:
            p.error("--action-source requires unique registered NAME=RUN entries")
        selections[name] = path
    tolerances = {}
    for item in args.action_error:
        name, separator, value = item.partition("=")
        try:
            tolerance = float(value)
        except ValueError:
            p.error("--action-error requires unique registered NAME=DEGREES entries")
        if (not separator or name not in ALL_ACTIONS or name in tolerances
                or not math.isfinite(tolerance) or tolerance < 0):
            p.error("--action-error requires unique names and finite nonnegative degrees")
        tolerances[name] = tolerance
    motions = generate(args.forward, args.skills, args.include_jump, args.frame_ms,
                       args.actions, args.max_error_deg, selections, tolerances)
    if args.inspect_only:
        target = args.output.with_suffix(".candidate.json")
        target.write_text(json.dumps({"qualified": False, "frame_ms": args.frame_ms,
                                      "programs": motions}, indent=2) + "\n")
        print(f"Unqualified candidate: {target}; no motion bank or install request written")
        return 0
    spec = json.loads((args.forward / "config.json").read_text())
    action_suites = {}
    if args.skills:
        skill_best, sources = skill_sources(args.skills, spec["robot"], selections)
        action_suites = {name: row["spec"]["suite"] for name, row in sources.items()
                         if name in motions}
    report = qualify_programs(spec["robot"], spec["suite"], motions,
                              action_suites=action_suites, workers=args.workers)
    report["coverage"] = {
        "required_motion_names": list(ALL_ACTIONS), "included": list(motions),
        "complete_motion_set": set(motions) == set(ALL_ACTIONS),
        "explicit_subset": args.actions is not None,
        "explicit_action_sources": selections,
        "explicit_action_compression": tolerances,
        "reference_only": {"zero": "Compiled supported-leg assembly-calibration pose; not a carpet gait"},
    }
    report["compression"] = {name: p.get("compression") for name, p in motions.items()}
    report["training_source"] = {"forward": spec.get("source", {})}
    if args.skills:
        report["training_source"]["skills"] = {
            name: {"run": row["run"], "config_sha256": row["config_sha256"],
                   "generation": row["generation"], "source": row["spec"].get("source", {})}
            for name, row in sources.items() if name in motions}
        report["action_training_source"] = {
            name: "skills" if name in skill_best else "forward" for name in motions}
    report_path = args.output.with_suffix(".qualification.json")
    if not report["passed"]:
        report["output_existing_untouched"] = args.output.exists()
        args.output.with_suffix(".candidate.json").write_text(
            json.dumps({"qualified": False, "programs": motions}, indent=2) + "\n")
        report_path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        print(f"Export rejected; exact playback did not qualify. Evidence: {report_path}", file=sys.stderr)
        return 1
    write_qualified(motions, args.output, report)
    print(f"Exact exported simulation qualified: {report_path}; hardware remains unverified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
