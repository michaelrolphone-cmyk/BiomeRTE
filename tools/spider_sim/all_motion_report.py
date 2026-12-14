"""Build a self-contained full-bank report from exact qualification sidecars.

Stored qualification is the evidence. Optional animation is a fresh replay of
the same artifact and is included only after its selected-case metrics agree.
No device connection, training directory, or navigation result is required.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from export_bank import ALL_ACTIONS, TRAVEL_ACTIONS, digest, pack, source_fingerprint, runtime_versions
from gaits import PLANT
from maneuvers import Body, Flight, score_trial
import named_actions
from playback import sample_program


HERE = Path(__file__).resolve().parent
METRICS = ("passed", "failed", "x_mm", "y_mm", "yaw_deg", "tilt_deg", "seconds",
           "score", "speed_mm_s", "lateral_mm", "turn_deg", "drift_mm", "air_ms",
           "rise_mm", "gap_mm", "stable", "foot_clearance", "named_checks", "named_evidence")


def export_stem(path):
    value = str(Path(path))
    for suffix in (".qualification.json", ".candidate.json", ".mb01", ".mb", ".json", ".html"):
        if value.endswith(suffix):
            return Path(value[:-len(suffix)])
    return Path(value)


def sidecar(stem, suffix):
    return Path(str(stem) + suffix)


def metric_differences(expected, actual):
    """Strict numerical agreement, with tolerance only for floating-point noise."""
    differences = []

    def compare(a, b, path):
        if len(differences) >= 12:
            return
        if isinstance(a, dict):
            if not isinstance(b, dict) or set(a) != set(b):
                differences.append(path + ": evidence keys differ")
            else:
                for key in a:
                    compare(a[key], b[key], path + "." + key)
        elif isinstance(a, list):
            if not isinstance(b, list) or len(a) != len(b):
                differences.append(path + ": evidence lengths differ")
            else:
                for i, (x, y) in enumerate(zip(a, b)):
                    compare(x, y, f"{path}[{i}]")
        elif isinstance(a, bool) or a is None or isinstance(a, str):
            if type(a) is not type(b) or a != b:
                differences.append(f"{path}: stored {a!r}, replay {b!r}")
        elif isinstance(a, (int, float)):
            if (not isinstance(b, (int, float)) or isinstance(b, bool)
                    or not math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-6)):
                differences.append(f"{path}: stored {a!r}, replay {b!r}")
        elif a != b:
            differences.append(path + ": values differ")

    for key in METRICS:
        if key in expected:
            if key not in actual:
                differences.append(key + ": missing from replay")
            else:
                compare(expected[key], actual[key], key)
    if "passed" not in expected:
        differences.append("stored case has no explicit acceptance result")
    return differences


def _points(body):
    return np.round(1000 * np.vstack((body.d.xpos[1:], body.d.geom_xpos[body.toes])), 2).tolist()


def _timeline(sampled, count):
    times = [t / 1000 for t in sampled["times_ms"][1:]]
    times.extend(sampled["times_ms"][-1] / 1000 + .02 * i for i in range(1, 26))
    if count > len(times):
        raise ValueError("recorded trace exceeds the executed command schedule")
    return [0.0] + times[:count]


def replay_program(robot, suite, name, program, expected, bank):
    """Replay exact frames on a selected case; reject any evidence disagreement."""
    case = next((c for c in suite["holdout"] if c["id"] == expected["case"]), None)
    if case is None:
        raise ValueError("stored case is absent from its saved suite")
    integration = float(expected.get("integration_ms", 2.0))
    substeps = round(20 / integration)
    if substeps < 1 or not math.isclose(20 / substeps, integration, abs_tol=1e-9):
        raise ValueError("unsupported stored integration interval")
    scene = {"qualification": suite.get("qualification", {}),
             **suite["terrains"][case["terrain"]], **case}
    if name == "jump":
        scene.pop("ridge_mm", None)
    body = Body(robot, scene, substeps)
    label = "from stand"
    compared = expected
    if name == "stand":
        transitions = expected.get("transitions", [])
        compared = next((r for r in transitions if r.get("from_action") == "lie"), None)
        if compared is None:
            raise ValueError("no verified stand-from-lie transition; no no-op animation substituted")
        source_name = compared["from_action"]
        source = bank.get(source_name)
        if source is None:
            source = (named_actions.reference_program(source_name)
                      if source_name in named_actions.POSES else named_actions.program(robot, source_name))
        prepared = named_actions.trial(body, source_name, program_override=source)
        evidence = prepared["named_evidence"]
        stable = (not prepared["failed"] and evidence["final_contact_count"] >= 3
                  and evidence["final_speed"] < .1 and evidence["final_joint_error_deg"] <= 10)
        initial = _points(body)
        starting_target = source["frames"][-1][:8]
        sampled = sample_program(program, repeat=False, tick_ms=10, start_angles=starting_target)
        actual = named_actions.trial(body, "stand", record=True, program_override=program,
                                     reset=False, start_angles=starting_target)
        actual["passed"] = bool(actual["passed"] and stable)
        if not stable:
            actual["score"] = -500.0
        label = "stand from the actual " + source_name + " terminal pose"
    elif name in named_actions.NAMES:
        body.reset()
        initial = _points(body)
        sampled = sample_program(program, repeat=False, tick_ms=10)
        actual = named_actions.trial(body, name, record=True, program_override=program)
    else:
        body.reset(record=True)
        initial = _points(body)
        jumping = name == "jump"
        sampled = sample_program(program, cycles=None if jumping else 4,
                                 repeat=not jumping, tick_ms=10)
        commands = np.asarray(sampled["targets_deg"], dtype=float)
        flight = Flight(body) if jumping else None
        for i, row in enumerate(commands[:-1]):
            if body.failed:
                break
            q = (row - PLANT)[body.channels] * body.sign
            dt = (sampled["times_ms"][i + 1] - sampled["times_ms"][i]) / 1000
            body.tick(q, flight, dt)
        final_target = (commands[-1] - PLANT)[body.channels] * body.sign
        for _ in range(25):
            if body.failed:
                break
            body.tick(final_target, flight)
        direction = {"backward": "back", "shift_left": "left", "shift_right": "right",
                     "turn_left": "ccw", "turn_right": "cw"}.get(name, name)
        actual = score_trial(body, direction, flight)
    differences = metric_differences(compared, actual)
    if differences:
        raise ValueError("replay differs from stored qualification: " + "; ".join(differences))
    trace = body.trace or []
    if not trace:
        raise ValueError("no executed trajectory was recorded")
    return {"case": case["id"], "integration_ms": integration, "servo_tick_ms": 10,
            "starting_state": label, "metrics_verified": True,
            "comparison_tolerance": {"absolute": 1e-6, "relative": 1e-7},
            "times_s": _timeline(sampled, len(trace)), "frames_mm": [initial] + trace,
            "scene": scene, "result": {k: actual[k] for k in METRICS if k in actual
                                       and k not in ("foot_clearance", "named_evidence")}}


def build_report(path, *, no_replay=False, case_id=None, actions=None):
    stem = export_stem(path)
    qualification_path = sidecar(stem, ".qualification.json")
    qualification = json.loads(qualification_path.read_text()) if qualification_path.exists() else {}
    manifest_path = sidecar(stem, ".json" if qualification.get("exported") else ".candidate.json")
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    programs = manifest.get("programs", manifest)
    if not isinstance(programs, dict):
        raise ValueError("motion manifest must contain a program mapping")
    if not qualification and not programs:
        raise FileNotFoundError("No qualification or candidate sidecar for " + str(stem))
    required = qualification.get("coverage", {}).get("required_motion_names", list(ALL_ACTIONS))
    names = list(dict.fromkeys([*required, *qualification.get("actions", {}), *programs]))
    selected = set(names if actions is None else actions)
    if selected - set(names):
        raise ValueError("unknown replay action: " + ", ".join(sorted(selected - set(names))))
    current_source = source_fingerprint()
    saved_source = qualification.get("qualification_source", {})
    changed = sorted(k for k in set(current_source) | set(saved_source)
                     if current_source.get(k) != saved_source.get(k))
    source_match = bool(saved_source) and not changed
    artifact = {"manifest_available": bool(programs), "manifest_file": manifest_path.name,
                "stored_sha256": qualification.get("artifact_sha256"),
                "total_frames": (sum(len(p.get("frames", [])) for p in programs.values())
                                 if programs else qualification.get("total_frames")),
                "frame_limit": 512, "action_limit": 16, "bank_file_available": False}
    if programs:
        try:
            packed = pack(programs)
            artifact.update(bytes=len(packed), computed_sha256=hashlib.sha256(packed).hexdigest(),
                            packable=True)
        except (TypeError, KeyError, ValueError) as exc:
            artifact.update(packable=False, packing_error=str(exc))
    else:
        artifact.update(packable=False, packing_error="Exact program sidecar is unavailable")
    artifact["matches_evidence"] = bool(artifact.get("computed_sha256") and
                                          artifact.get("computed_sha256") == artifact["stored_sha256"])
    for suffix in (".mb01", ".mb"):
        binary = sidecar(stem, suffix)
        if binary.exists():
            actual_hash = hashlib.sha256(binary.read_bytes()).hexdigest()
            artifact.update(bank_file_available=True, bank_file=binary.name, bank_sha256=actual_hash,
                            bank_matches_evidence=actual_hash == artifact["stored_sha256"])
            break
    inputs = qualification.get("inputs", {})
    robot, suites = inputs.get("robot"), inputs.get("suites", {})
    rows = []
    for name in names:
        evidence = qualification.get("actions", {}).get(name, {})
        program = programs.get(name)
        cases, fine = evidence.get("cases", []), evidence.get("fine_cases", [])
        row = {"name": name, "required": name in required, "program_available": program is not None,
               "status": ("passed" if evidence.get("passed") is True else "failed") if evidence else "not evaluated",
               "cases_passed": sum(r.get("passed") is True for r in cases), "cases_total": len(cases),
               "fine_passed": sum(r.get("passed") is True for r in fine), "fine_total": len(fine),
               "frames": len(program["frames"]) if program else None,
               "duration_ms": sum(r[8] for r in program["frames"]) if program else None,
               "compression": program.get("compression") if program else qualification.get("compression", {}).get(name),
               "evidence": evidence, "program": program, "replay": None}
        reason = None
        if no_replay or name not in selected:
            reason = "Replay was not requested for this action."
        elif not program:
            reason = "Exact candidate or exported program is unavailable."
        elif not artifact["matches_evidence"]:
            reason = "Program bytes do not match a stored qualification digest."
        elif artifact.get("bank_matches_evidence") is False and qualification.get("exported"):
            reason = "Exported bank bytes disagree with their qualification."
        elif not source_match:
            reason = "Current model or playback source differs from the evaluated source."
        elif not robot or evidence.get("suite_sha256") not in suites:
            reason = "Saved robot or verification-suite inputs are unavailable."
        else:
            suite = suites[evidence["suite_sha256"]]
            if digest(robot) != qualification.get("robot_sha256") or digest(suite) != evidence["suite_sha256"]:
                reason = "Saved simulation inputs fail their qualification digests."
            else:
                expected = next((r for r in cases if case_id is None or r.get("case") == case_id), None)
                if expected is None:
                    reason = "No stored result for the selected verification case."
                else:
                    try:
                        row["replay"] = replay_program(robot, suite, name, program, expected, programs)
                    except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
                        reason = str(exc)
        row["replay_note"] = reason
        rows.append(row)
    coverage = qualification.get("coverage", {})
    return {
        "schema": 1, "title": "Spider complete motion-bank evidence",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "qualification_file": qualification_path.name, "qualification_available": bool(qualification),
        "stored_passed": qualification.get("passed") is True,
        "exported": qualification.get("exported") is True,
        "hardware_status": "unverified", "artifact": artifact,
        "required_names": required, "coverage": coverage,
        "complete_program_set": set(required).issubset(programs),
        "packing_error": qualification.get("packing_error"),
        "actions": rows, "selected_case": case_id,
        "source": {"matches": source_match, "changed_files": changed,
                   "evaluated": saved_source, "current": current_source,
                   "evaluated_runtime": qualification.get("runtime_versions", {}),
                   "current_runtime": runtime_versions()},
        "training_source": qualification.get("training_source", {}),
        "action_training_source": qualification.get("action_training_source", {}),
        "inputs": inputs,
        "zero_reference": coverage.get("reference_only", {}).get("zero",
            "Compiled supported-leg assembly-calibration reference; not a learned carpet action"),
    }


def write_report(path, output=None, **kwargs):
    data = build_report(path, **kwargs)
    output = Path(output) if output is not None else sidecar(export_stem(path), ".html")
    encoded = json.dumps(data, separators=(",", ":"), allow_nan=False)
    # The report is one offline document. Prevent source strings from closing
    # its script element; DOM rendering also uses textContent for evidence.
    encoded = encoded.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text((HERE / "all_motions.html").read_text().replace("__DATA__", encoded))
    return output, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank", type=Path, help="Bank .mb01/.mb path or export stem")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--case", dest="case_id", help="One saved verification case for every replay")
    parser.add_argument("--actions", nargs="+", help="Replay only these names; the evidence table still shows all actions")
    parser.add_argument("--no-replay", action="store_true", help="Render stored evidence without rerunning physics")
    args = parser.parse_args()
    output, data = write_report(args.bank, args.output, no_replay=args.no_replay,
                                case_id=args.case_id, actions=args.actions)
    count = sum(r["replay"] is not None for r in data["actions"])
    print(f"{output}: {len(data['actions'])} actions, {count} verified replays; hardware unverified")


if __name__ == "__main__":
    main()
