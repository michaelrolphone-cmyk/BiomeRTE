"""Bounded next-view planning for a shared room, with explicit peer revisit windows.

Planning only: this module does not command a robot or invent an atlas transform.
All positions/directions supplied to one instance are in its named room frame.
Reachability comes from the caller's observed-space navigation planner. A failed
range measurement is an attempted view, never evidence that a ray is free.
"""
from collections import OrderedDict
from dataclasses import dataclass
import math

import numpy as np


def wrap(degrees):
    return (float(degrees) + 180.) % 360. - 180.


def rotation(yaw_deg=0., pitch_deg=0.):
    """Forward/left/up body axes; positive pitch raises the optical axis."""
    y, p = np.deg2rad([yaw_deg, pitch_deg])
    cy, sy, cp, sp = math.cos(y), math.sin(y), math.cos(p), math.sin(p)
    return np.array([[cy*cp, -sy, -cy*sp], [sy*cp, cy, -sy*sp], [sp, 0, cp]])


def zone_rays(fov_deg=45., side=8):
    """Nominal rectangular 8x8 zone centres, expressed forward/left/up.

    This is a modeling prior. Live ingestion uses lidar_fusion.zone_points and
    the fitted sensor extrinsics, including the sensor's image flips.
    """
    if not 1 <= side <= 16 or not 0 < fov_deg < 150:
        raise ValueError("invalid_sensor_geometry")
    v = (2*(np.arange(side)+.5)/side-1)*math.tan(math.radians(fov_deg)/2)
    return np.array([[1., -x, -y] for y in v for x in v])


@dataclass(frozen=True)
class View:
    robot_id: str
    view_id: str
    position_m: tuple
    yaw_deg: float
    duration_s: float
    travel_s: float = 0.
    reachable: bool = True
    pattern: str = "mapping_sweep"

    def __post_init__(self):
        values = [*self.position_m, self.yaw_deg, self.duration_s, self.travel_s]
        if (not self.robot_id or not self.view_id or len(self.position_m) != 3 or
                not all(math.isfinite(float(x)) for x in values) or
                self.duration_s <= 0 or self.travel_s < 0):
            raise ValueError("invalid_view")


