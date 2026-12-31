"""Recover a live pose and a traversable route in an existing carpet-frame survey."""
import json
from math import atan2, degrees

import numpy as np
from scipy.ndimage import distance_transform_edt
from scipy.spatial import cKDTree

from local_lidar_slam import register_scan
from range_world import RangeWorld
from spider_room_exploration import RoomExplorer, cell, center, doorway_cells
from spider_survey_map import SOURCE, View, yaw

WORLD = "spider-carpet-station"
POSITION_TOLERANCE_M = .15


class SavedRoom:
    def __init__(self, mapping, root, request):
        survey = request.get("survey")
        if survey:
            directories = [root/survey]
        else:
            directories = sorted((p.parent for p in root.glob("*/status.json")),
                                 key=lambda p: (p/"status.json").stat().st_mtime, reverse=True)
        source = None
        for directory in directories:
            file = directory/"status.json"
            if not file.exists():
                continue
            info = json.loads(file.read_text())
            if (info.get("state") not in ("complete", "partial") or info.get("operation","survey")!="survey"
                    or info.get("run_id")!=directory.name or info.get("map_id")!=directory.name
                    or info.get("source")!=SOURCE or info.get("confirmed_steps",0)<1):
                continue
            if source is None or info["state"]=="complete":
                source = directory, info
            if info["state"]=="complete":
                break
        if source is None:
            raise ValueError("no saved walking survey with localized floor")
        directory, self.status = source
        self.zero = json.loads((directory/"zero.json").read_text())
        self.id, self.revision = self.status["map_id"], self.status["revision"]
        self.explorer = RoomExplorer(self.status.get("scope","room"))
        self.patches = {}
        world = RangeWorld(mapping["world_db"], WORLD, mapping.get("resolution_m",.1))
        try:
            link = world.links(self.revision).get(("spider",self.id), {})
            if link.get("zero_id")!=self.id or not np.allclose(link.get("T_world_submap", []), np.eye(4)):
                raise ValueError("saved survey has no matching carpet origin in this world")
            frames = world.frames(self.revision,"spider",self.id)
            for frame in frames.values():
                pose = np.asarray(frame["pose"])
                xyz = np.asarray(frame["ends"]) @ pose[:3,:3].T
                normals = np.asarray(frame["normals"]) @ pose[:3,:3].T
                rel = xyz + [0.,0.,pose[2,3]]
                self.explorer.observe(pose[:2,3], View(frame, np.asarray(frame["ends"]), pose[:3,:3], pose[2,3], normals, rel))
                for pt,n in zip(xyz+pose[:3,3],normals):
                    if np.linalg.norm(n)>.9:
                        self.patches[tuple(np.floor(pt/.07).astype(int))] = (pt,n)
            self.places = {p["id"]:p for p in world.places()}
        finally:
            world.close()
        if self.explorer.scope=="room":
            self.explorer.thresholds = doorway_cells(self.patches) & self.explorer.open
        self.floor = self.explorer.open - self.explorer.blocked_cells()
        if not self.patches or not self.floor:
            raise ValueError("saved survey lacks usable geometry and traversable floor")

    def destination(self, request):
        name = request.get("place")
        heading = yaw_tolerance = None
        distance = POSITION_TOLERANCE_M
        if name is None:
            xy = np.asarray(request["xy"], float)
        elif name=="carpet-mark":
            xy = np.zeros(2)
            heading, yaw_tolerance = 0., 15.
        else:
            place = self.places.get(name)
            if not place or (place.get("world_id") not in (None,WORLD)
                             or (place.get("robot_classes") and "lafvin-spider" not in place["robot_classes"])):
                raise ValueError("unknown or ineligible destination in the spider world")
            pose = np.asarray(place["T_world_pose"], float)
            xy = pose[:2,3]
            tol = place.get("tolerance",{})
            distance = tol.get("distance_m",distance)
            if "yaw_rad" in tol:
                heading = degrees(atan2(pose[1,0],pose[0,0]))
                yaw_tolerance = degrees(tol["yaw_rad"])
        if xy.shape!=(2,) or not np.all(np.isfinite(xy)) or cell(xy) not in self.floor:
            raise ValueError("destination is outside observed traversable floor")
        return xy, distance, heading, yaw_tolerance


def structural_samples(views):
    xyz, normals = [], []
    for v in views:
        good = (np.linalg.norm(v.normals,axis=1)>.9) & (abs(v.normals[:,2])<.55)
        xyz.extend(v.relative[good])
        normals.extend(v.normals[good])
    if len(xyz)<20:
        raise ValueError("too few non-floor surfaces to locate the spider in the saved map")
    xyz, normals = np.asarray(xyz), np.asarray(normals)
    _, keep = np.unique(np.floor(xyz/.12).astype(int),axis=0,return_index=True)
    # Spread samples around the panorama so one large nearby wall cannot dominate.
    order = keep[np.argsort(np.arctan2(xyz[keep,1], xyz[keep,0]))]
    select = order[np.linspace(0,len(order)-1,min(128,len(order)),dtype=int)]
    return xyz[select], normals[select]


