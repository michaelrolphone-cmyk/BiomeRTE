"""Register settled, camera-free walking stations against a witnessed bedroom or room origin."""
from bisect import bisect_left
from pathlib import Path
import json
import tempfile

import numpy as np
from scipy.spatial.transform import Rotation

from spider_room_exploration import translation_match
from spider_survey_map import SOURCE, UP, StationMap, delta_heading, paired, rotation


def read_rows(path):
    with Path(path).open() as f:
        return [json.loads(line) for line in f if line.strip()]


def stationary_native(rows, witness_epoch):
    """Pair actual device quaternions and ranges at rest. Never bridge a hole in capture."""
    def same_reference(epoch):
        return epoch==witness_epoch or (len(epoch)==len(witness_epoch)+2 and
                epoch[:-2]==witness_epoch and epoch[-2]=="survey-relative")
    q_by_tick = {q["us"]: q for tag,q in rows if tag=="q" and q.get("native_q")
                 and q.get("src")==SOURCE and 0<=q.get("age_ms",1000)<=300
                 and same_reference(q.get("epoch") or [])}
    ticks=sorted(q_by_tick)
    seen=set()
    for tag,r in rows:
        if (tag!="r" or not ticks or r.get("src")!=SOURCE or not 0<=r.get("age",10)<=.45
                or r["us"] in seen):
            continue
        seen.add(r["us"])
        i=bisect_left(ticks,r["us"])
        nearest=[q_by_tick[t] for t in ticks[max(0,i-1):i+1]]
        q=min(nearest,key=lambda v:abs(v["us"]-r["us"]))
        if (q["boot"]!=r["boot"] or abs(q["us"]-r["us"])>110000
                or np.linalg.norm(q.get("gyro") or [10.])>.14):
            continue
        def attitude(v):
            return rotation(dict(q=v["native_q"]))
        if (len(nearest)==2 and (nearest[1]["us"]-nearest[0]["us"]>280000
                or (attitude(nearest[1])*attitude(nearest[0]).inv()).magnitude()>np.deg2rad(3))):
            continue
        yield r,q,attitude(q)


def first_forward(rows):
    started=finished=last=None
    for kind,value in rows:
        if kind=="q":
            last=value["us"]
        if kind=="motion" and value["action"]=="forward":
            if started is not None:
                raise ValueError("station capture contains multiple forward intervals")
            started=value["after_us"]
        if kind=="action_complete" and value["action"]=="forward":
            if started is None or last is None or finished is not None:
                raise ValueError("unexpected forward actuator receipt")
            finished=last
    if (started is None)!=(finished is None) or (started is not None and started>=finished):
        raise ValueError("forward interval has no complete actuator receipt")
    return started,finished


def witness_reference(file, mount, height):
    measurements=[x for tag,x in read_rows(file) if tag=="imu" and x.get("src")==SOURCE]
    if len(measurements)<4:
        raise ValueError("original IMU witness is unavailable")
    first=measurements[0]
    if any((x["boot"],x["epoch"])!=(first["boot"],first["epoch"]) for x in measurements):
        raise ValueError("multiple device references in the original witness")
    orientations=Rotation.concatenate([rotation(x) for x in measurements])
    initial=orientations.mean()
    if np.max((orientations*initial.inv()).magnitude())>np.deg2rad(2):
        raise ValueError("original IMU witness was moving")
    up=Rotation.from_matrix(mount["R_imu_optical"]).inv().apply(initial.inv().apply(UP))
    return dict(boot=first["boot"],epoch=first["epoch"],q_xyzw=initial.as_quat().tolist(),
                optical_up=up.tolist(),height_m=height,start_us=first["us"])


