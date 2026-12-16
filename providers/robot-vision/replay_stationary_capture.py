"""Revision-pinned offline reconstruction from original enrolled-head JPEGs and ToF grids."""
import argparse
from bisect import bisect_left
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from gimbal_camera_fusion import visual_mount
from gimbal_capture_calibration import CaptureEstimator, capture_binding
from lidar_fusion import vl53l5cx_optics, zone_points
from range_world import RangeWorld, encoded
from robot_profiles import model_definition, robot_identity
from rover_gimbal import capture_mount, projection, valid_angles
from stationary_range_view import range_evidence


def read_capture(path, frames, session, model):
    views = [f.get("parked_view") or [] for f in frames]
    if not views or any(len(v) != 5 or v[0] != session or f.get("heads") != ["front"]
                        or f.get("pose_source") not in ("operator_stationary","signed_neutral_drive")
                        for f,v in zip(frames,views)):
        raise ValueError("unproven_stationary_session")
    streams = {(v[1],v[2]) for v in views}
    if len(streams) != 1 or len({tuple(v[-2:]) for v in views}) != len(views):
        raise ValueError("mixed_native_views")
    stream = streams.pop()
    # Admit only the portion independently witnessed by the original range graph.
    lo = min(f["capture_monotonic_us"] for f in frames)
    hi = max(f.get("last_fill_monotonic_us",f["capture_monotonic_us"]) for f in frames)
    manifest = path.read_bytes()
    digest = sha256(manifest)
    photos, ranges, heads = {}, {}, {}
    mode = None
    for line in manifest.splitlines():
        row = json.loads(line)
        tick = row["capture_monotonic_us"]
        if type(tick) is not int or not lo <= tick <= hi:
            continue
        if ((row["receiver_id"],row["boot_id"]) != stream or row["frame_id"] != f"{stream[1]}:{tick}"
                or row.get("camera_id") != "front" or (mode and (row["width"],row["height"]) != mode)):
            raise ValueError("mixed_rgb_capture_identity")
        mode = (row["width"],row["height"])
        name = row["file"]
        if Path(name).name != name or name != f"{stream[1]}_{tick}.jpg":
            raise ValueError("unexpected_capture_filename")
        if tick in photos:
            raise ValueError("duplicate_rgb_tick")
        jpeg_path = path.parent/name
        checksum = sha256(jpeg_path.read_bytes()).digest()
        digest.update(checksum)
        photos[tick] = row, (jpeg_path,checksum)
        raw = row["raw"]
        end = raw.get("observed_monotonic_us")
        pose = raw.get("gimbal") or {}
        if (type(end) is not int or not lo <= end <= tick or tick-end > 250000
                or pose.get("observed_monotonic_us") != end or not valid_angles(pose)
                or pose.get("valid") is not True or pose.get("scanning") is not True
                or raw.get("id") != "front" or raw.get("address_7bit") != 43):
            continue
        observation = (pose["pan_deg"],pose["tilt_deg"],pose.get("settled") is True)
        if end in heads and heads[end] != observation:
            raise ValueError("conflicting_gimbal_receipt")
        heads[end] = observation
        if (observation[2] and capture_mount(model,raw) is not None and raw.get("resolution") == 64
                and raw.get("ready") is True and raw.get("valid") is True):
            if end in ranges and (raw.get("distance_mm"),raw.get("target_status")) != (
                    ranges[end][1].get("distance_mm"),ranges[end][1].get("target_status")):
                raise ValueError("conflicting_range_receipt")
            ranges[end] = tick,raw
    if not photos or not ranges:
        raise ValueError("missing_causal_sensor_evidence")
    return photos,ranges,heads,sha256(manifest).hexdigest(),digest.hexdigest()


