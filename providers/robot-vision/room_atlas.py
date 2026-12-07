"""One physically registered room, with immutable revision pointers to its sensor archives."""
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
from shared_room import SharedRoom, range_metadata_for_room

# Separate the public room revision namespace from historical source revisions.
FIRST_REVISION = 1 << 40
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
            if rid in self.sources or item["registration"] not in ("surveyed_start","gimbal_surveyed_start_enu"):
                raise ValueError("invalid_shared_space_source")
            if rid == robot and (wid != native_world or db != Path(native_path).expanduser().resolve()):
                raise ValueError("shared_space_does_not_include_local_writer")
            self.sources[rid] = RangeWorld(db, wid, read_only=True)
            self.settings[rid] = {k:item[k] for k in ("registration","surveyed_start") if k in item}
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
        self._survey()

    def connect(self):
        return closing(sqlite3.connect(self.index_path, isolation_level=None, timeout=10))

    def close(self):
        for source in self.sources.values():
            source.close()

    def _survey(self):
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
        return self._survey()[0]["survey_revision"]

    def _version(self):
        room, digest = self._survey()
        sources = {r:dict(self.settings[r], world_id=s.world_id, revision=s.revision) for r,s in self.sources.items()}
        return room, packed(dict(survey=digest, sources=sources, resolution_m=self.resolution)), digest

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
            room = json.loads(cx.execute("SELECT data FROM room_surveys WHERE digest=?",(version["survey"],)).fetchone()[0])
        return revision, room, version

    def reference_version(self, exclude):
        return (self.survey_revision, tuple(sorted((robot, source.world_id,source.revision)
                for robot, source in self.sources.items() if robot != exclude[0])))

    def _source(self, robot, settings):
        source = self.sources.get(robot)
        if source is None or source.world_id != settings["world_id"]:
            raise ValueError("historical_shared_room_source_unavailable")
        return source

    def _source_transform(self, settings, room, links):
        if settings["registration"] == "surveyed_start":
            reg = range_metadata_for_room(room, settings["world_id"], settings.get("surveyed_start")).get("range_registration")
            return reg["T_enu_range"] if reg else None
        if any(link.get("method") == "gimbal_surveyed_start_enu" and link.get("survey_revision")==room["survey_revision"]
               for link in links.values()):
            return np.eye(4).tolist()
        return None

    def source_transform(self, robot, native_world_id, revision=None):
        _, room, version = self._snapshot(revision)
        settings = version["sources"].get(robot)
        if not settings or settings["world_id"] != native_world_id:
            return None
        links = self._source(robot,settings).links(settings["revision"])
        own = {k:v for k,v in links.items() if k[0] == robot}
        return self._source_transform(settings,room,own)

    def _submaps(self, room, version):
        maps = []
        for robot, settings in sorted(version["sources"].items()):
            source = self._source(robot,settings)
            rev = settings["revision"]
            links = {k:v for k,v in source.links(rev).items() if k[0] == robot}
            align = self._source_transform(settings,room,links)
            for rid,mid,count,updated in source.submaps(rev):
                if rid != robot:
                    continue
                link = links.get((rid,mid),{})
                method = link.get("method","awaiting_geometric_link")
                transform = None
                if method == "shared_room_lidar_match":
                    if link.get("room_world_id")==self.world_id and link.get("survey_revision")==room["survey_revision"]:
                        transform = rigid_transform(link["T_enu_submap"])
                elif method in ("survey_pose_zero","gimbal_surveyed_start_enu","lidar_neighbourhood_rigid_fit") and align is not None and not (method=="gimbal_surveyed_start_enu" and
                        link.get("survey_revision")!=room["survey_revision"]):
                    transform = (np.asarray(align) @ rigid_transform(link["T_world_submap"])).tolist()
                maps.append(dict(robot_id=rid,map_id=mid,keyframe_count=count,updated_revision=updated,
                                 source_world_id=source.world_id,source_revision=rev,
                                 method=method,T_world_submap=transform))
        return maps

    def submap_transform(self, robot, map_id, revision=None):
        _, room, version = self._snapshot(revision)
        return next((m["T_world_submap"] for m in self._submaps(room,version)
                     if m["robot_id"]==robot and m["map_id"]==map_id),None)

    def source_places(self, revision=None):
        _, room, version = self._snapshot(revision)
        result = []
        for robot, settings in version["sources"].items():
            source = self._source(robot,settings)
            align = self._source_transform(settings,room,{k:v for k,v in source.links(settings["revision"]).items()
                                                          if k[0] == robot})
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
        maps = [m for m in self._submaps(room,version) if m["robot_id"]!=exclude[0] and
                m["method"] in ("gimbal_surveyed_start_enu","survey_pose_zero")]
        cells = {}
        for _,pose,frame in self._observations(maps):
            points = transform_points(pose,frame["ends"])
            for key,p in zip(np.floor(points/SURFACE_VOXEL_M).astype(int),points):
                cells[tuple(key)] = p.tolist()
        return rev, list(cells.values())

    def _geometry(self, maps, resolution):
        cells, owners = {}, {}
        def observations():
            for m,pose,frame in self._observations(maps):
                owner = (m["robot_id"],m["map_id"])
                own = owners.setdefault(owner,set())
                points = transform_points(pose,frame["ends"])
                for key, point in zip(np.floor(points/SURFACE_VOXEL_M).astype(int),points):
                    key = tuple(key)
                    cells[key] = point
                    own.add(key)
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
                       preview_complete=count==len(keys))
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
                    data = self._geometry(maps,version["resolution_m"])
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
        metadata = dict(kind="metric_range_world",units="m",resolution_m=version["resolution_m"],
                        coordinate_convention="east_north_up",room_survey=room,range_registration=dict(
                            method="surveyed_start",range_world_id=self.world_id,room_world_id=self.world_id,
                            survey_revision=room["survey_revision"],T_enu_range=np.eye(4).tolist()),
                        source_revisions={r:s["revision"] for r,s in version["sources"].items()})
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
