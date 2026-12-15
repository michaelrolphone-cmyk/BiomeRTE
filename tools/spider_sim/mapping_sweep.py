"""Reproduce room ray-cast comparisons from measured simulated body trajectories.

Ground-truth fixtures score outcomes only. The next-view planner sees its own
accepted observations and reachable view choices, never the fixture geometry.
This benchmark models a pair at supplied scan stations, not successful travel
between them. Travel/frontier planning remains the existing navigation layer.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent.parent / "providers/robot-vision"))
from cooperative_sweep import Coverage,CooperativeSweep,View,rotation
from scan_surface_mesh import ScanSurfaceMesh


def optical_rays():
    v = (2*(np.arange(8)+.5)/8-1)*math.tan(math.radians(22.5))
    return np.array([[-x,-y,1.] for y in v for x in v])


class Room:
    def __init__(self,name,size,stations,boxes=()):
        self.name,self.size,self.stations = name,size,stations
        x,y,z = size
        self.boxes = np.asarray([
            [-.05,0,0,0,y,z],[x,0,0,x+.05,y,z],
            [0,-.05,0,x,0,z],[0,y,0,x,y+.05,z],
            [0,0,-.05,x,y,0],[0,0,z,x,y,z+.05],*boxes],float)

    def cast(self,origin,directions):
        """Return nearest surface distance along non-unit rays (axial depth)."""
        d = np.asarray(directions,float)
        inv = np.divide(1.,d,out=np.full_like(d,np.inf),where=np.abs(d)>1e-12)
        best = np.full(len(d),np.inf)
        for box in self.boxes:
            a,b = (box[:3]-origin)*inv,(box[3:]-origin)*inv
            near,far = np.max(np.minimum(a,b),axis=1),np.min(np.maximum(a,b),axis=1)
            hit = (far >= np.maximum(near,.025)) & (near > .025)
            best = np.minimum(best,np.where(hit,near,np.inf))
        return best

    def scene(self):
        return dict(name=self.name,size_m=self.size,stations=self.stations,boxes=self.boxes.tolist())


def fixtures():
    return [Room("open_room",[4,4,2.5],[[1.15,1.5,0],[2.7,2.6,0]]),
            Room("furnished_room",[5,4,2.5],[[1,1,0],[3.7,2.9,0]],
                 [[2.,1.4,0,2.9,2.2,.85],[.1,2.8,0,1.5,3.6,.6]]),
            Room("doorway",[6,4,2.5],[[1.2,1.1,0],[4.7,2.8,0]],
                 [[2.95,0,0,3.05,1.4,2.5],[2.95,2.4,0,3.05,4,2.5],
                  [2.95,1.4,2.0,3.05,2.4,2.5]])]


def interpolate_pose(frames,t):
    times = np.array([f["time_s"] for f in frames])
    k = int(np.searchsorted(times,t))
    if k == 0:
        return np.array(frames[0]["sensor_position_m"]),np.array(frames[0]["R_world_optical"])
    if k >= len(frames):
        return np.array(frames[-1]["sensor_position_m"]),np.array(frames[-1]["R_world_optical"])
    a,b = frames[k-1],frames[k]
    w = (t-a["time_s"])/(b["time_s"]-a["time_s"])
    p = (1-w)*np.array(a["sensor_position_m"])+w*np.array(b["sensor_position_m"])
    R = (1-w)*np.array(a["R_world_optical"])+w*np.array(b["R_world_optical"])
    u,_,vt = np.linalg.svd(R)
    return p,u@vt


def footprint(frames):
    accepted = [f for f in frames if f["capture_ready"]]
    use = accepted or frames
    return np.concatenate([optical_rays()@np.array(f["R_world_optical"]).T for f in use])


def benchmark(room,model,*,mode,seed,budget_s=150.,latency_s=.1,dropout=.15,
              with_peer=True,keep_trace=False):
    rng = np.random.default_rng(seed)
    cov = Coverage("modeled-room","fixture",voxel_m=.15)
    mesh = ScanSurfaceMesh("modeled-room","fixture")
    frames = model["sensor_frames"]
    period = model["duration_s"]
    pattern = footprint(frames)
    planner = CooperativeSweep(cov,{"mapping_sweep":pattern})
    names = ("spider","rover") if with_peer else ("spider",)
    # Both devices use the same modeled head trajectory in this controlled
    # comparison. The peer's real gimbal may outperform this conservative proxy.
    clocks = {name:0. for name in names}
    headings = {name:0. for name in names}
    steps = {name:0 for name in names}
    errors,cells,shared,cloud,trace = [],set(),{},[],[]
    admitted,total,missing,masked = 0,0,0,0
    pending_pair = {}
    while True:
        rid = min(clocks,key=clocks.get)
        if clocks[rid] >= budget_s:
            break
        station = np.array(room.stations[names.index(rid)])
        if mode == "adaptive":
            if not pending_pair:
                choices = [View(name,str(y),tuple(np.array(room.stations[names.index(name)])+[0,0,.09]),y,period)
                           for name in names for y in range(0,360,15)]
                joint = planner.choose_pair(choices,headings=headings,now_s=clocks[rid],
                                             budget_s=budget_s-max(clocks.values()))
                if joint["action"] == "paired_scan":
                    pending_pair = joint["plans"]
                else:
                    solo = joint.get("plan",{})
                    if solo.get("action") == "scan_sector":
                        pending_pair = {solo["robot_id"]:solo}
            plan = pending_pair.pop(rid,dict(action="no_reachable_view"))
            if plan["action"] != "scan_sector":
                clocks[rid] = budget_s
                continue
            heading = plan["target_heading_deg"]
        else:
            heading = (steps[rid]*25)%360
            plan = dict(action="factory_panorama",expected_gain=None)
        turn = abs((heading-headings[rid]+180)%360-180)/8.
        if clocks[rid]+turn+period > budget_s:
            clocks[rid] = budget_s
            continue
        start = clocks[rid]+turn
        yaw = rotation(heading)
        sequence = []
        for i,frame in enumerate(frames):
            total += 1
            if mode == "adaptive" and not frame["capture_ready"]:
                continue
            p,R = interpolate_pose(frames,max(frames[0]["time_s"],frame["time_s"]-latency_s))
            origin = station+yaw@p
            true_rays = optical_rays()@(yaw@R).T
            depth = room.cast(origin,true_rays)
            valid = np.isfinite(depth) & (depth <= 4.) & (depth >= .025)
            valid &= rng.random(64)>=dropout
            missing += int((~valid).sum())
            native_peer_mask = np.zeros(64,bool)
            if with_peer:
                peer = np.array(room.stations[1-names.index(rid)])+[0,0,.13]
                unit = true_rays/np.linalg.norm(true_rays,axis=1)[:,None]
                along = unit@(peer-origin)
                lateral = np.linalg.norm((peer-origin)-along[:,None]*unit,axis=1)
                native_peer_mask = (along>0)&(lateral<.18)&(along<depth*np.linalg.norm(true_rays,axis=1))
                # A peer silhouette blocks wall evidence; mask it before fusion.
                valid &= ~native_peer_mask
                masked += int(native_peer_mask.sum())
            measured = np.where(valid,depth+rng.normal(0,.008,64),0.)
            read_origin = station+yaw@np.array(frame["sensor_position_m"])
            read_rays = optical_rays()@(yaw@np.array(frame["R_world_optical"])).T
            ends = read_origin+measured[:,None]*read_rays
            truth = origin+np.where(valid,depth,0)[:,None]*true_rays
            err = np.linalg.norm(ends-truth,axis=1)
            errors.extend(err[valid].tolist())
            exposure = f"{steps[rid]}:{i}"
            cov.observe(frame_id="modeled-room",epoch="fixture",robot_id=rid,exposure_id=exposure,
                        origin=read_origin,rays=read_rays,ends=ends,valid=valid,peer_mask=native_peer_mask)
            accurate = valid & (err <= .05)
            for pt in truth[accurate]:
                cell = tuple(np.floor(pt/.15).astype(int))
                cells.add(cell)
                shared.setdefault(cell,set()).add(rid)
            admitted += 1
            mesh.add(points=ends,depths=measured,valid=valid,peer_mask=native_peer_mask,
                     registration=dict(status="qualified",source_id=rid,frame_id="modeled-room",
                                       epoch="fixture",revision=1),exposure_id=exposure)
            if keep_trace:
                cloud.extend([[*np.round(p,4).tolist(),names.index(rid)] for p in ends[valid]])
                sequence.append(dict(time_s=round(start+frame["time_s"],3),
                                     origin=np.round(read_origin,4).tolist(),
                                     axis=np.round((yaw@np.array(frame["R_world_optical"]))[:,2],5).tolist(),
                                     valid_zones=int(valid.sum()),new_cells=len(cells)))
        clocks[rid] = start+period
        headings[rid] = heading
        steps[rid] += 1
        trace.append(dict(robot=rid,start_s=start,end_s=clocks[rid],heading_deg=heading,
                          selected_gain=plan.get("expected_gain"),captures=sequence))
        if mode == "adaptive" and not pending_pair:
            # Both views were chosen before either result was observed.
            sync = max(clocks.values())
            clocks = {name:sync for name in names}
    errors = np.array(errors)
    output = dict(room=room.name,mode=mode,seed=seed,budget_s=budget_s,peer=with_peer,
                  latency_s=latency_s,dropout=dropout,attempted_frames=total,
                  admitted_frames=admitted,valid_returns=len(errors),invalid_zones=missing,
                  masked_peer_zones=masked,accurate_surface_cells=len(cells),
                  shared_accurate_cells=sum(len(r)>1 for r in shared.values()),
                  reconstruction_rmse_m=float(np.sqrt(np.mean(errors**2))) if len(errors) else None,
                  reconstruction_p95_m=float(np.quantile(errors,.95)) if len(errors) else None,
                  scan_actions=steps,coverage=cov.summary(),mesh_faces=len(mesh.faces),
                  frame_binding="synthetic_known_registration_not_a_fitted_hardware_pose")
    if keep_trace:
        output.update(scene=room.scene(),trace=trace,cloud=cloud[::max(1,len(cloud)//9000)],mesh=mesh.export())
    return output


def run(physics,output,budget_s):
    doc = json.loads(Path(physics).read_text())
    # Explicit schema shared with scan_motion.study; no selecting favourable
    # cases out of evaluation rows. The nominal rug scenario is declared here.
    model = doc["room_model_inputs"]
    work = []
    for room in fixtures():
        for seed in (11,29,47):
            for latency in (0.,.05,.1):
                for mode,key in (("factory","factory"),("adaptive","optimized")):
                    work.append((room,model[key],dict(mode=mode,seed=seed,budget_s=budget_s,
                                 latency_s=latency,keep_trace=room.name=="furnished_room" and
                                 seed==11 and latency==.1)))
    rows = []
    with ProcessPoolExecutor(max_workers=4) as pool:
        for row in pool.map(_benchmark_job,work):
            rows.append(row)
            print(json.dumps(dict(completed=len(rows),total=len(work),room=row["room"],
                                  mode=row["mode"],latency_s=row["latency_s"],
                                  accurate_surface_cells=row["accurate_surface_cells"])),flush=True)
    result = dict(schema="spider.mapping-sweep-study/1",physics_sha256=hashlib.sha256(Path(physics).read_bytes()).hexdigest(),
                  assumptions=dict(sensor="8x8, 45-degree rectangular nominal FoV; 5Hz",range_m=4,
                                   sensor_mount="unmeasured prior from existing simulation",
                                   noise_sigma_m=.008,range_dropout=.15,body_turn_rate_deg_s=8,
                                   peers="two supplied stationary scan sites, shared registered fixture frame",
                                   peer_mask="known fixture peer silhouettes; tracker quality evaluated separately",
                                   schedule="concurrent station coverage comparison, not execution of mover/observer slots; live pair requires sequential phases",
                                   comparison="equal 150-second per-robot budgets; factory25-degree steps; adaptive15-degree candidate grid",
                                   exposure_model="0/50/100ms read-lag with pose interpolation at recorded5Hz",
                                   optimization="greedy expected angular novelty per time; no global-optimum claim",
                                   excluded="live control, relocation success, peer identification from images, physical calibration"),
                  results=rows)
    Path(output).parent.mkdir(parents=True,exist_ok=True)
    Path(output).write_text(json.dumps(result,separators=(",",":"))+"\n")
    print(json.dumps(dict(rows=len(rows),output=str(output),bytes=Path(output).stat().st_size)))


def _benchmark_job(args):
    room,model,kwargs = args
    return benchmark(room,model,**kwargs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--physics",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--budget-s",type=float,default=150.)
    args = parser.parse_args()
    run(args.physics,args.output,args.budget_s)