def fit_camera(photos, heads, model, state, sidecar=None, *, dense=False):
    head_ticks = sorted(heads)
    source = next(iter(photos.values()))[0]
    binding = capture_binding(model,source)
    estimator = CaptureEstimator(state,binding,dense=dense)
    exact = {}
    if sidecar and sidecar.is_file():
        for line in sidecar.read_text().splitlines():
            item = json.loads(line)
            if isinstance(item,list):
                fid,receiver,boot,tick,pose = item
            else:
                fid,receiver,boot,tick,pose = (item[k] for k in ("frame_id","receiver_id","boot_id",
                                                                  "capture_monotonic_us","capture_gimbal"))
            if tick not in photos:
                continue
            rgb = photos[tick][0]
            if (rgb["frame_id"],rgb["receiver_id"],rgb["boot_id"]) != (fid,receiver,boot):
                raise ValueError("mismatched_archived_exposure_pose")
            if valid_angles(pose) and pose.get("valid") and pose.get("observed_monotonic_us") == tick:
                exact[tick] = pose
    used, transit, provenance = Counter(),Counter(),{}
    last = {}
    for tick,(row,asset) in sorted(photos.items()):
        i = bisect_left(head_ticks,tick)
        bracket = None
        if i < len(head_ticks) and head_ticks[i] == tick:
            bracket = heads[tick]
        elif 0 < i < len(head_ticks):
            left,right = head_ticks[i-1:i+1]
            if tick-left <= 250000 and right-tick <= 250000 and heads[left] == heads[right]:
                bracket = heads[left]
        if tick in exact:
            pose = exact[tick]
            if pose.get("scanning") is not True:
                continue
            key = pose["pan_deg"],pose["tilt_deg"]
            stable = pose.get("settled") is True
            if bracket and bracket[2] and stable and key != bracket[:2]:
                raise ValueError("conflicting_native_rgb_bracket")
            evidence = "native_exposure_gimbal"
        elif bracket:
            key, stable = bracket[:2],bracket[2]
            evidence = "bracketed_settled_range_head" if stable else "transit"
        elif row.get("scanning") and valid_angles(row):
            # A label only for candidate image matches, never an exported range orientation.
            key,stable = (row["pan_deg"],row["tilt_deg"]),False
            evidence = "transit"
        else:
            continue
        if stable:
            if used[key] >= 2 or tick-last.get(key,-1000000) < 500000:
                continue
        elif transit[key] >= 2 or sum(transit.values()) >= 40:
            continue
        path, checksum = asset
        jpeg = path.read_bytes()
        if sha256(jpeg).digest() != checksum:
            raise ValueError("archived_jpeg_changed_during_replay")
        accepted = estimator.add_view(key,jpeg,row["frame_id"],settled=stable)
        if accepted.get("accepted"):
            provenance[row["frame_id"]] = evidence
            if stable:
                last[key] = tick
                used[key] += 1
            else:
                transit[key] += 1
    summary = estimator.solve()
    if (0,0) not in used or not summary.get("solved_views"):
        raise ValueError("no_independent_visual_solution")
    return estimator,summary,sum(used.values()),sum(transit.values()),provenance