def locate_in_saved_room(views, room, known_heading, at_mark):
    """Correlate a complete panorama on observed floor, refine in 3D, reject aliases."""
    points, directions = structural_samples(views)
    target, normals = np.asarray(list(room.patches.values())).transpose(1,0,2)
    keep = (abs(normals[:,2])<.55)
    target, normals = target[keep], normals[keep]
    if len(target)<20 or np.linalg.svd(directions[:,:2],compute_uv=False)[-1]<1.5:
        raise ValueError("independent wall directions are missing for saved-map localization")
    floor = np.array([center(p) for p in sorted(room.floor)])
    if at_mark:
        floor = floor[np.linalg.norm(floor,axis=1)<=.25]
    if not len(floor):
        raise ValueError("no traversable starting pose in the saved survey")

    res = .08
    idx = np.floor(target[:,:2]/res).astype(int)
    lo = idx.min(axis=0)-2
    shape = idx.max(axis=0)-lo+3
    # Bound raster memory for long, sparse surveys. The fallback scores the same
    # endpoint distances directly against the XY tree.
    field = None
    if np.prod(shape)<=4_000_000:
        grid = np.ones(tuple(shape), bool)
        grid[tuple((idx-lo).T)] = False
        field = distance_transform_edt(grid)*res
    tree2 = cKDTree(target[:,:2]) if field is None else None
    angles = (-4., 0., 4.) if known_heading else range(-180,180,12)
    coarse = []
    for angle in angles:
        rays = (points @ yaw(angle).T)[:,:2]
        for batch in np.array_split(floor,max(1,(len(floor)+95)//96)):
            query = rays[None,:,:]+batch[:,None,:]
            if field is None:
                dist = tree2.query(query)[0]
            else:
                ij = np.floor(query/res).astype(int)-lo
                inside = np.all((ij>=0)&(ij<shape),axis=2)
                clipped = np.clip(ij,0,shape-1)
                dist = np.where(inside,field[clipped[:,:,0],clipped[:,:,1]],.40)
            costs = np.minimum(dist,.40).mean(axis=1)
            coarse.extend((float(c),float(angle),xy) for c,xy in zip(costs,batch))
    seeds = []
    for cost,angle,xy in sorted(coarse,key=lambda x:x[0]):
        if seeds and cost>seeds[0][0]+.09:
            break
        if all(np.linalg.norm(xy-other)>.23 or abs((angle-a+180)%360-180)>9 for _,a,other in seeds):
            seeds.append((cost,angle,xy))
        if len(seeds)>=36:
            if cost<=seeds[0][0]+.015:
                raise ValueError("ambiguous starting pose in the saved map")
            break

    tree = cKDTree(target)
    matches = []
    for _,angle,xy in seeds:
        pose = np.eye(4)
        pose[:3,:3], pose[:2,3] = yaw(angle), xy
        fit = register_scan(points,pose,target,normals)
        if not fit or fit[1]["observable_dof"]!=3:
            continue
        transform, evidence = fit
        here = transform[:2,3]
        heading = degrees(atan2(transform[1,0],transform[0,0]))
        if (cell(here) not in room.floor or (known_heading and abs(heading)>9)
                or (at_mark and np.linalg.norm(here)>.23)):
            continue
        measured = points @ transform[:3,:3].T + transform[:3,3]
        normal = directions @ transform[:3,:3].T
        dist, ids = tree.query(measured,k=4)
        residual = abs(np.sum(normals[ids]*(measured[:,None,:]-target[ids]),axis=2))
        agree = abs(np.sum(normals[ids]*normal[:,None,:],axis=2))>.90
        error = np.min(np.where((dist<.30)&agree,residual,.20),axis=1)
        good = error<.05
        bins = np.floor((np.degrees(np.arctan2(points[good,1],points[good,0]))%360)/45).astype(int)
        if good.mean()<.66 or len(set(bins))<3:
            continue
        score = float(np.mean(np.minimum(error,.15)))
        matches.append((score,here.copy(),heading,evidence,float(good.mean())))
    if not matches:
        raise ValueError("fresh panorama does not match the saved map in position and heading")
    matches.sort(key=lambda r:r[0])
    cost,xy,heading,evidence,support = matches[0]
    for other,there,angle,_,_ in matches[1:]:
        separate = np.linalg.norm(xy-there)>.22 or abs((angle-heading+180)%360-180)>10
        if separate and other<=cost+.009:
            raise ValueError("ambiguous starting pose in the saved map")
    return xy, heading, dict(inliers=evidence["inliers"], plane_residual_m=evidence["median_plane_residual_m"],
                             panorama_support=round(support,3), observable_xy_yaw=3)
