"""An explicitly selected, immutable range submap defines a metric room without a survey."""
import hashlib
import json
from pathlib import Path

import numpy as np

from navigation_frames import rigid_transform
from range_world import RangeWorld


def pinned_source(archive, reference):
    rev = reference["revision"]
    if type(rev) is not int or not 1 <= rev <= archive.revision:
        raise ValueError("unknown_local_reference_revision")
    row = next((m for m in archive.submaps(rev) if m[:2] == (reference["robot_id"],reference["map_id"])),None)
    if not row or not archive.local_surface(row[0],row[1],row[3])["points"]:
        raise ValueError("local_reference_has_no_range_observations")
    return row


def validate_reference(root, reference):
    if (not isinstance(reference,dict) or set(reference) != {"robot_id","world_id","map_id","revision"} or
            (root["robot_id"],root["world_id"]) != (reference["robot_id"],reference["world_id"]) or
            not isinstance(reference["map_id"],str) or not reference["map_id"]):
        raise ValueError("invalid_local_reference")
    world = RangeWorld(Path(root["world_db"]).expanduser().resolve(strict=True),root["world_id"],read_only=True)
    try:
        pinned_source(world,reference)
    finally:
        world.close()


def same_observation_basis(archive, robot, mid, pinned, current):
    """Adding observations preserves the gauge. Check any rewritten pre-existing frame separately."""
    if current < pinned:
        return False
    if current == pinned:
        return True
    base = (archive.world_id,robot,mid)
    with archive.lock:
        changed = list(archive.db.execute(
            "SELECT DISTINCT n.key FROM range_frames n WHERE n.world=? AND n.robot=? AND n.map=? "
            "AND n.rev>? AND n.rev<=? AND EXISTS (SELECT 1 FROM range_frames o WHERE o.world=n.world "
            "AND o.robot=n.robot AND o.map=n.map AND o.key=n.key AND o.rev<=?)", (*base,pinned,current,pinned)))
        for key, in changed:
            sql = ("SELECT data FROM range_frames WHERE world=? AND robot=? AND map=? AND key=? AND rev<=? "
                   "ORDER BY rev DESC LIMIT 1")
            a,b = (json.loads(archive.db.execute(sql,(*base,key,rev)).fetchone()[0]) for rev in (pinned,current))
            for field in ("pose", "projection", "head_mount", "commanded_mount", "angular_status",
                          "parked_view", "boot_id", "rig_revision", "acquisition_id"):
                if a.get(field) != b.get(field):
                    return False
            old, new = a.get("zone_rays",{}), b.get("zone_rays",{})
            if any(new.get(k)!=ray for k,ray in old.items()):
                return False
            # Stationary range consensus may refine an existing zone and add others.
            # A replaced body-frame scan outside that schema has no proof of continuity.
            if not old and (a.get("ends")!=b.get("ends") or a.get("origins")!=b.get("origins")):
                return False
    return True


class LocalRoomReference:
    def __init__(self, atlas, reference, root):
        validate_reference(root,reference)
        self.ref = dict(reference)
        self.room = dict(schema="rover.room.local-reference/1",world_id=atlas.world_id,units="m",
                         axes=["forward","left","up"],local_reference=self.ref)
        frame = [self.room,str(atlas.settings[root["robot_id"]]["archive"])]
        self.digest = hashlib.sha256(json.dumps(frame,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        self.atlas = atlas
        with atlas.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS room_local_matches(
                id INTEGER PRIMARY KEY, frame TEXT NOT NULL, robot TEXT NOT NULL, archive TEXT NOT NULL,
                map TEXT NOT NULL, source_revision INTEGER NOT NULL, reference_revision INTEGER NOT NULL,
                evidence TEXT NOT NULL, UNIQUE(frame,robot,archive,map,source_revision,reference_revision))""")

    def revision(self):
        with self.atlas.connect() as db:
            return db.execute("SELECT COALESCE(MAX(id),0) FROM room_local_matches WHERE frame=?",
                              (self.digest,)).fetchone()[0]

    def save(self, robot, map_id, source_revision, reference_revision, evidence):
        # The transform is exclusively a local room registration; it never changes the source world's gauge.
        atlas = self.atlas
        _, _, v = atlas._snapshot(reference_revision)
        if v["survey"] != self.digest or robot not in v["sources"] or (
                robot,map_id) == (self.ref["robot_id"],self.ref["map_id"]):
            raise ValueError("local_reference_changed")
        src = v["sources"][robot]
        if source_revision > src["revision"]:
            return
        archive = atlas._source(robot,src)
        if not any((r,m,updated)==(robot,map_id,source_revision)
                   for r,m,_,updated in archive.submaps(archive.revision)):
            return
        transform = rigid_transform(evidence["T_world_submap"])
        data = {k:v for k,v in evidence.items() if k!="T_world_submap"}
        data.update(method="room_lidar_match",T_room_submap=transform)
        with atlas.connect() as db:
            db.execute("INSERT OR IGNORE INTO room_local_matches(frame,robot,archive,map,source_revision,"
                       "reference_revision,evidence) VALUES(?,?,?,?,?,?,?)",
                       (self.digest,robot,src["archive"],map_id,source_revision,reference_revision,json.dumps(data)))

    def matches(self, frame, revision):
        with self.atlas.connect() as db:
            rows = db.execute("SELECT robot,archive,map,source_revision,reference_revision,evidence "
                              "FROM room_local_matches WHERE frame=? AND id<=? ORDER BY id",(frame,revision))
            return {(robot,archive,mid):(srev,rrev,json.loads(proof))
                    for robot,archive,mid,srev,rrev,proof in rows}

    def maps(self, room, version):
        ref = room["local_reference"]
        matches = self.matches(version["survey"],version.get("local_matches_revision",0))
        maps = []
        for robot, settings in sorted(version["sources"].items()):
            source = self.atlas._source(robot,settings)
            for rid,mid,count,updated in source.submaps(settings["revision"]):
                if rid != robot:
                    continue
                native_rev = settings["revision"]
                row = dict(robot_id=robot,map_id=mid,source_world_id=source.world_id,
                           method="awaiting_geometric_link",T_world_submap=None)
                if (robot,source.world_id,mid)==(ref["robot_id"],ref["world_id"],ref["map_id"]):
                    if same_observation_basis(source,robot,mid,ref["revision"],native_rev):
                        row.update(method="local_reference",T_world_submap=np.eye(4).tolist())
                    else:
                        row.update(method="reference_basis_changed")
                elif (robot,settings["archive"],mid) in matches:
                    accepted,rrev,proof = matches[(robot,settings["archive"],mid)]
                    if (same_observation_basis(source,robot,mid,accepted,native_rev) and
                            self.atlas.reference_still_valid(proof,room,version)):
                        row.update(method="room_lidar_match",T_world_submap=proof["T_room_submap"],
                                   registration_evidence={k:v for k,v in proof.items() if k!="T_room_submap"},
                                   reference_revision=rrev)
                    else:
                        row.update(method="awaiting_geometric_requalification")
                row.update(source_revision=native_rev, keyframe_count=count, updated_revision=updated)
                maps.append(row)
        return maps