def projected(rows, base, mount, original=None):
    samples=stationary_native(rows,base["epoch"])
    if original is not None:
        samples=paired([r for k,r in rows if k=="r"],[q for k,q in rows if k=="q"])
    before,after=[],[]
    cut,done=first_forward(rows)
    with tempfile.TemporaryDirectory() as directory:
        zero=dict(original or base)
        m=StationMap(Path(directory),zero,"projection",mount)
        try:
            m.heading_offset=zero.get("initial_heading_deg",0.)
            for r,q,rot in samples:
                if r["boot"]!=base["boot"] or np.linalg.norm(q.get("gyro") or [10.])>.14:
                    continue
                if original is None:
                    # Every admitted native sample has a checked underlying witness epoch.
                    q=dict(q,epoch=base["epoch"])
                elif abs(delta_heading(rot,m.origin)+m.heading_offset)>30:
                    # Recover relative-only early views near the witnessed heading. Wider
                    # turns use the native capture retained in later recording versions.
                    continue
                if cut is not None and cut<r["us"]<done:
                    continue
                view=m.project((r,q,rot))
                if view:
                    (before if cut is None or r["us"]<=cut else after).append(view)
        finally:
            m.world.close()
    return before,after


def surface_map(views, xy, initial=None):
    result={} if initial is None else dict(initial)
    offset=np.array([*xy,0.])
    for v in views:
        for point,normal in zip(v.relative+offset,v.normals):
            if np.linalg.norm(normal)>.9:
                result[tuple(np.floor(point/.05).astype(int))]=(point,normal)
    return result


def verified_fit(views, main, independent, last_xy):
    """Require agreement of fits built from different sets of reference observations."""
    fits=[translation_match(views,ref,last_xy) for ref in (main,independent)]
    if any(f is None for f in fits):
        return None
    delta=float(np.linalg.norm(fits[0][0]-fits[1][0]))
    if delta>.05:
        return None
    xy=(fits[0][0]+fits[1][0])/2
    proof=dict(fits[0][1],independent_rms_m=fits[1][1]["rms_m"],reference_difference_m=round(delta,4))
    return xy,proof


def recover_station(root, initial_run, witness_run, supplemental, mount):
    path=root/initial_run
    measured=json.loads((path/"zero.json").read_text())
    name=measured.get("continued_from")
    ancestors=[]
    while name and name not in ancestors:
        ancestors.append(name)
        history=json.loads((root/name/"status.json").read_text())
        if history.get("forward_commands")!=0:
            raise ValueError("reference segment contains unaccounted walking")
        name=json.loads((root/name/"zero.json").read_text()).get("continued_from")
    first=json.loads((root/(ancestors[-1] if ancestors else initial_run)/"zero.json").read_text())
    base=witness_reference(root/witness_run/"witnessed-start.jsonl",mount,first["height_m"])
    groups=[]
    for name in reversed(ancestors):
        rows=read_rows(root/name/"raw.jsonl")
        local=None if any(tag=="q" and v.get("native_q") for tag,v in rows) else json.loads((root/name/"zero.json").read_text())
        before,_=projected(rows,base,mount,local)
        groups.append(before)
    recent,post=projected(read_rows(path/"raw.jsonl"),base,mount)
    for file in supplemental:
        observations,_=projected(read_rows(file),base,mount)
        post.extend(observations)
    origin=np.zeros(2)
    anchor_views=[v for group in groups for v in group]+recent
    main=surface_map(anchor_views,origin)
    subset=surface_map(groups[0]+recent if groups else recent[::2],origin)
    fit=verified_fit(post,main,subset,origin)
    if fit is None:
        raise ValueError("overlap has not independently constrained both horizontal coordinates")
    return base,anchor_views,post,fit


class NativeObservation:
    """Read device-fused attitude for delayed geometry checks against this particular witness."""
    def __init__(self, base):
        self.base=base

    def read(self, message):
        snapshot=message.get("snapshot") or {}
        attitude=(snapshot.get("sensors") or {}).get("attitude") or {}
        data=attitude.get("data") or {}
        bno=(snapshot.get("telemetry") or {}).get("bno085") or {}
        if (snapshot.get("receiver_id")!=SOURCE or snapshot.get("boot_id")!=self.base["boot"]
                or data.get("reference_epoch")!=self.base["epoch"] or not snapshot.get("fresh")
                or not attitude.get("valid") or not 0<=attitude.get("effective_age_ms",1000)<=300):
            return None
        tick=data["observed_monotonic_us"]
        gyro,accel=(bno.get(key) or {} for key in ("gyro_rads","accel_ms2"))
        if not all(v.get("valid") and abs(tick-v.get("observed_monotonic_us",-1000000))<130000 for v in (gyro,accel)):
            return None
        return dict(src=SOURCE,boot=self.base["boot"],epoch=self.base["epoch"],us=tick,
                    q=data["quaternion_wxyz"],native_q=data["quaternion_wxyz"],accuracy=data["accuracy"],
                    attitude_basis="native_imu_witness",gyro=[gyro[k] for k in "xyz"],
                    accel_ms2=[accel[k] for k in "xyz"],age_ms=attitude["effective_age_ms"])


