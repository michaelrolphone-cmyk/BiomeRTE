"""Reproject one retained, unregistered gimbal scan, preserving its pinned source revision."""
import argparse
import json
from pathlib import Path

import numpy as np

from range_world import RangeWorld
from robot_profiles import model_definition, robot_identity
from rover_gimbal import capture_mount, projection


def revised_frame(frame, model, session, source_revision):
    view = frame.get("parked_view") or []
    if len(view) != 5 or view[:2] != [session, "rover-gimbal-s3"] or frame.get("heads") != ["front"]:
        raise ValueError("stationary_session_identity_mismatch")
    if "projection" in frame or "capture_monotonic_us" not in frame or len(frame["ends"]) != len(frame["zones"]):
        raise ValueError("expected_original_stationary_frame")
    tick = frame["capture_monotonic_us"]
    row = dict(observed_monotonic_us=tick,
               gimbal=dict(observed_monotonic_us=tick, settled=True, pan_deg=view[-2], tilt_deg=view[-1]))
    # This release's original projection was positive pan left, positive tilt up,
    # and inverted both zone axes. The old measured endpoints retain the ranges.
    old_model = dict(model, pan_positive="left", tilt_positive="up")
    before = np.asarray(capture_mount(old_model, row))
    after = np.asarray(capture_mount(model, row))
    origin = np.asarray(frame["origins"])
    if not np.allclose(origin, before[:3,3], rtol=0, atol=1e-6):
        raise ValueError("acquired_mount_offset_mismatch")
    axis = projection(model)
    reflection = np.diag([1 if axis["flip_x"] else -1, 1 if axis["flip_y"] else -1, 1])
    rotation = before[:3,:3] @ reflection @ after[:3,:3].T
    ends = (np.asarray(frame["ends"]) - origin) @ rotation + after[:3,3]
    return dict(frame, ends=ends.tolist(), origins=[after[:3,3].tolist() for _ in ends],
                normals=(np.asarray(frame["normals"]) @ rotation).tolist(),
                projection=axis, projection_source_revision=source_revision)


def repair(world, map_id, session, source_revision, model, *, apply=False):
    def read(revision):
        latest = next((updated for robot,mid,_,updated in world.submaps(revision)
                       if (robot,mid) == ("rover",map_id)), None)
        if latest is None:
            raise ValueError("unknown_stationary_map")
        frames = list(world.frames(revision, "rover", map_id).values())
        if all(f.get("projection_source_revision") == source_revision and f.get("projection") == projection(model)
               and (f.get("parked_view") or [None])[0] == session for f in frames):
            return latest, []
        if latest != source_revision or ("rover", map_id) in world.links(revision):
            raise ValueError("stationary_map_changed_or_registered")
        return latest, [revised_frame(frame, model, session, source_revision) for frame in frames]

    revision, updates = read(world.revision)
    if apply and updates:
        # A writer in another process can append between preview and commit.
        # Check inside the same SQLite write transaction as all replacement rows.
        from range_world import encoded
        def write(new_revision):
            _, rows = read(new_revision-1)
            if not rows:
                raise ValueError("stationary_projection_already_applied")
            world.db.executemany("INSERT INTO range_frames VALUES(?,?,?,?,?,?)", [
                (world.world_id, "rover", map_id, row["key"], new_revision, encoded(row)) for row in rows])
        revision = world._write(write)
    return dict(map_id=map_id, session_id=session, source_revision=source_revision,
                revision=revision, keyframe_count=len(updates), applied=apply and bool(updates))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--map-id", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--source-revision", required=True, type=int)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    state = args.state.expanduser()
    config = json.loads((state/"config.json").read_text())
    model = model_definition(state, robot_identity(config), config=config)
    if model.get("model_id") != "rover-c3-gimbal-v1":
        raise ValueError("expected_rover_gimbal_model")
    settings = config["mapping"]
    db = Path(settings["world_db"]).expanduser().resolve(strict=True)
    world = RangeWorld(db, settings["world_id"], settings.get("resolution_m", .1))
    try:
        print(json.dumps(repair(world, args.map_id, args.session_id, args.source_revision,
                                model["gimbal"], apply=args.apply)))
    finally:
        world.close()
