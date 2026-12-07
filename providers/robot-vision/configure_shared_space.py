"""Enroll existing range owners in a surveyed space without copying observations."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sqlite3

from robot_profiles import robot_identity
from setup_macos_app import _exclusive_lock
from vision_config import atomic_json


def read(path):
    return json.loads(path.read_bytes())


def source(state, room, anchor_revisions):
    config = read(state / "config.json")
    robot = robot_identity(config)["robot_id"]
    mapping = config["mapping"]
    old_room = read(Path(config["shared_room_survey"]).expanduser())
    if any(old_room[k] != room[k] for k in ("world_id", "reference", "axes", "units")):
        raise ValueError(f"{robot} has a different surveyed reference")
    db = Path(mapping.get("world_db", state / "range-world.sqlite3")).expanduser().resolve(strict=True)
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as connection:
        if not connection.execute("SELECT 1 FROM range_meta WHERE world=?", (mapping["world_id"],)).fetchone():
            raise ValueError(f"{robot} range database does not contain its configured world")
    item = dict(robot_id=robot, world_id=mapping["world_id"], world_db=str(db))
    if config.get("hardware_revision") == "rover-c3-gimbal-v1":
        item["registration"] = "gimbal_surveyed_start_enu"
    else:
        binding = mapping.get("surveyed_start")
        if not isinstance(binding, dict) or (binding.get("range_world_id"), binding.get("room_world_id"),
                binding.get("origin")) != (item["world_id"], room["world_id"], "floor_at_surveyed_start"):
            raise ValueError(f"{robot} lacks a surveyed-start binding for this room")
        item.update(registration="surveyed_start", surveyed_start=binding,
                    source_survey_revision=anchor_revisions.get(robot, binding.get("source_survey_revision", room["survey_revision"])))
    return config, item


def configure(states, survey, manifest, *, apply=False, anchor_revisions=None):
    survey = Path(survey).expanduser().resolve(strict=True)
    manifest = Path(manifest).expanduser().resolve()
    states = sorted({Path(s).expanduser().resolve(strict=True) for s in states})
    if not states:
        raise ValueError("At least one range owner is required")
    room = read(survey)
    if (room["schema"], room["units"], room["axes"]) != ("rover.survey.world/1", "m", ["east", "north", "up"]):
        raise ValueError("A metric east/north/up survey is required")
    with ExitStack() as locks:
        if apply:
            manifest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            locks.enter_context(_exclusive_lock(manifest.with_suffix(".lock")))
            for state in states:
                locks.enter_context(_exclusive_lock(state / "service.lock"))
        previous = read(manifest) if manifest.exists() else {}
        if previous and (previous["world_id"], previous["survey"]) != (room["world_id"], str(survey)):
            raise ValueError("The existing shared-space manifest belongs to a different survey")
        sources = {s["robot_id"]: s for s in previous.get("sources", [])}
        configs = {}
        enrolled = set()
        for state in states:
            config, item = source(state, room, anchor_revisions or {})
            member = item["robot_id"]
            if member in enrolled or (member in sources and sources[member] != item):
                raise ValueError(f"Conflicting range owner {member}")
            enrolled.add(member)
            prior = config["mapping"].get("shared_space")
            if prior and Path(prior).expanduser().resolve() != manifest:
                raise ValueError(f"{member} already belongs to another shared space")
            sources[member] = item
            config["mapping"]["shared_space"] = str(manifest)
            config["shared_room_survey"] = str(survey)
            configs[state] = config
        if set(anchor_revisions or {}) - enrolled:
            raise ValueError("Unknown owner in explicit source survey revisions")
        data = dict(world_id=room["world_id"], survey=str(survey), sources=[sources[k] for k in sorted(sources)])
        if apply:
            # Publish the completed roster first. After an interruption a repeated
            # enrollment can finish selecting the same roster in either provider.
            if data != previous:
                atomic_json(manifest, data)
            for state, config in configs.items():
                path = state / "config.json"
                if read(path) != config:
                    atomic_json(path, config)
        return {"world_id": room["world_id"], "manifest": str(manifest), "owners": sorted(sources),
                "state": "applied" if apply else "prepared"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", action="append", type=Path, required=True)
    parser.add_argument("--survey", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--source-survey-revision", nargs=2, action="append", default=[], metavar=("OWNER","REVISION"),
                        help="Witnessed native surveyed-start revision for an existing source frame")
    parser.add_argument("--apply", action="store_true")
    options = parser.parse_args()
    print(json.dumps(configure(options.state, options.survey, options.manifest, apply=options.apply,
                               anchor_revisions=dict(options.source_survey_revision))))