def station_checkpoint_matches(motion, saved, current):
    """Allow a new idle socket session on the same boot with no additional gait."""
    if motion.get("state") != 0 or motion.get("routine") or motion.get("control_source") == "infrared":
        return False
    if current == saved:
        return True
    return (
        bool(saved["session"]) and bool(current["session"]) and current["session"] != saved["session"]
        and current["actuator_boot"] is not None and current["actuator_boot"] == saved["actuator_boot"]
        and type(current["completed_walk_cycles"]) is int
        and current["completed_walk_cycles"] == saved["completed_walk_cycles"]
        and current["last_acknowledged_sequence"] == 0
        and motion.get("last_accepted_sequence") == 0
        and motion.get("action") == "stand"
    )


async def continue_walk(state, path, mission):
    import asyncio
    import time
    from contextlib import suppress
    from spider_carpet_survey import (Hardware,Capture,SURVEYS,WORLD,angle_error,
                                     idle_motion,load_mount,motion_receipt,point_export)
    from spider_room_exploration import CELL, MAX_STEP, VIEW_SPACING, cell, doorway_cells
    from vision_config import atomic_json

    root=state/SURVEYS
    source=root/mission["source_survey"]
    support=source/mission["support_scan"]
    result=dict(mission,state="starting",run_id=path.name,source=SOURCE,operation="survey",
                scope="room",measured_turn_deg=0.,forward_commands=0)
    def publish(phase,**changes):
        result.update(changes,phase=phase)
        atomic_json(path/"status.json",result)
    publish("restoring_registered_stations")
    mapper=cap=None
    try:
        source_scope = json.loads((source/"status.json").read_text()).get("scope")
        scope = "connected" if source_scope == "connected" else "room"
        result["scope"] = scope
        previous_support = None
        supplemental = []
        if mission.get("continue_support"):
            previous_support = source/mission["continue_support"]
            checkpoint = json.loads((previous_support/"status.json").read_text())
            if checkpoint.get("state") != "recorded" or checkpoint.get("forward_commands") != 0:
                raise ValueError("the supplementary scan has no completed stationary checkpoint")
            supplemental.append(previous_support/"raw.jsonl")
        mount=load_mount(root)
        if not mount:
            raise ValueError("surveyed LiDAR mounting transform is unavailable")
        if not support.exists():
            zero=json.loads((source/"zero.json").read_text())
            reference=witness_reference(root/mission["origin_witness"]/"witnessed-start.jsonl",mount,zero["height_m"])
            publish("collecting_post_step_overlap")
            await capture_support(state,source,support,reference,path,previous_support=previous_support)
        supplemental.append(support/"raw.jsonl")
        base,anchor,post,fit=recover_station(root,source.name,mission["origin_witness"],supplemental,mount)
        expected=json.loads((support/"status.json").read_text())["receipt"]
        async with Hardware(state) as hw:
            if hw.mapping.get("world_id")!=WORLD or not hw.mapping.get("world_db"):
                raise ValueError("the spider's surveyed world is unavailable")
            hw.attitude=NativeObservation(base)
            mapper=StationMap(path,base,path.name,mount,world_file=hw.mapping["world_db"],resolution=hw.mapping.get("resolution_m",.1))
            mapper.explorer.scope=scope
            atomic_json(path/"zero.json",dict(base,frame="original marked carpet position",reference_run=source.name))
            mapper.admit(anchor)
            mapper.admit(post,fit)
            main=surface_map(post,fit[0],surface_map(anchor,np.zeros(2)))
            subset=surface_map(post[::2],fit[0],surface_map(anchor[::2],np.zeros(2)))
            def export():
                result.update(mapper.report(),exported_points=point_export(mapper,path))
                atomic_json(path/"trajectory.json",dict(map_id=path.name,frame="carpet zero",positions=mapper.path))
            export()
            elapsed=time.monotonic()
            motion=idle_motion(await hw.status())
            current_receipt=motion_receipt(motion)
            if not station_checkpoint_matches(motion,expected,current_receipt):
                raise ValueError("the post-step actuator checkpoint no longer matches")
            interval=[]
            class StationCapture(Capture):
                def record(self,tag,value):
                    super().record(tag,value)
                    if tag in ("r","q"):
                        interval.append((tag,value))
            with (path/"raw.jsonl").open("x",buffering=1) as raw:
                cap=StationCapture(hw,path,raw)
                cap.session=current_receipt["session"]
                cap.previous_sequence=current_receipt["last_acknowledged_sequence"]
                cap.record("mobile_reference",dict(source=source.name,support=support.name,original=mission["origin_witness"],
                                                   registered_xy_m=fit[0].tolist(),evidence=fit[1]))
                if current_receipt != expected:
                    cap.record("actuator_reconnect",dict(previous=expected,current=current_receipt))
                origin=Rotation.from_quat(base["q_xyzw"])
                def views(rows):
                    return [v for pair in stationary_native(rows,base["epoch"]) if (v:=mapper.project(pair))]
                async def settle():
                    end=time.monotonic()+4.
                    first=None
                    while time.monotonic()<end:
                        q,r=await cap.sample()
                        if q and r and np.linalg.norm(q["gyro"])<.14 and 8.7<np.linalg.norm(q["accel_ms2"])<10.9:
                            up=rotation(q).inv().apply(UP)
                            if up@origin.inv().apply(UP)<np.cos(np.deg2rad(35)):
                                raise ValueError("tilt exceeds the walking survey envelope")
                            if up@np.array(q["accel_ms2"])/np.linalg.norm(q["accel_ms2"])<np.cos(np.deg2rad(8)):
                                first=None
                            elif first is None:
                                first=q["us"]
                            elif q["us"]-first>=400000:
                                return delta_heading(rotation(q),origin)
                        else:
                            first=None
                        await asyncio.sleep(.045)
                    raise ValueError("settled native attitude and LiDAR are unavailable")
                def recent_clear(heading):
                    end=cap.imu[-1]["us"]
                    neutral=views([(k,v) for k,v in interval if v["us"]>=end-900000])
                    if len(neutral)<2:
                        return False
                    recent=neutral[-3:]
                    # A confirmed low obstacle in the most recent frame vetoes travel.
                    return mapper.explorer.clearance(recent[-1],heading) and sum(mapper.explorer.clearance(v,heading) for v in recent)>=2
                def footprint_in_room(heading):
                    if scope == "connected":
                        return True
                    thresholds=doorway_cells(mapper.patches)
                    direction=np.array([np.cos(np.deg2rad(heading)),np.sin(np.deg2rad(heading))])
                    return not any(cell(mapper.station_xy+direction*d) in thresholds for d in np.arange(0,MAX_STEP+.14,CELL/3))
                async def action(mode,name):
                    try:
                        await cap.action(mode,name)
                    except Exception:
                        if cap.sequence is not None:
                            with suppress(Exception):
                                m=idle_motion(await hw.status())
                                if (m["session"]==cap.session and m.get("control_source")=="socket" and
                                        (m.get("last_acknowledged_sequence")==cap.sequence or m.get("routine"))):
                                    await hw.command("stop","none")
                        raise
                async def turn(direction):
                    await action("gait",direction)
                    return await settle()
                heading=await settle()
                if abs(angle_error(heading,json.loads((support/"status.json").read_text())["native_heading_deg"]))>6:
                    raise ValueError("settled inertial heading differs from the post-step checkpoint")
                latest=read_rows(support/"raw.jsonl")
                old=list(stationary_native(latest,base["epoch"]))
                current=cap.scans[-1]
                errors=[]
                for r,_,_ in old[-5:]:
                    good=np.isin(r["status"],[5,9])&np.isin(current["status"],[5,9])
                    if sum(good)>=12:
                        difference=abs(np.asarray(r["d"])[good]-np.asarray(current["d"])[good])
                        if current_receipt == expected or np.quantile(difference,.75)<=100:
                            errors.append(np.median(difference))
                if not errors or min(errors)>45:
                    raise ValueError("post-step range geometry has changed since the capture")
                result["localized"]=True
                # Each initial segment covered part of a station. A new qualified
                # panorama may combine overlapping settled observations at that station.
                def bearings(observations):
                    bins={}
                    for v in observations:
                        rays=v.points@v.optical.T
                        axis=v.optical[:,2]
                        pitch=np.degrees(np.arctan2(axis[2],np.linalg.norm(axis[:2])))
                        for b in np.unique(np.floor((np.degrees(np.arctan2(rays[:,1],rays[:,0]))%360)/30).astype(int)):
                            lo,hi=bins.get(int(b),(pitch,pitch))
                            bins[int(b)]=(min(lo,pitch),max(hi,pitch))
                    return bins
                def mark_if_surveyed(xy,observations):
                    sectors=bearings(observations)
                    if len(sectors)==12 and all(b-a>=4 for a,b in sectors.values()):
                        mapper.explorer.survey_viewpoint(xy,mapper.patches)
                mark_if_surveyed(np.zeros(2),anchor)
                mark_if_surveyed(mapper.station_xy,post)
                last_panorama=mapper.station_xy.copy()
                publish("finding_clear_route",state="mapping")
                while time.monotonic()-elapsed < 3600 and result["forward_commands"]<240:
                    target=mapper.explorer.plan(mapper.station_xy)
                    coverage=mapper.explorer.coverage
                    if (target is None and coverage.get("frontier_cells")==0 and coverage.get("unresolved_approach_cells")==0
                            and coverage.get("surveyed_viewpoints",0)>=2 and len(mapper.path)>=3
                            and mapper.report()["pitched_sectors"]==12 and mapper.report()["furthest_from_zero_m"]>=.7*VIEW_SPACING):
                        export()
                        publish("reachable_room_surveyed",state="complete",localized=True)
                        return result
                    if np.linalg.norm(mapper.station_xy-last_panorama)>=.75*VIEW_SPACING:
                        last_panorama=mapper.station_xy.copy()
                        accumulated=0.
                        missed=0
                        next_pitch=0.
                        for _ in range(70):
                            publish("scanning_viewpoint",station_turn_deg=round(accumulated,1))
                            if abs(accumulated)>=next_pitch:
                                await action("routine","fighting")
                                heading=await settle()
                                next_pitch+=35.
                            prior_heading=heading
                            heading=await turn("turn_left")
                            change=angle_error(heading,prior_heading)
                            accumulated+=change
                            missed=missed+1 if abs(change)<2 else 0
                            if abs(accumulated)>=360 or missed>=3:
                                break
                        observed=views(interval)
                        position=verified_fit(observed,main,subset,mapper.station_xy)
                        if position and np.linalg.norm(position[0]-mapper.station_xy)<.08:
                            mapper.confirm_position(position)
                            mapper.admit(observed)
                            mark_if_surveyed(mapper.station_xy,observed)
                            main=surface_map(observed,mapper.station_xy,main)
                            subset=surface_map(observed[::2],mapper.station_xy,subset)
                        export()
                        target=mapper.explorer.plan(mapper.station_xy)
                    direct=target-mapper.station_xy if target is not None else None
                    preferred=np.degrees(np.arctan2(direct[1],direct[0])) if direct is not None else heading
                    direction="turn_left" if angle_error(preferred,heading)>0 else "turn_right"
                    # Confirm local support at the actual bearing even when routing has a weak XY prior.
                    found=False
                    switched=False
                    stagnant=0
                    for turn_index in range(44):
                        on_route=direct is None or abs(angle_error(preferred,heading))<48 or switched or turn_index>=10
                        if on_route and recent_clear(heading) and footprint_in_room(heading):
                            found=True
                            break
                        if turn_index==0:
                            heading=await settle()
                            if on_route and recent_clear(heading) and footprint_in_room(heading):
                                found=True
                                break
                        before=heading
                        heading=await turn(direction)
                        result["measured_turn_deg"]=round(result["measured_turn_deg"]+angle_error(heading,before),1)
                        stagnant=stagnant+1 if abs(angle_error(heading,before))<2 else 0
                        publish("finding_clear_route",heading_deg=round(heading,1))
                        if stagnant>=3 or turn_index==21:
                            if switched:
                                break
                            switched,stagnant=True,0
                            direction="turn_right" if direction=="turn_left" else "turn_left"
                    if not found:
                        raise ValueError("both turning directions exhausted the measured routes with forward clearance")
                    cap.record("motion",dict(action="forward",after_us=cap.scans[-1]["us"],from_xy_m=mapper.station_xy.tolist()))
                    result["forward_commands"]+=1
                    publish("walking",localized=False)
                    await action("gait","forward")
                    interval.clear()
                    heading=await settle()
                    frozen=mapper.station_xy.copy()
                    fit=None
                    moved_views=[]
                    direction="turn_left" if len(mapper.path)%2 else "turn_right"
                    switched=False
                    stagnant=0
                    last_pitch=heading
                    for look in range(48):
                        moved_views=views(interval)
                        fit=verified_fit(moved_views,main,subset,frozen)
                        if fit:
                            break
                        publish("localizing_after_gait",post_step_scans=len(moved_views),heading_deg=round(heading,1))
                        if look==0 or abs(angle_error(heading,last_pitch))>40:
                            await action("routine","fighting")
                            heading=await settle()
                            last_pitch=heading
                        else:
                            before=heading
                            heading=await turn(direction)
                            stagnant=stagnant+1 if abs(angle_error(heading,before))<2 else 0
                            if stagnant>=3 or look==24:
                                if switched:
                                    break
                                switched,stagnant=True,0
                                direction="turn_right" if direction=="turn_left" else "turn_left"
                    if fit is None:
                        raise ValueError("new station remains ambiguous after the pitched scan and measured turns")
                    if np.linalg.norm(fit[0]-frozen)<.015:
                        mapper.confirm_position(fit)
                        mapper.admit(moved_views)
                        result["localized"]=True
                        raise ValueError("completed gait produced less than 1.5 cm of independently measured travel")
                    mapper.admit(moved_views,fit)
                    mark_if_surveyed(mapper.station_xy,moved_views)
                    cap.record("station_fix",dict(xy_m=fit[0].tolist(),evidence=fit[1]))
                    main=surface_map(moved_views,fit[0],main)
                    subset=surface_map(moved_views[::2],fit[0],subset)
                    export()
                    publish("registered_station",localized=True)
                    interval.clear()
                    heading=await settle()
                raise ValueError("walking survey budget reached with unverified room boundaries")
    except Exception as exc:
        publish("stopped",state="partial" if mapper and mapper.scans else "unavailable",reason=str(exc))
    finally:
        if mapper:
            try:
                result.update(mapper.report(),exported_points=point_export(mapper,path))
                atomic_json(path/"trajectory.json",dict(map_id=path.name,frame="carpet zero",positions=mapper.path))
            finally:
                mapper.world.close()
        atomic_json(path/"status.json",result)
    return result