def range_observations(world, map_id, session, revision, model, ranges, heads):
    axis = projection(model)
    optics = dict(vl53l5cx_optics(),flip_x=axis["flip_x"],flip_y=axis["flip_y"])
    observations = {}
    counts = Counter()
    def add(tick, aim, zone, ray, depth, source):
        key = (tick,aim)
        values = observations.setdefault(key,{})
        counts[source] += 1
        if zone in values:
            before = values[zone]
            if abs(before[1]-depth) > .00051 or not np.allclose(before[0],ray,atol=1e-5):
                raise ValueError("conflicting_native_range_for_tick_and_zone")
            counts["same_tick_zone_in_both"] += 1
        else:
            values[zone] = ray,depth
    for tick,(capture,raw) in ranges.items():
        pose = raw["gimbal"]
        for point in zone_points(raw,optics,capture):
            xyz = np.asarray(point["xyz_sensor_m"])
            if np.linalg.norm(xyz) <= 4.1:
                add(tick,(pose["pan_deg"],pose["tilt_deg"]),str(point["zone"]),
                    (xyz/point["depth_m"]).tolist(),point["depth_m"],"jpeg_packet_zones")
    # Original frames extended their zone list only on the native exposure that
    # filled a previously empty cell. Each range_frames revision retains that
    # tick and the previous geometry, including cells never sampled with a JPEG.
    identity = (world.world_id,"rover",map_id)
    with world.lock:
        versions = list(world.db.execute("SELECT key,rev FROM range_frames WHERE world=? AND robot=? AND map=? "
                 "AND rev<=? ORDER BY key,rev",(*identity,revision)))
    recorded = {}
    last_evidence_tick = {}
    for key,rev in versions:
        with world.lock:
            data, = world.db.execute("SELECT data FROM range_frames WHERE world=? AND robot=? AND map=? AND key=? AND rev=?",
                                     (*identity,key,rev)).fetchone()
        f = json.loads(data)
        view = f.get("parked_view",[])
        if len(view) != 5 or view[0] != session or view[1] != "rover-gimbal-s3":
            raise ValueError("mixed_historical_range_identity")
        if f.get("archive_replay"):
            continue  # A computed revision carries previous observations, never a new sensor exposure.
        known = recorded.setdefault(key,set())
        state = f.get("zone_evidence")
        tick = (state["last_tick_us"] if state else
                f.get("last_fill_monotonic_us",f["capture_monotonic_us"]))
        aim = tuple(view[-2:])
        if tick in heads and heads[tick] != (*aim,True):
            raise ValueError("conflicting_native_range_pose")
        heads[tick] = (*aim,True)
        original_axis = f.get("projection",dict(pan_positive="left",tilt_positive="up",flip_x=True,flip_y=True))
        if state:
            if last_evidence_tick.get(key) == tick:
                continue  # Later camera fits can reproject this same keyframe version.
            last_evidence_tick[key] = tick
            for zone,history in state["zones"].items():
                if history[-1][0] != tick:
                    continue
                ray = list(f["zone_rays"][zone])
                for i,flag in enumerate(("flip_x","flip_y")):
                    if axis[flag] != original_axis[flag]:
                        ray[i] = -ray[i]
                # Preserve original competing returns even if consensus withheld the point.
                add(tick,aim,zone,ray,history[-1][1],"native_keyframe_zones")
            continue
        old = f.get("head_mount")
        if old is None:
            old_model = dict(model,pan_positive=original_axis["pan_positive"],tilt_positive=original_axis["tilt_positive"])
            old = capture_mount(old_model,dict(observed_monotonic_us=tick,gimbal=dict(
                observed_monotonic_us=tick,settled=True,pan_deg=aim[0],tilt_deg=aim[1])))
        optical = (np.asarray(f["ends"])-np.asarray(f["origins"])) @ np.asarray(old)[:3,:3]
        for zone,xyz in zip(f["zones"],optical,strict=True):
            if zone in known:
                continue
            known.add(zone)
            depth = round(1000*xyz[2])/1000
            if depth < .02 or abs(xyz[2]-depth) > 1.e-5:
                raise ValueError("original_range_is_not_a_native_axial_millimetre")
            ray = xyz/xyz[2]
            for index,k in enumerate(("flip_x","flip_y")):
                if axis[k] != original_axis[k]:
                    ray[index] = -ray[index]
            add(tick,aim,str(zone),ray.tolist(),depth,"native_keyframe_zones")
    counts["native_tick_zones_recovered_beyond_jpegs"] = counts["native_keyframe_zones"] - counts["same_tick_zone_in_both"]
    counts["distinct_tick_zones"] = sum(map(len,observations.values()))
    return observations,dict(counts)


def recorded_orientations(world, map_id, session, revision, source_revision, source, digest, manifest_hash, photos, model):
    """Reuse only the original measured rotation of this exact archived exposure set."""
    native = world.frames(revision,"rover",map_id)
    original_views = {tuple(f["parked_view"]) for f in source}
    if not native or {tuple(f.get("parked_view",())) for f in native.values()} != original_views:
        raise ValueError("archived_rotation_view_mismatch")
    if next((r for robot,mid,_,r in world.submaps(revision) if (robot,mid)==("rover",map_id)),None)!=revision:
        raise ValueError("not_an_exact_rotation_revision")
    photos_ids = {row["frame_id"] for row,_ in photos.values()}
    estimates = {}
    for f in native.values():
        receipt = f.get("archive_replay") or {}
        if (receipt.get("analysis_kind")!="visual_rotation_and_depth_consensus" or receipt.get("source_revision")!=source_revision or
                receipt.get("capture_sha256")!=digest or receipt.get("manifest_sha256")!=manifest_hash):
            raise ValueError("archived_rotation_capture_digest_mismatch")
        axis = f.get("projection") or {}
        # Only the known output from the original unrectified JPEG solver can
        # use this path. It stored raw rotations separately from applied mounts.
        if (axis.get("pan_positive"),axis.get("tilt_positive"),axis.get("flip_x"),axis.get("flip_y"),
                axis.get("camera_optical_mirror_x",False)) != ("right","down",False,True,False):
            raise ValueError("unexpected_source_rotation_convention")
        view = f["parked_view"]
        aim = tuple(view[-2:])
        estimate = f.get("camera_rotation")
        if estimate is None and f.get("angular_status")=="awaiting_visual_orientation":
            continue
        if (not isinstance(estimate,dict) or estimate.get("source") not in ("camera_pure_rotation","calibrated_head_response")
                or (estimate.get("session_id"),estimate.get("boot_id"))!=(session,view[2])
                or estimate.get("rotation_basis","native_jpeg_optical")!="native_jpeg_optical"
                or not estimate.get("frame_ids") or not set(estimate["frame_ids"]).issubset(photos_ids)):
            raise ValueError("unbound_archived_camera_rotation")
        before = dict(model,camera_optical_mirror_x=False)
        mount = visual_mount(before,estimate["R_neutral_from_optical"])
        if not np.allclose(mount,f["head_mount"],rtol=0,atol=1e-5):
            raise ValueError("archived_measured_mount_mismatch")
        estimates[aim] = dict(estimate,rotation_basis="native_jpeg_optical",source_rotation_revision=revision)
    if not estimates or (0,0) not in estimates:
        raise ValueError("archived_neutral_orientations_unavailable")
    return estimates


