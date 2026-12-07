"""Resolve physical range observations that appear in multiple native survey histories."""
from collections import defaultdict

import numpy as np

from range_world import transform_points


def acquisition_key(item):
    owner, _, frame = item
    boot, head, tick = frame.get("boot"), frame.get("sensor"), frame.get("capture_us")
    if (not isinstance(boot,str) or not boot or not isinstance(head,str) or not head or
            type(tick) is not int or tick<0 or frame.get("sonar")):
        return None
    # The same tick is independent on another robot, receiver, physical head or boot.
    return owner["robot_id"],owner["source_world_id"],frame.get("receiver_id"),head,boot,tick


def projected_rays(pose, frame):
    return transform_points(pose,frame["origins"]),transform_points(pose,frame["ends"])


def same_placed_exposure(a,b):
    _,pa,fa = a
    _,pb,fb = b
    if np.allclose(pa,pb,atol=1e-7,rtol=0):
        return True
    # Equal raw exposures carried through a different native basis can still agree in the room.
    aa, ab = projected_rays(pa,fa)
    ba, bb = projected_rays(pb,fb)
    return (aa.shape==ba.shape and ab.shape==bb.shape and np.allclose(aa,ba,atol=1e-5,rtol=0)
            and np.allclose(ab,bb,atol=1e-5,rtol=0))


def one_exposure(items, stats):
    if len(items)==1:
        return items[0]
    stats["repeated_exposures"] += 1
    stats["duplicate_frames"] += len(items)-1
    if not all(same_placed_exposure(items[0],other) for other in items[1:]):
        # In the absence of a witnessed replacement, chronology of a replay is
        # not evidence that one of two competing reconstructions is correct.
        stats["withheld_pose_conflicts"] += 1
        return None
    beams = {}
    conflicts = set()
    for mapping,pose,frame in items:
        owner = (mapping["robot_id"],mapping["map_id"])
        origins,ends = projected_rays(pose,frame)
        zones = frame.get("zones")
        for i,(origin,end) in enumerate(zip(origins,ends)):
            delta = end-origin
            length = np.linalg.norm(delta)
            if length <= 0:
                continue
            key = (("zone",zones[i]) if zones is not None and len(zones)==len(ends) else
                   (*np.round(origin,5),*np.round(delta/length,5)))
            if key not in beams:
                beams[key] = (origin,end,set())
            base,tip,owners = beams[key]
            if not np.allclose(base,origin,rtol=0,atol=1e-5) or not np.allclose(tip,end,rtol=0,atol=1e-5):
                conflicts.add(key)
            owners.add(owner)
    stats["withheld_conflicting_beams"] += len(conflicts)
    accepted = [beam for k,beam in beams.items() if k not in conflicts]
    if not accepted:
        return None
    return items[0][0],np.eye(4),dict(origins=[b[0] for b in accepted],ends=[b[1] for b in accepted],
                                      room_owners=[b[2] for b in accepted])


def distinct_observations(items, stats):
    """Leave legacy unidentified shots independent. Never grant extra occupancy votes to a replay."""
    groups = defaultdict(list)
    for item in items:
        stats["placed_frames"] += 1
        key = acquisition_key(item)
        if key is None:
            stats["frames_without_exposure_identity"] += 1
            yield item
        else:
            groups[key].append(item)
    stats["identified_exposures"] = len(groups)
    for items in groups.values():
        resolved = one_exposure(items,stats)
        if resolved is not None:
            yield resolved