async def capture_support(state, source, support, base, mission_directory, *, previous_support=None):
    """Collect a bounded supplementary scan at an unlocated station, preserving the mark."""
    import asyncio
    import time
    from contextlib import suppress
    from spider_carpet_survey import Capture,Hardware,angle_error,idle_motion,motion_receipt
    from vision_config import atomic_json

    if previous_support is None:
        receipt=json.loads((source/"settled-actuator.json").read_text())
    else:
        receipt=json.loads((previous_support/"status.json").read_text())["receipt"]
    old_rows=read_rows((previous_support or source)/"raw.jsonl")
    previous=list(stationary_native(old_rows,base["epoch"]))
    if not previous:
        raise ValueError("missing settled native observations after the first gait")
    old_tick=previous[-1][0]["us"]
    prior=[r for r,_,_ in previous if old_tick-r["us"]<750000]
    cap=None
    async with Hardware(state) as hw:
        hw.attitude=NativeObservation(base)
        motion=idle_motion(await hw.status())
        current_receipt=motion_receipt(motion)
        if not station_checkpoint_matches(motion,receipt,current_receipt):
            raise ValueError("source actuator receipt has changed before the supplementary scan")
        support.mkdir(mode=0o700)
        with (support/"raw.jsonl").open("x",buffering=1) as raw:
            cap=Capture(hw,mission_directory,raw)
            cap.session=current_receipt["session"]
            cap.previous_sequence=current_receipt["last_acknowledged_sequence"]
            origin=Rotation.from_quat(base["q_xyzw"])
            async def settled():
                deadline=time.monotonic()+4.
                first=None
                while time.monotonic()<deadline:
                    q,r=await cap.sample()
                    if q and r and np.linalg.norm(q["gyro"])<.14 and 8.7<np.linalg.norm(q["accel_ms2"])<10.9:
                        gravity=rotation(q).inv().apply(UP)
                        if gravity@origin.inv().apply(UP)<np.cos(np.deg2rad(35)):
                            raise ValueError("unusual body tilt during the supplementary scan")
                        if first is None:
                            first=q["us"]
                        elif q["us"]-first>.3e6:
                            return delta_heading(rotation(q),origin)
                    else:
                        first=None
                    await asyncio.sleep(.045)
                raise ValueError("no settled IMU and range sample")
            proof=dict(state="collecting",forward_commands=0)
            try:
                start=await settled()
                current=cap.scans[-1]
                errors=[]
                for r in prior:
                    good=np.isin(r["status"],[5,9])&np.isin(current["status"],[5,9])
                    if sum(good)>=12:
                        difference=abs(np.asarray(r["d"])[good]-np.asarray(current["d"])[good])
                        if current_receipt == receipt or np.quantile(difference,.75)<=100:
                            errors.append(np.median(difference))
                if not errors or min(errors)>48:
                    raise ValueError("the last stationary range fingerprint has changed")
                cap.record("native_witness",dict(boot=base["boot"],q0_xyzw=base["q_xyzw"],xy="unlocalized",receipt=current_receipt))
                if current_receipt != receipt:
                    cap.record("actuator_reconnect",dict(previous=receipt,current=current_receipt))
                previous_turn=next((v["action"] for k,v in reversed(old_rows) if k=="action_complete" and
                                    v["action"] in ("turn_left","turn_right")),"turn_right")
                direction="turn_left" if previous_turn=="turn_right" else "turn_right"
                await cap.action("routine","fighting")
                heading=await settled()
                last_pitch=heading
                stalled=0
                for i in range(20):
                    before=heading
                    await cap.action("gait",direction)
                    heading=await settled()
                    stalled=stalled+1 if abs(angle_error(heading,before))<2 else 0
                    proof.update(turns=i+1,native_heading_deg=heading)
                    atomic_json(support/"status.json",proof)
                    if abs(angle_error(heading,start))>105 or stalled>=4:
                        break
                    if abs(angle_error(heading,last_pitch))>40:
                        await cap.action("routine","fighting")
                        heading=await settled()
                        last_pitch=heading
                proof.update(state="recorded",native_heading_deg=heading,receipt=motion_receipt(idle_motion(await hw.status())))
            except Exception as exc:
                proof.update(state="interrupted",reason=str(exc))
                raise
            finally:
                atomic_json(support/"status.json",proof)
                if cap.sequence is not None:
                    with suppress(Exception):
                        m=idle_motion(await hw.status())
                        if m["session"]==cap.session and m.get("control_source")=="socket" and (
                                m.get("last_acknowledged_sequence")==cap.sequence or m.get("routine")):
                            await hw.command("stop","none")
