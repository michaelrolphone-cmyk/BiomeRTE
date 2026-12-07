"""One physically registered room, with immutable revision pointers to its sensor archives."""
from collections import Counter
import hashlib
import json
import sqlite3
import threading
import zlib
from pathlib import Path
from contextlib import closing
import fcntl

import numpy as np

from navigation_frames import rigid_transform
from range_world import RangeWorld, SURFACE_VOXEL_M, occupancy_from_frames, transform_points
from room_observations import distinct_observations
from shared_room import SharedRoom, range_metadata_for_room

# Separate the public room revision namespace from historical source revisions.
FIRST_REVISION = 1 << 40
GEOMETRY_VERSION = 2
WORLD_PREVIEW = 32000
LOCAL_PREVIEW = 25000


def packed(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class RoomAtlas:
    def __init__(self, manifest, robot, native_path, native_world, *, survey_reader=None):
        path = Path(manifest).expanduser().resolve(strict=True)
        config = json.loads(path.read_bytes())
        self.world_id = config["world_id"]
        self.resolution = config.get("resolution_m", .1)
        if not isinstance(self.world_id,str) or not self.world_id or not .03 <= self.resolution <= .3:
            raise ValueError("invalid_shared_space")
        self.index_path = path.parent / "shared-room-index.sqlite3"
        self.cache_lock_path = path.parent / "shared-room-build.lock"
        self.local_frame = None
        self.shared = None
        if ("survey" in config) == ("local_reference" in config):
            raise ValueError("select_one_room_reference")
        if "survey" in config:
            survey_path = Path(config["survey"]).expanduser().resolve(strict=True)
            if survey_reader is not None and survey_reader.path.resolve() != survey_path:
                raise ValueError("configured_room_survey_does_not_match_shared_atlas")
            self.shared = survey_reader or SharedRoom(survey_path, path.parent, robot)
        self.robot = robot
        self.sources = {}
        self.settings = {}
        self.lock = threading.RLock()
        self.cache = None
        self.version_cache = self.survey_cache = None
        for item in config["sources"]:
            rid, wid = item["robot_id"], item["world_id"]
            db = Path(item["world_db"]).expanduser().resolve(strict=True)
            modes = ("local_reference",) if "local_reference" in config else ("surveyed_start","gimbal_surveyed_start_enu")
            if rid in self.sources or item["registration"] not in modes:
                raise ValueError("invalid_shared_space_source")
            if rid == robot and (wid != native_world or db != Path(native_path).expanduser().resolve()):
                raise ValueError("shared_space_does_not_include_local_writer")
            self.sources[rid] = RangeWorld(db, wid, read_only=True)
            self.settings[rid] = dict(archive=str(db), **{k:item[k] for k in
                ("registration","surveyed_start","source_survey_revision") if k in item})
        if robot not in self.sources:
            raise ValueError("shared_space_missing_local_writer")
        with self.connect() as cx:
            cx.execute("PRAGMA journal_mode=WAL")
            cx.executescript("""
                CREATE TABLE IF NOT EXISTS room_surveys(digest TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS room_revisions(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room TEXT NOT NULL, version TEXT NOT NULL, UNIQUE(room, version));
                CREATE TABLE IF NOT EXISTS room_cache(room TEXT PRIMARY KEY, revision INTEGER NOT NULL, data BLOB NOT NULL);
            """)
        if "local_reference" in config:
            from local_room_reference import LocalRoomReference
            ref = config["local_reference"]
            root = next((item for item in config["sources"] if isinstance(ref,dict)
                         and item["robot_id"]==ref.get("robot_id")),None)
            if root is None:
                raise ValueError("local_reference_source_not_enrolled")
            self.local_frame = LocalRoomReference(self,ref,root)
        self._survey()

    def connect(self):
        return closing(sqlite3.connect(self.index_path, isolation_level=None, timeout=10))

    def close(self):
        for source in self.sources.values():
            source.close()

    def _survey(self):
        if self.local_frame:
            return self.local_frame.room, self.local_frame.digest
        with self.lock:
            stat = self.shared.path.stat()
            stamp = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if self.survey_cache is None or self.survey_cache[0] != stamp:
                room = self.shared.geometry(self.world_id)
                if room["world_id"] != self.world_id or room["units"] != "m" or room["axes"] != ["east","north","up"]:
                    raise ValueError("shared_space_survey_mismatch")
                data = packed(room)
                self.survey_cache = stamp, room, hashlib.sha256(data.encode()).hexdigest()
            return self.survey_cache[1:]

    @property
    def survey_revision(self):
        return self.local_frame.digest if self.local_frame else self._survey()[0]["survey_revision"]

    def _version(self):
        room, digest = self._survey()
        sources = {r:dict(self.settings[r], world_id=s.world_id, revision=s.revision) for r,s in self.sources.items()}
        version = dict(survey=digest, sources=sources, resolution_m=self.resolution, geometry_version=GEOMETRY_VERSION)
        if self.local_frame:
            version["local_matches_revision"] = self.local_frame.revision()
        return room, packed(version), digest

    @property
    def revision(self):
        with self.lock:
            _, version, _ = self._version()
            if self.version_cache and self.version_cache[0] == version:
                return self.version_cache[1]
            with self.connect() as cx:
                # Serialize assignment of revision numbers in both provider processes.
                cx.execute("BEGIN IMMEDIATE")
                room, version, digest = self._version()
                cx.execute("INSERT OR IGNORE INTO room_surveys VALUES(?,?)",(digest,packed(room)))
                row = cx.execute("SELECT id FROM room_revisions WHERE room=? AND version=?",(self.world_id,version)).fetchone()
                if row:
                    revision = row[0]
                else:
                    revision = cx.execute("INSERT INTO room_revisions(room,version) VALUES(?,?)",(self.world_id,version)).lastrowid
                cx.commit()
            self.version_cache = version, FIRST_REVISION + revision
            return self.version_cache[1]

    def _snapshot(self, revision):
        if revision is None:
            revision = self.revision
        if type(revision) is not int or revision <= FIRST_REVISION or revision >= (1 << 53):
            raise ValueError("invalid_shared_room_revision")
        with self.connect() as cx:
            row = cx.execute("SELECT version FROM room_revisions WHERE room=? AND id=?",
                             (self.world_id,revision-FIRST_REVISION)).fetchone()
            if row is None:
                raise ValueError("unknown_shared_room_revision")
            version = json.loads(row[0])
            if version.get("geometry_version",1) not in (1,GEOMETRY_VERSION):
                raise ValueError("unsupported_historical_room_geometry_revision")
            room = json.loads(cx.execute("SELECT data FROM room_surveys WHERE digest=?",(version["survey"],)).fetchone()[0])
        return revision, room, version

    def reference_version(self, exclude):
        _, room, version = self._snapshot(None)
        anchors = self._reference_maps(room, version, exclude)
        # A later pass of the same robot may add data without changing its reference.
        return (self.survey_revision, tuple(sorted(
            (m["robot_id"], m["map_id"], m["updated_revision"], packed(m["T_world_submap"]),
             version["sources"][m["robot_id"]]["archive"]) for m in anchors)))

    def _source(self, robot, settings):
        source = self.sources.get(robot)
        if (source is None or source.world_id != settings["world_id"] or
                self.settings[robot]["archive"] != settings.get("archive")):
            raise ValueError("historical_shared_room_source_unavailable")
        return source

    def _source_transform(self, settings, room, links):
        if "local_reference" in room:
            return None
        if settings["registration"] == "surveyed_start":
            reg = range_metadata_for_room(room, settings["world_id"], settings.get("surveyed_start")).get("range_registration")
            return reg["T_enu_range"] if reg else None
        # Older unqualified origins or a previous survey revision cannot prove
        # that this source world's frame is ENU everywhere.
        if links and all(self._direct_enu(link,room) for link in links.values()):
            return np.eye(4).tolist()
        return None

    def source_transform(self, robot, native_world_id, revision=None):
        _, room, version = self._snapshot(revision)
        settings = version["sources"].get(robot)
        if not settings or settings["world_id"] != native_world_id:
            return None
        links = self._source(robot,settings).links(settings["revision"])
        own = {k:v for k,v in links.items() if k[0] == robot}
        if any(link.get("method")=="shared_room_lidar_match" and
               self._qualified_pose(self._source(robot,settings),settings,room,key,link,{},version) is None
               for key,link in own.items()):
            return None
        return self._source_transform(settings,room,own)

    @staticmethod
    def _direct_enu(link,room):
        if link.get("survey_revision") != room["survey_revision"]:
            return False
        if link.get("method") == "gimbal_surveyed_start_enu":
            return bool(link.get("zero_id"))
        if link.get("method") == "shared_room_lidar_match" and link.get("room_world_id") == room["world_id"]:
            return (link.get("T_enu_submap") is not None and
                    np.allclose(rigid_transform(link["T_world_submap"]),rigid_transform(link["T_enu_submap"])))
        return False

    def _qualified_pose(self,source,settings,room,key,link,ancestry,version=None):
        """A native fit used every linked target at its reference revision; each must share the basis."""
        method = link.get("method")
        tilt = link.get("survey_revision")
        if method == "shared_room_lidar_match":
            if link.get("room_world_id")==room["world_id"] and tilt==room["survey_revision"] and version:
                from local_room_reference import same_observation_basis
                if (self.reference_still_valid(link,room,version) and
                        same_observation_basis(source,key[0],key[1],link["source_revision"],
                                               version["sources"][key[0]]["revision"])):
                    return rigid_transform(link["T_enu_submap"])
            return None
        if method == "gimbal_surveyed_start_enu" and settings["registration"]=="gimbal_surveyed_start_enu":
            return rigid_transform(link["T_world_submap"]) if self._direct_enu(link,room) else None
        if method == "survey_pose_zero" and settings["registration"]=="surveyed_start":
            if not link.get("zero_id") or tilt!=settings.get("source_survey_revision",room["survey_revision"]):
                return None
            registration = self._source_transform(settings,room,{})
            if registration is not None:
                return (np.asarray(registration) @ rigid_transform(link["T_world_submap"])).tolist()
        if method != "lidar_neighbourhood_rigid_fit":
            return None
        pinned = link.get("reference_revision")
        if type(pinned) is not int or pinned<0 or pinned>=settings["revision"]:
            return None
        if pinned not in ancestry:
            ancestry[pinned] = None
            prior = source.links(pinned)
            if not prior:
                return None
            transforms = []
            for other, target in prior.items():
                if other[0] != key[0]:
                    return None
                physical = self._qualified_pose(source,dict(settings,revision=pinned),room,other,target,ancestry,version)
                if physical is None:
                    return None
                transforms.append(np.asarray(physical) @ np.linalg.inv(rigid_transform(target["T_world_submap"])))
            if all(np.allclose(t,transforms[0],atol=1e-5) for t in transforms[1:]):
                ancestry[pinned] = transforms[0]
        if ancestry[pinned] is not None:
            return (ancestry[pinned] @ rigid_transform(link["T_world_submap"])).tolist()
        return None

    def _reference_maps(self, room, version, exclude):
        return [m for m in self._submaps(room, version)
                if (m["robot_id"], m["map_id"]) != exclude and m["T_world_submap"] is not None
                and m["method"] in ("gimbal_surveyed_start_enu", "survey_pose_zero", "local_reference")]

    def reference_witnesses(self, revision, exclude):
        _, room, version = self._snapshot(revision)
        maps = self._reference_maps(room, version, exclude)
        return [dict(robot_id=m["robot_id"],world_id=m["source_world_id"],map_id=m["map_id"],
                     source_revision=m["source_revision"],T_room_submap=m["T_world_submap"],
                     archive_sha256=hashlib.sha256(version["sources"][m["robot_id"]]["archive"].encode()).hexdigest())
                for m in maps]

    def reference_still_valid(self, proof, room, version):
        from local_room_reference import same_observation_basis
        anchors = proof.get("reference_sources",[])
        if not anchors:
            return False
        for anchor in anchors:
            robot, mid = anchor["robot_id"], anchor["map_id"]
            settings = version["sources"].get(robot,{})
            if (settings.get("world_id") != anchor["world_id"] or
                    hashlib.sha256(settings["archive"].encode()).hexdigest()!=anchor["archive_sha256"]):
                return False
            source = self._source(robot,settings)
            if "local_reference" in room:
                root = room["local_reference"]
                if ((root["robot_id"],root["world_id"],root["map_id"]) != (robot,source.world_id,mid)
                        or not same_observation_basis(source,robot,mid,root["revision"],settings["revision"])):
                    return False
                transform = np.eye(4)
            else:
                link = source.links(settings["revision"]).get((robot,mid),{})
                if link.get("method") not in ("gimbal_surveyed_start_enu","survey_pose_zero"):
                    return False
                transform = self._qualified_pose(source,settings,room,(robot,mid),link,{})
            if (transform is None or not np.allclose(transform,anchor["T_room_submap"],atol=1e-8,rtol=0)
                    or not same_observation_basis(source,robot,mid,anchor["source_revision"],settings["revision"])):
                return False
        return True

    def native_fit_valid(self, robot, mid, link, revision=None):
        from local_room_reference import same_observation_basis
        _, room, version = self._snapshot(revision)
        settings = version["sources"].get(robot)
        return bool(settings and self.reference_still_valid(link,room,version) and
                    same_observation_basis(self._source(robot,settings),robot,mid,
                                           link["source_revision"],settings["revision"]))

    def _submaps(self, room, version):
        if "local_reference" in room:
            if self.local_frame is None:
                raise ValueError("local_reference_archive_unavailable")
            return self.local_frame.maps(room,version)
        maps = []
        for robot, settings in sorted(version["sources"].items()):
            source = self._source(robot,settings)
            rev = settings["revision"]
            links = {k:v for k,v in source.links(rev).items() if k[0] == robot}
            ancestry = {}
            for rid,mid,count,updated in source.submaps(rev):
                if rid != robot:
                    continue
                link = links.get((rid,mid),{})
                method = link.get("method","awaiting_geometric_link")
                transform = self._qualified_pose(source,settings,room,(rid,mid),link,ancestry,version)
                if method=="shared_room_lidar_match" and transform is None:
                    method = "awaiting_geometric_requalification"
                maps.append(dict(robot_id=rid,map_id=mid,keyframe_count=count,updated_revision=updated,
                                 source_world_id=source.world_id,source_revision=rev,
                                 method=method,T_world_submap=transform))
        return maps

    def submap_transform(self, robot, map_id, revision=None):
        _, room, version = self._snapshot(revision)
        return next((m["T_world_submap"] for m in self._submaps(room,version)
                     if m["robot_id"]==robot and m["map_id"]==map_id),None)

    def source_places(self, revision=None):
        revision, room, version = self._snapshot(revision)
        result = []
        for robot, settings in version["sources"].items():
            source = self._source(robot,settings)
            align = self.source_transform(robot,source.world_id,revision)
            if align is None:
                continue
            with source.lock:
                rows = list(source.db.execute("SELECT data FROM places WHERE world=? AND rev<=? ORDER BY id",
                                              (source.world_id,settings["revision"])))
            for (raw,) in rows:
                place = json.loads(raw)
                pose = (np.asarray(align) @ rigid_transform(place["T_world_pose"])).tolist()
                result.append(dict(place,world_id=self.world_id,T_world_pose=pose,source_world_id=source.world_id,
                                   source_robot_id=robot))
        return result

    def _observations(self, maps):
        for m in maps:
            transform = m["T_world_submap"]
            if transform is None:
                continue
            source = self.sources[m["robot_id"]]
            frames = source._geometry_frames(m["robot_id"],m["map_id"],m["source_revision"])
            for frame in frames:
                if frame.get("angular_status") != "awaiting_visual_orientation":
                    yield m,np.asarray(transform) @ frame["pose"],frame

    def reference_surface(self, exclude):
        rev, room, version = self._snapshot(None)
        maps = self._reference_maps(room, version, exclude)
        cells = {}
        for _,pose,frame in distinct_observations(self._observations(maps),Counter()):
            points = transform_points(pose,frame["ends"])
            for key,p in zip(np.floor(points/SURFACE_VOXEL_M).astype(int),points):
                cells[tuple(key)] = p.tolist()
        return rev, list(cells.values())

    def _geometry(self, maps, resolution, geometry_version=GEOMETRY_VERSION):
        cells, owners, evidence = {}, {}, Counter()
        def observations():
            frames = self._observations(maps)
            if geometry_version >= 2:
                frames = distinct_observations(frames,evidence)
            for m,pose,frame in frames:
                owner = (m["robot_id"],m["map_id"])
                points = transform_points(pose,frame["ends"])
                provenance = frame.get("room_owners")
                for i,(voxel,point) in enumerate(zip(np.floor(points/SURFACE_VOXEL_M).astype(int),points)):
                    key = tuple(voxel)
                    cells[key] = point
                    for origin in (provenance[i] if provenance is not None else [owner]):
                        owners.setdefault(origin,set()).add(key)
                yield pose,frame
        occupancy = occupancy_from_frames(observations(),resolution)
        keys = sorted(cells)
        count = min(len(keys), WORLD_PREVIEW)
        sample = [keys[i*len(keys)//count] for i in range(count)]
        by_key = {key:i for i,key in enumerate(sample)}
        points = [cells[key].round(4).tolist() for key in sample]
        contributions = [dict(robot_id=owner[0],map_id=owner[1],voxel_count=len(occupied),
                              point_indices=sorted(by_key[k] for k in occupied if k in by_key))
                         for owner,occupied in sorted(owners.items())]
        surface = dict(points=points,voxel_count=len(cells),voxel_m=SURFACE_VOXEL_M,coordinate_frame="world",
                       preview_complete=count==len(keys),observation_evidence=dict(evidence))
        return dict(occupancy=occupancy,room_surface=surface,submaps=contributions)

    def _product(self, revision, room, version):
        # Only the current derived room grid/preview is materialized. Original
        # observations stay in their source DB. Older revisions rebuild from their pointers.
        with self.lock:
            if self.cache and self.cache[0] == revision:
                return self.cache[1]
            with self.cache_lock_path.open("a") as guard, self.connect() as cx:
                fcntl.flock(guard,fcntl.LOCK_EX)
                row = cx.execute("SELECT data FROM room_cache WHERE room=? AND revision=?",(self.world_id,revision)).fetchone()
                if row:
                    data = json.loads(zlib.decompress(row[0]))
                else:
                    maps = self._submaps(room,version)
                    data = self._geometry(maps,version["resolution_m"],version.get("geometry_version",1))
                    data["sources"] = maps
                    data["local"],data["preferred"] = self._local_previews(maps)
                    cx.execute("INSERT INTO room_cache VALUES(?,?,?) ON CONFLICT(room) DO UPDATE SET "
                               "revision=excluded.revision,data=excluded.data WHERE excluded.revision>room_cache.revision",
                               (self.world_id,revision,zlib.compress(packed(data).encode(),1)))
            self.cache = revision,data
            return data

    def _local_previews(self, maps):
        # Take recent maps from each contributor so a busy robot cannot evict its peer.
        by_robot = {}
        for m in maps:
            by_robot.setdefault(m["robot_id"],[]).append(m)
        groups = [sorted(group,key=lambda m:-m["updated_revision"])[:8] for _,group in sorted(by_robot.items())]
        recent = [g[i] for i in range(8) for g in groups if i<len(g)]
        remaining, local, preferred = LOCAL_PREVIEW, [], {}
        for i,m in enumerate(recent):
            source = self.sources[m["robot_id"]]
            cloud = source.local_surface(m["robot_id"],m["map_id"],m["updated_revision"])
            points = cloud["points"]
            reserve = min(500,LOCAL_PREVIEW//max(len(recent),1))
            count = min(len(points),max(0,remaining-reserve*(len(recent)-i-1)))
            remaining -= count
            sample = [points[j*len(points)//count] for j in range(count)]
            local.append(dict(cloud,robot_id=m["robot_id"],map_id=m["map_id"],source_world_id=source.world_id,
                              updated_revision=m["updated_revision"],points=sample,point_count=len(points),
                              voxel_count=len(points),preview_point_count=count,preview_complete=count==len(points),
                              coordinate_frame="submap",coordinate_convention="x_forward_y_left_z_up",
                              units="m",resolution_m=SURFACE_VOXEL_M))
        for m in sorted(local,key=lambda m:(m["supported_keyframe_count"]>=2,m["keyframe_count"]>=2,
                                            m["captured_at"],m["updated_revision"])):
            if m["point_count"]:
                preferred[m["robot_id"]] = m["map_id"]
        return local,preferred

    def occupancy_rows(self, revision=None):
        rev,room,version = self._snapshot(revision)
        return self._product(rev,room,version)["occupancy"]

    @staticmethod
    def _page(inputs):
        rev, offset, limit = inputs.get("revision"),0,inputs.get("limit",500)
        if "cursor" in inputs:
            try:
                pinned,offset = map(int, inputs["cursor"].split("/"))
            except (ValueError,AttributeError) as e:
                raise ValueError("invalid_range_cursor") from e
            if rev is not None and pinned != rev:
                raise ValueError("range_cursor_revision_mismatch")
            rev = pinned
        if offset<0 or type(limit) is not int or not 1<=limit<=1000:
            raise ValueError("invalid_range_page_limit")
        return rev,offset,limit

    def local_archive(self, inputs, current_map):
        rev,offset,limit = self._page(inputs)
        mid = inputs.get("map_id",current_map)
        wid = inputs.get("world_id")
        candidates = [(r,s) for r,s in self.sources.items() if wid in (None,s.world_id) and
                      inputs.get("robot_id",r) == r and any(r==robot and mid==m for robot,m,*_ in s.submaps(s.revision))]
        if not candidates and mid==current_map and wid in (None,self.sources[self.robot].world_id):
            candidates = [(self.robot,self.sources[self.robot])]
        if len(candidates)!=1:
            raise ValueError("unknown_or_ambiguous_source_submap")
        robot,source = candidates[0]
        page = source.occupancy(rev,robot,mid,offset,limit)
        cloud = source.local_surface(robot,mid,page["revision"])
        points = cloud["points"]
        if offset+limit < len(points):
            page["next_cursor"] = f"{page['revision']}/{offset+limit}"
        return dict(page,map_id=mid,availability="available",lidar_surface=dict(cloud,points=points[offset:offset+limit],
                    coordinate_frame="submap",units="m",resolution_m=SURFACE_VOXEL_M,point_count=len(points)),
                    obstacles=[c for c in page["cells"] if c["state"]=="occupied"],free_space_certified=False)

    def read(self, operation, inputs, graph):
        rev,offset,limit = self._page(inputs)
        rev,room,version = self._snapshot(rev)
        data = self._product(rev,room,version)
        maps = data["sources"]
        metadata = dict(kind="metric_range_world",shared_room=True,units="m",resolution_m=version["resolution_m"],
                        source_revisions={r:s["revision"] for r,s in version["sources"].items()})
        if "local_reference" in room:
            metadata.update(coordinate_convention="x_forward_y_left_z_up",local_reference=room["local_reference"])
        else:
            metadata.update(coordinate_convention="east_north_up",room_survey=room,range_registration=dict(
                method="surveyed_start",range_world_id=self.world_id,room_world_id=self.world_id,
                survey_revision=room["survey_revision"],T_enu_range=np.eye(4).tolist(),scope="canonical_room_frame"))
        location = dict(graph.location())
        T = next((m["T_world_submap"] for m in maps if m["robot_id"]==self.robot and
                  m["map_id"]==location.get("map_id")),None)
        location.pop("T_world_body",None)
        location.pop("world_id",None)
        if T is not None and location.get("valid") and "T_submap_body" in location:
            location.update(world_id=self.world_id,T_world_body=(np.asarray(T) @ location["T_submap_body"]).tolist())
        result = dict(map=dict(map_id=self.world_id,revision=rev,metadata=metadata),submaps=maps,
                      unlocalized_submaps=[m for m in maps if m["T_world_submap"] is None],localization=location)
        if operation=="robot.world.read":
            grid = data["occupancy"]
            result.update(entities=[dict(kind="occupancy_cell",entity_id=",".join(map(str,c["index"])),data=c)
                                    for c in grid[offset:offset+limit]],cell_count=len(grid),
                          next_cursor=f"{rev}/{offset+limit}" if offset+limit<len(grid) else None)
            if not offset:
                result["lidar_surfaces"] = dict(coordinate_frame="world",voxel_m=SURFACE_VOXEL_M,
                    room_surface=data["room_surface"],submaps=data["submaps"],local_submaps=data["local"],
                    preferred_local_map_ids=data["preferred"],preferred_local_map_id=data["preferred"].get(self.robot))
        return result