def reconstruct(world, map_id, session, source_revision, expected_map_revision, manifest, model, state, *, apply=False, depth_only=False, orientation_revision=None):
    robot = "rover"
    if ("rover",map_id) in world.links(world.revision):
        raise ValueError("stationary_map_already_registered")
    source = list(world.frames(source_revision,robot,map_id).values())
    photos,ranges,heads,manifest_hash,digest = read_capture(manifest,source,session,model["gimbal"])
    observations,range_counts = range_observations(world,map_id,session,source_revision,model["gimbal"],ranges,heads)
    exposure_file = manifest.with_name("native-exposure-gimbal.v1.jsonl")
    prior = list(world.frames(expected_map_revision,robot,map_id).values())
    axis = projection(model["gimbal"])
    prior_provisional = None
    if prior and all((f.get("archive_replay") or {}).get("analysis_kind") == "depth_consensus_commanded_angles" and
                     f["archive_replay"].get("capture_sha256")==digest and f.get("projection")==axis for f in prior):
        prior_provisional = expected_map_revision
    archived = None
    if orientation_revision is not None:
        if depth_only or not source_revision <= orientation_revision <= expected_map_revision:
            raise ValueError("incompatible_source_rotation_revision")
        archived = recorded_orientations(world,map_id,session,orientation_revision,source_revision,source,digest,manifest_hash,photos,model["gimbal"])
    if depth_only:
        estimator,summary,settled,transit,origins = None,{"status":"not_used","solved_views":0},0,0,{}
        analysis = "depth_consensus_commanded_angles"
    elif archived is not None:
        estimator,settled,transit = None,0,0
        origins = {fid:kind for pose in archived.values() for fid,kind in pose.get("rgb_evidence",{}).items()}
        summary = dict(status="retained_native_jpeg_rotations",source_rotation_revision=orientation_revision,solved_views=len(archived))
        analysis = "visual_rotation_and_depth_consensus"
    else:
        estimator,summary,settled,transit,origins = fit_camera(photos,heads,model,state,exposure_file,dense=len(source)>25)
        analysis = "visual_rotation_and_depth_consensus"
    frames = {tuple(f["parked_view"][-2:]):{k:v for k,v in f.items() if k not in (
            "zone_evidence","zone_rays","zone_selection","archive_replay")} for f in source}
    for (tick,aim),values in sorted(observations.items()):
        if aim not in frames:
            raise ValueError("range_observation_outside_original_view")
        original = frames[aim]
        mount = capture_mount(model["gimbal"],dict(observed_monotonic_us=tick,gimbal=dict(
            observed_monotonic_us=tick,settled=True,pan_deg=aim[0],tilt_deg=aim[1])))
        estimate = archived.get(aim) if archived is not None else None
        if estimator is not None:
            estimate = estimator.rotation_for(*aim)
        if estimate and archived is None:
            estimate = dict(estimate,rotation_basis="native_jpeg_optical",boot_id=original["parked_view"][2],session_id=session,
                            rgb_evidence={fid:origins[fid] for fid in estimate.get("frame_ids",()) if fid in origins})
        applied = visual_mount(model["gimbal"],estimate["R_neutral_from_optical"]).tolist() if estimate else mount
        proof = dict(head_tick=tick,head_mount=applied,side=8,depths={},rays={},camera_rotation=estimate,
                     angular_status=estimate["source"] if estimate else "commanded_gimbal" if depth_only else "awaiting_visual_orientation")
        for zone,(ray,depth) in values.items():
            proof["depths"][zone] = depth
            proof["rays"][zone] = ray
        if proof["depths"]:
            frames[aim] = range_evidence(dict(original,commanded_mount=mount,projection=axis),proof)
    if any(not f.get("zone_evidence") for f in frames.values()):
        raise ValueError("archive_missing_original_range_view")
    for frame in frames.values():
        frame["archive_replay"] = dict(schema="rover.stationary-rgb-tof-replay/1",manifest_sha256=manifest_hash,capture_sha256=digest,
                source_revision=source_revision,source_rotation_revision=orientation_revision,analysis_kind=analysis,provisional_revision=prior_provisional, rgb_pose_evidence_counts=dict(Counter(origins.values())),
                range_evidence="distinct_native_tof_exposure_ticks",range_counts=range_counts)
    def current_rev(revision):
        return next((r for robot_,mid,_,r in world.submaps(revision) if (robot_,mid)==("rover",map_id)),None)
    def guard(revision):
        if current_rev(revision) != expected_map_revision or ("rover",map_id) in world.links(revision):
            raise ValueError("range_map_changed_before_replay")
    guard(world.revision)
    revised = expected_map_revision
    duplicate = bool(prior) and all(f.get("archive_replay",{}).get("capture_sha256") == digest and
        f.get("archive_replay",{}).get("analysis_kind") == analysis and f.get("projection") == axis
        for f in prior)
    # Recompute visual estimates when a newer independent calibration has been qualified.
    already_applied = duplicate and (depth_only or (orientation_revision is not None and
            all(f["archive_replay"].get("source_rotation_revision")==orientation_revision for f in prior)))
    if apply and not already_applied:
        def write(revision):
            guard(revision-1)
            world.db.executemany("INSERT INTO range_frames VALUES(?,?,?,?,?,?)",[
                (world.world_id,robot,map_id,f["key"],revision,encoded(f)) for f in frames.values()])
        revised = world._write(write)
    return dict(map_id=map_id,session_id=session,manifest_sha256=manifest_hash,capture_sha256=digest,source_revision=source_revision,
                previous_map_revision=expected_map_revision,revision=revised,applied=apply and not already_applied,already_applied=already_applied,analysis_kind=analysis,
                settled_rgb_frames=settled,transit_rgb_frames=transit,tof_ticks=len(ranges),keyframes=len(frames),
                orientations=dict(Counter(f["angular_status"] for f in frames.values())),
                zone_evidence=dict(Counter(z["status"] for f in frames.values() for z in f["zone_selection"].values())),
                range_counts=range_counts,camera=summary,
                views=[dict(pan=aim[0],tilt=aim[1],angular_status=f["angular_status"],
                    depths=dict(Counter(s["status"] for s in f["zone_selection"].values()))) for aim,f in frames.items()])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--manifest",type=Path,required=True)
    parser.add_argument("--map-id",required=True)
    parser.add_argument("--session-id",required=True)
    parser.add_argument("--source-revision",type=int,required=True)
    parser.add_argument("--expected-map-revision",type=int,required=True)
    parser.add_argument("--depth-consensus-only",action="store_true")
    parser.add_argument("--orientation-revision",type=int,help="Reuse validated raw JPEG rotations from this exact v2 archive revision")
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    state=args.state.expanduser()
    config=json.loads((state/"config.json").read_text())
    model=model_definition(state,robot_identity(config),config=config)
    if model.get("model_id") != "rover-c3-gimbal-v1":
        raise ValueError("expected_rover_gimbal_model")
    mapping=config["mapping"]
    world=RangeWorld(Path(mapping["world_db"]).expanduser().resolve(strict=True),mapping["world_id"],
                     mapping.get("resolution_m",.1))
    try:
        print(json.dumps(reconstruct(world,args.map_id,args.session_id,args.source_revision,args.expected_map_revision,
                                     args.manifest,model,state,apply=args.apply,depth_only=args.depth_consensus_only,
                                     orientation_revision=args.orientation_revision)))
    finally:
        world.close()
