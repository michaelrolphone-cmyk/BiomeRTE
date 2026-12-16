"""Enroll existing range owners in a shared space while preserving their observations."""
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
    db = Path(mapping.get("world_db", state / "range-world.sqlite3")).expanduser().resolve(strict=True)
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as connection:
        if not connection.execute("SELECT 1 FROM range_meta WHERE world=?", (mapping["world_id"],)).fetchone():
            raise ValueError(f"{robot} range database does not contain its configured world")
    item = dict(robot_id=robot, world_id=mapping["world_id"], world_db=str(db))
    if room is None:
        return config, dict(item, registration="local_reference")
    old_room = read(Path(config["shared_room_survey"]).expanduser())
    if any(old_room[k] != room[k] for k in ("world_id", "reference", "axes", "units")):
        raise ValueError(f"{robot} has a different surveyed reference")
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


def configure(states, survey, manifest, *, apply=False, anchor_revisions=None, space_id=None, local_reference=None, additional=False):
    manifest = Path(manifest).expanduser().resolve()
    states = sorted({Path(s).expanduser().resolve(strict=True) for s in states})
    if not states:
        raise ValueError("At least one range owner is required")
    if survey is None:
        if not isinstance(space_id, str) or not space_id or not isinstance(local_reference, dict) or anchor_revisions:
            raise ValueError("An unsurveyed space needs a space ID and one recorded local reference")
        if space_id == local_reference.get("world_id"):
            raise ValueError("A new unsurveyed space needs its own ID")
        room = None
        frame = dict(world_id=space_id, local_reference=local_reference)
    else:
        if space_id is not None or local_reference is not None:
            raise ValueError("Choose one room reference")
        survey = Path(survey).expanduser().resolve(strict=True)
        room = read(survey)
        if (room["schema"], room["units"], room["axes"]) != ("rover.survey.world/1", "m", ["east", "north", "up"]):
            raise ValueError("A metric east/north/up survey is required")
        frame = dict(world_id=room["world_id"], survey=str(survey))
    with ExitStack() as locks:
        if apply:
            manifest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            locks.enter_context(_exclusive_lock(manifest.with_suffix(".lock")))
            for state in states:
                locks.enter_context(_exclusive_lock(state / "service.lock"))
        previous = read(manifest) if manifest.exists() else {}
        if previous and any(previous.get(k) != value for k,value in frame.items()):
            raise ValueError("The existing shared-space manifest belongs to a different reference")
        sources = {s["robot_id"]: s for s in previous.get("sources", [])}
        configs = {}
        enrolled = set()
        for state in states:
            config, item = source(state, room, anchor_revisions or {})
            member = item["robot_id"]
            if member in enrolled or (member in sources and sources[member] != item):
                raise ValueError(f"Conflicting range owner {member}")
            enrolled.add(member)
            sources[member] = item
            mapping = config["mapping"]
            if additional:
                primary = mapping.get("shared_space")
                if not primary or survey is not None or Path(primary).resolve() == manifest:
                    raise ValueError("An additional local room needs a separate manifest and a primary room")
                rooms = mapping.setdefault("additional_shared_spaces", [])
                if str(manifest) not in rooms:
                    rooms.append(str(manifest))
            else:
                mapping["shared_space"] = str(manifest)
                if str(manifest) in mapping.get("additional_shared_spaces", []):
                    mapping["additional_shared_spaces"].remove(str(manifest))
            if survey is not None:
                config["shared_room_survey"] = str(survey)
            configs[state] = config
        if set(anchor_revisions or {}) - enrolled:
            raise ValueError("Unknown owner in explicit source survey revisions")
        if local_reference is not None:
            from local_room_reference import validate_reference
            ref_owner = local_reference.get("robot_id")
            if ref_owner not in sources:
                raise ValueError("Local reference owner is not enrolled")
            validate_reference(sources[ref_owner], local_reference)
        data = {**frame, "sources":[sources[k] for k in sorted(sources)]}
        if apply:
            # Publish the completed roster first. After an interruption a repeated
            # enrollment can finish selecting the same roster in either provider.
            if data != previous:
                atomic_json(manifest, data)
            for state, config in configs.items():
                path = state / "config.json"
                if read(path) != config:
                    atomic_json(path, config)
        return {"world_id": frame["world_id"], "manifest": str(manifest), "owners": sorted(sources),
                "state": "applied" if apply else "prepared"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", action="append", type=Path, required=True)
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument("--survey", type=Path)
    origin.add_argument("--local-reference", nargs=4, metavar=("OWNER","SOURCE_WORLD","MAP","REVISION"))
    parser.add_argument("--space-id", help="Stable ID for the new local-reference space")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--source-survey-revision", nargs=2, action="append", default=[], metavar=("OWNER","REVISION"),
                        help="Witnessed native surveyed-start revision for an existing source frame")
    parser.add_argument("--additional", action="store_true", help="Keep the primary world selected and expose this local-reference world by its ID")
    parser.add_argument("--apply", action="store_true")
    options = parser.parse_args()
    reference = None
    if options.local_reference:
        owner, world, submap, rev = options.local_reference
        try:
            reference = dict(robot_id=owner,world_id=world,map_id=submap,revision=int(rev))
        except ValueError:
            parser.error("Local reference revision must be an integer")
    print(json.dumps(configure(options.state, options.survey, options.manifest, apply=options.apply,
                               anchor_revisions=dict(options.source_survey_revision), space_id=options.space_id,
                               local_reference=reference, additional=options.additional)))