class Coverage:
    """Compact derived evidence; no images, IMU streams, or raw range archive.

    A bounded replay window prevents retransmissions counting as new scans.
    Epoch and frame bindings are checked before sharing coverage between robots.
    Surface voxels retain per-robot provenance and independent exposure counts.
    """
    def __init__(self, frame_id, epoch, *, voxel_m=.1, position_bin_m=.4,
                 angle_bin_deg=5., max_cells=100000, replay_window=4096):
        if (not frame_id or not epoch or min(voxel_m,position_bin_m,angle_bin_deg) <= 0
                or min(max_cells,replay_window) <= 0):
            raise ValueError("invalid_coverage_configuration")
        self.frame_id, self.epoch = frame_id, epoch
        self.voxel_m, self.position_bin_m = voxel_m, position_bin_m
        self.angle_bin_deg = angle_bin_deg
        self.max_cells, self.replay_window = max_cells, replay_window
        self.seen = OrderedDict()
        self.surfaces = OrderedDict()
        self.directions = OrderedDict()
        self.attempts = OrderedDict()
        self.evictions = 0
        self.origins = OrderedDict()
        self.origin_sequence = 0

    def _bounded(self, table, key, value):
        table[key] = value
        table.move_to_end(key)
        if len(table) > self.max_cells:
            table.popitem(last=False)
            self.evictions += 1

    def keys(self, origin, rays, *, create_origin=False):
        origin = np.asarray(origin,float)
        nearest = min(self.origins,key=lambda k:np.linalg.norm(self.origins[k]-origin)) if self.origins else None
        if nearest is not None and np.linalg.norm(self.origins[nearest]-origin) <= self.position_bin_m/2:
            p = ("station",nearest)
        elif create_origin:
            self.origin_sequence += 1
            self.origins[self.origin_sequence] = origin.copy()
            if len(self.origins)>512:
                self.origins.popitem(last=False)
            p = ("station",self.origin_sequence)
        else:
            p = ("new",*np.floor(origin/self.position_bin_m).astype(int))
        d = np.asarray(rays, float)
        az = np.degrees(np.arctan2(d[:,1],d[:,0])) % 360
        el = np.degrees(np.arctan2(d[:,2],np.linalg.norm(d[:,:2],axis=1)))
        return [(*p, int(a//self.angle_bin_deg), int((e+90)//self.angle_bin_deg))
                for a,e in zip(az,el)]

    def observe(self, *, frame_id, epoch, robot_id, exposure_id, origin, rays,
                ends, valid, peer_mask=None):
        if (frame_id,epoch) != (self.frame_id,self.epoch):
            raise ValueError("coverage_frame_or_epoch_mismatch")
        if not robot_id or not exposure_id:
            raise ValueError("coverage_observation_identity_missing")
        identity = (robot_id,str(exposure_id))
        if identity in self.seen:
            return dict(accepted=False,reason="duplicate_exposure",new_voxels=0)
        o,d,e = np.asarray(origin,float),np.asarray(rays,float),np.asarray(ends,float)
        v = np.asarray(valid,bool)
        mask = np.zeros(len(v),bool) if peer_mask is None else np.asarray(peer_mask,bool)
        if (o.shape != (3,) or d.shape != e.shape or d.ndim != 2 or d.shape[1] != 3
                or v.shape != (len(d),) or mask.shape != v.shape or
                not np.isfinite(o).all() or not np.isfinite(d).all() or
                not np.isfinite(e[v]).all()):
            raise ValueError("invalid_coverage_scan")
        self.seen[identity] = None
        if len(self.seen) > self.replay_window:
            self.seen.popitem(last=False)
        added = 0
        for key in set(self.keys(o,d,create_origin=True)):
            self._bounded(self.attempts,key,min(8,self.attempts.get(key,0)+1))
        accepted = v & ~mask
        for key in set(self.keys(o,d[accepted])):
            self._bounded(self.directions,key,min(8,self.directions.get(key,0)+1))
        # A zone or retransmission cannot increase an exposure count twice.
        cells = {tuple(np.floor(pt/self.voxel_m).astype(int)) for pt in e[accepted]}
        for cell in cells:
            row = self.surfaces.get(cell)
            if row is None:
                row = dict(count=0,robots=set())
                added += 1
            row = dict(count=min(255,row["count"]+1),robots=row["robots"] | {robot_id})
            self._bounded(self.surfaces,cell,row)
        return dict(accepted=True,new_voxels=added,valid_zones=int(accepted.sum()),
                    masked_peer_zones=int((v&mask).sum()))

    def gain(self, origin, rays):
        keys = set(self.keys(origin,rays))
        if not keys:
            return 0.,0.
        # Successful angular observations saturate; repeatedly invalid directions
        # diminish in priority but stay unknown. This bounds out-of-range retries.
        gain = sum((1/(1+3*self.directions.get(k,0)))/
                   (1+.15*self.attempts.get(k,0)) for k in keys)/len(keys)
        overlap = sum(k in self.directions for k in keys)/len(keys)
        return float(gain),float(overlap)

    def summary(self):
        return dict(frame_id=self.frame_id,epoch=self.epoch,
                    observed_direction_bins=len(self.directions),
                    attempted_direction_bins=len(self.attempts),
                    surface_voxels=len(self.surfaces),
                    shared_voxels=sum(len(r["robots"])>1 for r in self.surfaces.values()),
                    evicted_derived_cells=self.evictions,raw_stream_recorded=False)


class CooperativeSweep:
    """Greedy receding-horizon optimization over reachable, modeled view choices.

    Scores are expected angular novelty per second, with useful overlap and peer
    revisit priority. This is a bounded local optimizer, not a global optimum or
    proof of room completion. Replan after achieved heading and fresh captures.
    """
    def __init__(self, coverage, patterns, *, turn_rate_deg_s=8., peer_period_s=4.,
                 minimum_gain=.08, max_range_m=4., overlap_target=.25):
        if min(turn_rate_deg_s,peer_period_s,max_range_m) <= 0:
            raise ValueError("invalid_sweep_limits")
        self.coverage, self.patterns = coverage, patterns
        self.turn_rate_deg_s, self.peer_period_s = turn_rate_deg_s,peer_period_s
        self.minimum_gain, self.max_range_m = minimum_gain,max_range_m
        self.overlap_target = overlap_target

    def choose_pair(self, candidates, *, headings, now_s, peers=None, budget_s=None,
                    verify_overlap=False):
        """Choose both views in one scoring pass, preserving mover/observer slots.

        Unknown view volumes are only information-gain predictions, never free
        space. The live bridge's peer_fusion.assign still owns route selection.
        This adds station-level scan choices and does not start a second mission.
        """
        by_robot = {}
        for view in candidates:
            proposal = self.choose([view],headings=headings,now_s=now_s,
                                   peers=peers,budget_s=budget_s)
            if proposal["action"] != "scan_sector":
                continue
            rays = np.asarray(self.patterns[view.pattern],float) @ rotation(view.yaw_deg).T
            unit = rays/np.linalg.norm(rays,axis=1)[:,None]
            # Bounded spatial prediction. Sampling bins, not truth-room surfaces.
            unit = unit[::max(1,len(unit)//128)]
            cells = set()
            for distance in (.6,1.2,2.,3.):
                points = np.asarray(view.position_m)+distance*unit
                cells.update(tuple(p) for p in np.floor(points[points[:,2]>=0]/.4).astype(int))
            by_robot.setdefault(view.robot_id,[]).append((proposal,cells,view.travel_s>0))
        if len(by_robot) != 2:
            return dict(action="local_scan",plan=self.choose(candidates,headings=headings,
                        now_s=now_s,peers=peers,budget_s=budget_s),room_complete=False)
        names = sorted(by_robot)
        scored = []
        for a,va,ma in by_robot[names[0]]:
            for b,vb,mb in by_robot[names[1]]:
                if ma and mb:
                    continue
                overlap = len(va&vb)/max(1,min(len(va),len(vb)))
                gain = a["expected_gain"]+b["expected_gain"]
                # Collect complementary content until alignment needs shared
                # landmarks; then deliberately schedule intersecting views.
                gain += (.8 if verify_overlap else -.6)*overlap
                sight = sum(p["peer_window"]["visible"] and p["peer_window"]["required"] for p in (a,b))
                cost = max(a["modeled_cost_s"],b["modeled_cost_s"])
                scored.append(((gain+.4*sight)/cost,a,b,overlap))
        if not scored:
            return dict(action="wait_for_observer",reason="both_choices_require_travel",room_complete=False)
        score,a,b,overlap = max(scored,key=lambda r:(r[0],r[1]["view_id"],r[2]["view_id"]))
        return dict(action="paired_scan",plans={a["robot_id"]:a,b["robot_id"]:b},
                    score=score,predicted_volume_overlap=overlap,
                    mode="shared_landmark_verification" if verify_overlap else "complementary_coverage",
                    coordinator="existing_mobile_pair_mover_observer_slots",
                    modeled_sequential_cost_s=a["modeled_cost_s"]+b["modeled_cost_s"],
                    execution_phases=[dict(scanner=p["robot_id"],observer=q["robot_id"],
                        action=p["named_action"],target_heading_deg=p["target_heading_deg"],
                        observer_action="track_scanner_with_existing_watch_pipeline",
                        requested_peer_update_s=self.peer_period_s,
                        duration_model_s=p["modeled_cost_s"],
                        completion_requires="acknowledged_action_and_fresh_capture") for p,q in ((a,b),(b,a))],
                    room_complete=False)

    def choose(self, candidates, *, headings, now_s, peers=None, budget_s=None):
        """Return one scan intent plus a peer observer intent; execute neither.

        `peers[robot]` is its partner's predicted position in this coverage frame,
        with identity, age_s, position_sigma_m and optional occluded. Missing or
        stale tracking never stops useful local mapping. It requests reacquisition.
        The other robot remains available for tracking while this view is acquired.
        """
        peers = peers or {}
        if not math.isfinite(float(now_s)) or now_s < 0:
            raise ValueError("invalid_planning_time")
        rows = []
        for view in candidates:
            if not view.reachable or view.pattern not in self.patterns:
                continue
            rays = np.asarray(self.patterns[view.pattern],float) @ rotation(view.yaw_deg).T
            if rays.ndim != 2 or rays.shape[1] != 3 or not len(rays) or not np.isfinite(rays).all():
                raise ValueError("invalid_modeled_pattern")
            turn = abs(wrap(view.yaw_deg-headings.get(view.robot_id,view.yaw_deg)))/self.turn_rate_deg_s
            cost = view.duration_s + view.travel_s + turn
            if budget_s is not None and cost > budget_s:
                continue
            gain,overlap = self.coverage.gain(view.position_m,rays)
            peer = peers.get(view.robot_id)
            visible, overdue, bearing = False,not bool(peer),None
            matching_peer = bool(peer and peer.get("frame_id") == self.coverage.frame_id and
                                 peer.get("frame_epoch",peer.get("epoch")) == self.coverage.epoch)
            position = None if not matching_peer else peer.get("position_m")
            if matching_peer and position is not None and peer.get("status") != "lost":
                point = np.asarray(position,float)
                if point.shape not in ((2,),(3,)) or not np.isfinite(point).all():
                    raise ValueError("invalid_peer_prediction")
                delta = point[:2]-np.asarray(view.position_m[:2],float)
                dist = float(np.linalg.norm(delta))
                bearing = math.degrees(math.atan2(delta[1],delta[0]))
                yaw = abs(wrap(bearing-view.yaw_deg))
                age = max(0.,float(peer.get("age_s",0)))
                sigma = max(0.,float(peer.get("sigma_m",peer.get("position_sigma_m",0))))
                margin = math.degrees(math.atan2(3*sigma,max(.1,dist)))
                # XY-only tracks nominate a bearing; a live height/frustum check
                # is still required by the observer before accepting a sighting.
                elevation = abs(math.degrees(math.atan2(point[2]-view.position_m[2],dist))) if len(point)==3 else 0.
                visible = bool(not peer.get("occluded",False) and .1 < dist < self.max_range_m
                               and yaw+margin < 22.5 and elevation+margin < 22.5)
                overdue = age+cost > self.peer_period_s or sigma > .15
            elif not matching_peer or position is None or peer.get("status") == "lost":
                overdue = True
            # Prefer some revisited content, but never reward collecting the same
            # complete view repeatedly. Geometry registration remains independent.
            overlap_bonus = .10*min(overlap/max(self.overlap_target,.01),1)*gain
            score = (gain+overlap_bonus+(.6 if visible and overdue else 0))/cost
            rows.append((score,view.view_id,view,gain,overlap,cost,visible,overdue,bearing))
        if not rows:
            return dict(action="no_reachable_view",reason="budget_or_observed_path",room_complete=False)
        score,_,view,gain,overlap,cost,visible,overdue,bearing = max(rows,key=lambda r:(r[0],r[1]))
        if gain < self.minimum_gain and not (visible and overdue):
            return dict(action="request_frontier",reason="current_viewpoint_saturated",
                        room_complete=False,expected_gain=gain)
        peer = peers.get(view.robot_id,{})
        matching_peer = bool(peer and peer.get("frame_id") == self.coverage.frame_id and
                             peer.get("frame_epoch",peer.get("epoch")) == self.coverage.epoch)
        position = peer.get("position_m") if matching_peer else None
        return dict(action="scan_sector",robot_id=view.robot_id,view_id=view.view_id,
                    target_position_m=list(view.position_m),target_heading_deg=view.yaw_deg,
                    named_action=view.pattern,expected_gain=gain,overlap_fraction=overlap,
                    modeled_cost_s=cost,score=score,room_complete=False,
                    replan_on="achieved_heading_and_distinct_stable_exposures",
                    peer_window=dict(required=overdue,visible=visible,bearing_deg=bearing,
                                     peer_id=peer.get("peer_id"),
                                     action="observe_moving_partner" if matching_peer and position is not None else "acquire_identity",
                                     requested_max_age_s=self.peer_period_s,
                                     observer_needed_during_scan=cost>self.peer_period_s,
                                     achieved_update_interval_s=None),
                    storage="bounded_derived_coverage_and_native_map_keyframes")
