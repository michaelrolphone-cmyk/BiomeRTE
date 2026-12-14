"""Offline exercise of the installed survey entry point and its two device boundaries."""
import asyncio
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import spider_carpet_survey as survey
from spider_survey_map import SOURCE, UP, fit_mount, paired
from range_world import RangeWorld
from spider_room_exploration import CELL, RoomExplorer, doorway_cells
from spider_survey_navigation import locate_in_saved_room
from spider_survey_map import View
from spider_station_recovery import continue_walk, first_forward, station_checkpoint_matches, stationary_native

BASE = np.array([[0.,0.,1.], [-1.,0.,0.], [0.,-1.,0.]])


class Room:
    """Ray-cast a small room against each actual optical zone, using an independent pose."""
    def __init__(self, state, *, offline=False, change_epoch=False, no_turn=False, carry=False, stride=.16, partition=False, lost_after_step=False, drop=False, second_stride=None, carpet=False):
        self.t = 100.
        self.heading = self.pitch = 0.
        self.xy = np.zeros(2)
        self.truth = []
        self.stride, self.partition, self.lost_after_step, self.drop = stride, partition, lost_after_step, drop
        self.walked = False
        self.boot = "boot"
        self.imu_bias = 0.
        self.second_stride = second_stride
        self.start_at = 0.
        self.action = None
        self.commands = []
        self.offline, self.change_epoch, self.no_turn = offline, change_epoch, no_turn
        self.ack = self.cycles = 0
        self.carry = carry
        self.carpet = carpet
        self.mapping = dict(world_id=survey.WORLD, world_db=str(state/"range.sqlite3"))

    def monotonic(self):
        return self.t

    async def sleep(self, duration):
        self.t += duration

    async def __aenter__(self):
        return self

    async def __aexit__(self,*exc):
        pass

    async def command(self, mode, action):
        self.commands.append((mode,action))
        self.start_at, self.action, self.start_yaw = self.t, mode, self.heading
        self.name, self.start_xy = action, self.xy.copy()
        self.ack += 1
        if self.carry:
            self.heading += 110.
        return dict(delivery="queued",session="test",sequence=self.ack)

    async def status(self):
        return dict(robot_id="spider",command_route_ready=not self.offline, capture_age_upper_s=.02,
                    motion=dict(session="test",state=int(self.action is not None),actuator_ready=True,
                                timed_gaits=True,carpet_gait_v2=self.carpet,available_routines=["fighting"],control_source="socket",
                                action="custom" if self.action=="routine" or getattr(self,"name",None)=="fighting" else "stand",
                                completed_walk_cycles=self.cycles, last_acknowledged_sequence=self.ack))

    async def read(self):
        self.t += .10
        rate = 0.
        if self.action:
            t=self.t-self.start_at
            if self.action=="routine":
                self.pitch=15*np.sin(t*np.pi*2) if t<1.5 else 0.
                if t>=1.5:
                    self.ack+=len(survey.ROUTINES["fighting"])-1
                    self.action=None
            elif self.action in ("gait","carpet_gait"):
                step=0. if self.no_turn or self.name=="forward" else (24. if self.name=="turn_left" else -24.)
                self.heading=self.start_yaw+step*min(t,1)
                rate=np.deg2rad(step) if t<=1 else 0.
                if self.name=="forward":
                    h = np.deg2rad(self.start_yaw)
                    stride = self.second_stride if self.truth and self.second_stride is not None else self.stride
                    self.xy = self.start_xy + min(t,1)*stride*np.array([np.cos(h),np.sin(h)])
                    self.walked = True
                    if t>=1.2:
                        self.truth.append(self.xy.copy())
                if t>=1.2:
                    self.action=None
                    self.cycles+=1
        status=await self.status()
        if self.offline:
            return None,None,status
        rotation=Rotation.from_euler("z",self.heading,degrees=True)*Rotation.from_euler("y",-self.pitch,degrees=True)
        q=(Rotation.from_euler("z",self.imu_bias,degrees=True)*rotation).as_quat()
        tick=int(self.t*1e6)
        epoch=[SOURCE,self.boot,int(self.change_epoch and bool(self.commands))]
        imu=dict(us=tick,q=q[[3,0,1,2]].tolist(),src=SOURCE,boot=self.boot,epoch=epoch,accuracy=2,
                 gyro=(rate*rotation.inv().apply(UP) + np.array([0.,-np.deg2rad(30*np.pi*np.cos(t*np.pi*2)) if self.action=="routine" and t<1.5 else 0.,0.])).tolist(),age_ms=18,t=self.t)
        idx=np.arange(64)
        rays=np.column_stack(((1-2*((idx%8+.5)/8))*np.tan(np.pi/8),
                              (1-2*((idx//8+.5)/8))*np.tan(np.pi/8),np.ones(64)))
        dirs=rotation.apply(rays@BASE.T)
        planes=np.where(dirs>0,np.array([1.25,1.5,1.8]),np.array([-1.25,-1.5,-.12]))
        origin = np.array([*self.xy, 0.])
        with np.errstate(divide="ignore", invalid="ignore"):
            depth=np.min((planes-origin)/dirs,axis=1)
            if self.partition:
                # An opaque freestanding cabinet. Its far face is invisible at the origin.
                low,high = np.array([.34,.12,-.12]),np.array([.58,.78,.60])
                a,b = (low-origin)/dirs, (high-origin)/dirs
                entry,leave = np.minimum(a,b).max(axis=1),np.maximum(a,b).min(axis=1)
                depth=np.where((entry>0)&(entry<leave),np.minimum(entry,depth),depth)
            if self.lost_after_step and self.walked:
                depth=np.where(dirs[:,2]<-.01,-.12/dirs[:,2],9.)
            if self.drop and self.commands:
                depth=np.where((dirs[:,2]<0)&(depth*dirs[:,2]<-.10),9.,depth)
            mm=np.round(depth*1000).astype(int)
        r=dict(us=tick,seq=tick,src=SOURCE,boot=self.boot,age=.02,d=mm.tolist(),status=[5]*64,t=self.t)
        return imu,r,status


class FiniteActionFeedback:
    """Provider feedback with virtual time; no actuator or model simulation."""
    def __init__(self, *, bank_names=(), duration=25., carpet=True, fault=None):
        self.t, self.started = 100., None
        self.bank_names = list(bank_names)
        self.duration, self.carpet, self.fault = duration, carpet, fault
        self.commands = []
        self.mode = self.name = None

    def monotonic(self):
        return self.t

    async def sleep(self, duration):
        self.t += duration

    async def command(self, mode, name):
        self.commands.append((mode, name))
        self.mode, self.name, self.started = mode, name, self.t
        return dict(delivery="queued", session="test", sequence=1)

    async def read(self):
        self.t += .1
        elapsed = self.t-self.started if self.started is not None else None
        active = elapsed is not None and elapsed < self.duration
        m = dict(session="test", state=0, action="stand", control_source="socket",
                 actuator_ready=True, timed_gaits=True, carpet_gait_v2=self.carpet,
                 motion_bank_v1=123, motion_names=self.bank_names.copy(),
                 completed_walk_cycles=0, last_acknowledged_sequence=0)
        if elapsed is not None:
            m["last_acknowledged_sequence"] = 1
            if self.mode == "named":
                m.update(state=2 if active else 0, action="custom")
                if active:
                    m["motion_name"] = self.name
            elif self.mode == "routine":
                frames = {**survey.ROUTINES, **survey.STOCK_GAITS}[self.name]
                # Intermediate factory frames also report Idle; their ACK and
                # provider routine state must prevent premature completion.
                ack = min(len(frames), 1+int(elapsed/self.duration*len(frames)))
                m.update(action="custom", last_acknowledged_sequence=ack)
                if active:
                    m["routine"] = dict(name=self.name, step=ack, total=len(frames))
            else:
                m.update(state=1 if active else 0, action=self.name if active else "stand",
                         completed_walk_cycles=int(not active))
                if active:
                    m["gait_profile"] = ("carpet" if self.mode == "carpet_gait" else
                                         "learned" if self.name in self.bank_names else "factory")
                    if m["gait_profile"] == "learned":
                        m["motion_name"] = self.name
            if self.fault and elapsed >= .4:
                m.update(self.fault)
        state = dict(robot_id="spider", command_route_ready=True,
                     capture_age_upper_s=.02, motion=m)
        sample = dict(boot="boot", us=int(self.t*1e6))
        return sample.copy(), sample.copy(), state


class FiniteActionTest(unittest.TestCase):
    def run_action(self, hw, mode="routine", action="fighting", error=None):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(survey, "time", hw), \
                patch.object(survey, "asyncio", SimpleNamespace(sleep=hw.sleep)):
            raw = StringIO()
            cap = survey.Capture(hw, Path(directory), raw)
            cap.session, cap.previous_sequence = "test", 0
            if error:
                with self.assertRaisesRegex(ValueError, error):
                    asyncio.run(cap.action(mode, action))
            else:
                asyncio.run(cap.action(mode, action))
        return cap, [json.loads(line) for line in raw.getvalue().splitlines()]

    def test_long_learned_routine_finishes_on_its_single_ack(self):
        for duration in (25., 30.):
            with self.subTest(duration=duration):
                hw = FiniteActionFeedback(bank_names=["fighting"], duration=duration)
                cap, rows = self.run_action(hw)
                self.assertEqual(hw.commands, [("named", "fighting")])
                self.assertIsNone(cap.sequence)
                self.assertEqual(cap.previous_sequence, 1)
                completion = [value for kind, value in rows if kind == "action_complete"]
                self.assertEqual(len(completion), 1)
                self.assertEqual(completion[0]["mode"], "named")
                self.assertGreaterEqual(completion[0]["elapsed_s"], duration)
                self.assertLess(completion[0]["elapsed_s"], duration+.3)

    def test_factory_routine_still_requires_every_frame_ack(self):
        for name in ("fighting", "pushup"):
            with self.subTest(name=name):
                hw = FiniteActionFeedback(duration=14.)
                cap, rows = self.run_action(hw, action=name)
                self.assertEqual(hw.commands, [("routine", name)])
                self.assertEqual(cap.previous_sequence, len(survey.ROUTINES[name]))
                self.assertIsNone(cap.sequence)
                completion = [value for kind, value in rows if kind == "action_complete"]
                self.assertGreaterEqual(completion[0]["elapsed_s"], 14.)

    def test_wave_resolves_to_the_learned_hello_program(self):
        hw = FiniteActionFeedback(bank_names=["hello"], duration=1.)
        cap, rows = self.run_action(hw, action="wave")
        self.assertEqual(hw.commands, [("named", "hello")])
        self.assertEqual(cap.previous_sequence, 1)

    def test_learned_busy_state_is_not_completion_and_timeout_stays_unfinished(self):
        hw = FiniteActionFeedback(bank_names=["fighting"], duration=100.)
        cap, rows = self.run_action(hw, error="did not acknowledge the complete finite action")
        self.assertGreaterEqual(hw.t-hw.started, survey.NAMED_PROGRAM_LIMIT_S+survey.ACTUATOR_IDLE_S)
        self.assertLess(hw.t-hw.started, survey.NAMED_PROGRAM_LIMIT_S+survey.ACTUATOR_IDLE_S+.3)
        self.assertEqual(cap.sequence, 1)
        self.assertEqual(cap.previous_sequence, 0)
        self.assertFalse(any(kind == "action_complete" for kind, _ in rows))
        self.assertEqual(hw.commands, [("named", "fighting")])

    def test_named_failure_preserves_unfinished_ownership_for_caller_cleanup(self):
        cases = ((dict(state=0, action="stand"), "interrupted or replaced"),
                 (dict(state=3, action="stand"), "interrupted or replaced"),
                 (dict(motion_name="hello"), "interrupted or replaced"),
                 (dict(motion_bank_v1=124), "bank changed"),
                 (dict(motion_names=[]), "bank changed"),
                 (dict(session="replacement"), "ownership changed"),
                 (dict(control_source="infrared"), "ownership changed"),
                 (dict(actuator_ready=False), "fresh ESP8266 actuator feedback"),
                 (dict(last_acknowledged_sequence=2), "ownership changed"))
        for fault, message in cases:
            with self.subTest(fault=fault):
                hw = FiniteActionFeedback(bank_names=["fighting"], fault=fault)
                cap, rows = self.run_action(hw, error=message)
                self.assertEqual(cap.sequence, 1)
                self.assertEqual(cap.previous_sequence, 0)
                self.assertFalse(any(kind == "action_complete" for kind, _ in rows))
                self.assertLess(hw.t-hw.started, 1.)

    def test_factory_same_ack_return_to_stand_does_not_count_as_completion(self):
        hw = FiniteActionFeedback(fault=dict(state=0, action="stand", routine=None,
                                  last_acknowledged_sequence=len(survey.ROUTINES["fighting"])))
        cap, rows = self.run_action(hw, error="factory routine was interrupted or replaced")
        self.assertEqual(cap.sequence, 1)
        self.assertFalse(any(kind == "action_complete" for kind, _ in rows))

    def test_gait_priority_is_installed_then_carpet_then_factory(self):
        for names, carpet, expected in ((["forward"], True, "gait"),
                                        (["turn_left"], True, "carpet_gait"),
                                        ([], True, "carpet_gait"), ([], False, "gait")):
            with self.subTest(names=names, carpet=carpet):
                hw = FiniteActionFeedback(bank_names=names, duration=4.8, carpet=carpet)
                cap, rows = self.run_action(hw, mode="gait", action="forward")
                self.assertEqual(hw.commands, [(expected, "forward")])
                self.assertIsNone(cap.sequence)
                completion = [value for kind, value in rows if kind == "action_complete"]
                self.assertEqual(completion[0]["completed_walk_cycles"], 1)

    def test_learned_gait_requires_unchanged_bank_profile_and_completed_cycle(self):
        for fault, message in ((dict(gait_profile="factory"), "learned gait was replaced"),
                               (dict(motion_bank_v1=124), "bank changed"),
                               (dict(state=0, action="stand", completed_walk_cycles=0),
                                "without a completed gait cycle")):
            with self.subTest(fault=fault):
                hw = FiniteActionFeedback(bank_names=["forward"], fault=fault)
                cap, rows = self.run_action(hw, mode="gait", action="forward", error=message)
                self.assertEqual(hw.commands, [("gait", "forward")])
                self.assertEqual(cap.sequence, 1)
                self.assertFalse(any(kind == "action_complete" for kind, _ in rows))

    def test_learned_gait_allows_bounded_return_and_observation_after_six_seconds(self):
        hw = FiniteActionFeedback(bank_names=["forward"], duration=6.8)
        cap, rows = self.run_action(hw, mode="gait", action="forward")
        completion = [value for kind, value in rows if kind == "action_complete"]
        self.assertGreaterEqual(completion[0]["elapsed_s"], 6.8)
        self.assertEqual(completion[0]["completed_walk_cycles"], 1)
        self.assertIsNone(cap.sequence)
        hw = FiniteActionFeedback(bank_names=["forward"], duration=100.)
        cap, rows = self.run_action(hw, mode="gait", action="forward",
                                   error="did not acknowledge the complete finite action")
        bound = survey.LEARNED_GAIT_LIMIT_S+survey.COMPILED_STAND_DURATION_S+survey.ACTUATOR_IDLE_S
        self.assertGreaterEqual(hw.t-hw.started, bound)
        self.assertLess(hw.t-hw.started, bound+.3)
        self.assertEqual(cap.sequence, 1)
        self.assertFalse(any(kind == "action_complete" for kind, _ in rows))


class SurveyTest(unittest.TestCase):
    def test_native_station_pairs_keep_clock_reference_and_reject_movement(self):
        epoch=["test-c3","boot",0]
        robot=dict(src=SOURCE,boot="boot")
        q=dict(robot,epoch=epoch+["survey-relative","one"],age_ms=25,native_q=[1,0,0,0],gyro=[0,0,0],us=100000)
        r=dict(robot,us=105000,age=.04)
        rows=[("q",q),("r",r),("r",r)]
        self.assertEqual(len(list(stationary_native(rows,epoch))),1)
        for change in (dict(gyro=[0,1,0]),dict(epoch=epoch+["unknown"]),dict(age_ms=800),dict(boot="new")):
            self.assertFalse(list(stationary_native([("q",dict(q,**change)),("r",r)],epoch)))
        late=("q",dict(q,us=q["us"]+400000))
        self.assertFalse(list(stationary_native([*rows,late],epoch)))

    def test_only_partition_a_completed_forward_interval(self):
        move=("motion",dict(action="forward",after_us=9))
        end=("action_complete",dict(action="forward"))
        self.assertEqual(first_forward([move,("q",dict(us=30)),end]),(9,30))
        for rows in ([move],[end],[move,move]):
            with self.assertRaises(ValueError):
                first_forward(rows)

    def test_station_checkpoint_accepts_only_an_idle_same_boot_reconnect(self):
        saved = dict(session="previous", actuator_boot=12, completed_walk_cycles=5, last_acknowledged_sequence=41)
        current = dict(saved, session="reconnected", last_acknowledged_sequence=0)
        idle = dict(state=0, routine=None, action="stand", last_accepted_sequence=0, control_source="socket")
        self.assertTrue(station_checkpoint_matches(idle, saved, current))
        self.assertTrue(station_checkpoint_matches(idle, saved, saved))
        for change in (dict(actuator_boot=13), dict(completed_walk_cycles=6), dict(last_acknowledged_sequence=1)):
            self.assertFalse(station_checkpoint_matches(idle, saved, dict(current, **change)))
        for change in (dict(last_accepted_sequence=1), dict(state=1), dict(routine="fighting"), dict(control_source="infrared")):
            self.assertFalse(station_checkpoint_matches(dict(idle, **change), saved, current))

    def test_station_recovery_inherits_connected_or_legacy_room_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            source = state / survey.SURVEYS / "prior"
            source.mkdir(parents=True)
            target = source.with_name("recovery")
            target.mkdir()
            mission = dict(source_survey=source.name, origin_witness=source.name, support_scan="support")
            for metadata, expected in (({"scope": "connected"}, "connected"), ({}, "room")):
                (source / "status.json").write_text(json.dumps(metadata))
                result = asyncio.run(continue_walk(state, target, mission))
                self.assertEqual(result["scope"], expected)
                self.assertEqual(result["state"], "unavailable")

    def test_station_recovery_extends_a_recorded_supplementary_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            root = state / survey.SURVEYS
            source = root / "prior"
            previous = source / "first-look"
            previous.mkdir(parents=True)
            (previous / "status.json").write_text(json.dumps(dict(state="recorded", forward_commands=0)))
            (source / "status.json").write_text(json.dumps(dict(scope="connected")))
            (source / "zero.json").write_text(json.dumps(dict(height_m=.15)))
            target = root / "recovery"
            target.mkdir()
            mission = dict(source_survey=source.name, origin_witness=source.name, support_scan="second-look",
                           continue_support=previous.name)
            mount = {"R_imu_optical": BASE.tolist()}
            with patch.object(survey, "load_mount", return_value=mount), \
                 patch("spider_station_recovery.witness_reference", return_value={}), \
                 patch("spider_station_recovery.capture_support") as capture, \
                 patch("spider_station_recovery.recover_station", side_effect=ValueError("stop fixture")) as recover:
                result = asyncio.run(continue_walk(state, target, mission))
            self.assertEqual(result["reason"], "stop fixture")
            capture.assert_awaited_once_with(state, source, source/"second-look", {}, target, previous_support=previous)
            recover.assert_called_once_with(root, source.name, source.name,
                                           [previous/"raw.jsonl", source/"second-look"/"raw.jsonl"], mount)

    def run_room(self, state, **conditions):
        hw=Room(state,**conditions)
        root=state/survey.SURVEYS
        root.mkdir(parents=True)
        run=root/"test-run"
        run.mkdir()
        (root/"mount.json").write_text(json.dumps(dict(receiver=SOURCE, fit=dict(R_imu_optical=BASE.tolist()))))
        with patch.object(survey,"Hardware",return_value=hw), patch.object(survey,"time",hw), \
                patch.object(survey,"asyncio",SimpleNamespace(sleep=hw.sleep)):
            result=asyncio.run(survey.live(state,run))
        return result,hw

    def test_complete_room(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            result,hw=self.run_room(state, partition=True)
            self.assertEqual(result["state"],"complete",result)
            self.assertGreaterEqual(abs(result["measured_turn_deg"]),360)
            self.assertEqual(result["pitched_sectors"],12)
            self.assertGreater(result["furthest_from_zero_m"], .75)
            self.assertGreater(result["surveyed_viewpoints"], 2)
            self.assertEqual(result["frontier_cells"], 0)
            path=json.loads((state/survey.SURVEYS/"test-run/trajectory.json").read_text())["positions"][1:]
            self.assertEqual(len(path), len(hw.truth))
            np.testing.assert_allclose([v["xy_m"] for v in path], hw.truth, atol=.045)
            self.assertTrue(all(v["observable_xy"]==2 for v in path))
            points=np.loadtxt(state/survey.SURVEYS/"test-run/room.ply",skiprows=8)
            hidden=(abs(points[:,0]-.58)<.025)&(points[:,1]>.20)&(points[:,1]<.68)&(points[:,2]>.05)&(points[:,2]<.45)
            self.assertGreater(hidden.sum(), 2)
            self.assertTrue((state/survey.SURVEYS/"test-run/room.ply").is_file())
            world=RangeWorld(state/"range.sqlite3",survey.WORLD)
            try:
                self.assertEqual(world.revision,result["revision"])
                self.assertGreater(world.occupancy(limit=1)["cell_count"],100)
                self.assertEqual(world.links(world.revision)["spider","test-run"]["zero_id"],"test-run")
            finally:
                world.close()

            # Reopen the native range world after a reboot. The physical starting
            # pose and new IMU yaw reference are independent of the first survey.
            root=state/survey.SURVEYS
            (state/"config.json").write_text(json.dumps(dict(mapping=hw.mapping)))
            target=np.array([.91,.48])
            goal=np.eye(4)
            goal[:2,3]=target
            world=RangeWorld(state/"range.sqlite3",survey.WORLD)
            try:
                world.save_place(dict(id="east-of-cabinet",world_id=survey.WORLD,
                    T_world_pose=goal.tolist(),robot_classes=["lafvin-spider"],
                    tolerance=dict(distance_m=.15,yaw_rad=float(np.deg2rad(15)))))
                revision=world.revision
            finally:
                world.close()
            nav_hw=Room(state,partition=True)
            nav_hw.xy=np.array([-.75,.70])
            nav_hw.heading=124.
            nav_hw.boot, nav_hw.imu_bias="new-boot",-71.
            route=root/"cabinet-trip"
            route.mkdir()
            mission=dict(operation="navigate",place="east-of-cabinet",survey=None,from_mark=False)
            with patch.object(survey,"Hardware",return_value=nav_hw), patch.object(survey,"time",nav_hw), \
                    patch.object(survey,"asyncio",SimpleNamespace(sleep=nav_hw.sleep)):
                trip=asyncio.run(survey.live(state,route,mission))
            self.assertEqual(trip["state"],"arrived",trip)
            np.testing.assert_allclose(trip["localized_start_xy_m"],[-.75,.70],atol=.04)
            self.assertLess(np.linalg.norm(nav_hw.xy-target),trip["arrival_tolerance_m"])
            np.testing.assert_allclose(trip["arrival_xy_m"],nav_hw.xy,atol=.04)
            self.assertLess(abs((nav_hw.heading+180)%360-180),15)
            self.assertGreater(trip["travel_m"],np.linalg.norm(target-[-.75,.70])+.2)
            self.assertTrue(all(not (.34<x<.58 and .12<y<.78) for x,y in nav_hw.truth))
            self.assertEqual(trip["source_revision"],result["revision"])
            self.assertEqual(trip["source_survey"],"test-run")
            replay=survey.replay(route/"raw.jsonl",state/"nav-replay",survey.load_mount(root),state)
            np.testing.assert_allclose(replay["last_localized_xy_m"],trip["arrival_xy_m"],atol=.003)
            world=RangeWorld(state/"range.sqlite3",survey.WORLD)
            try:
                self.assertEqual(world.revision,revision)
            finally:
                world.close()

    def test_symmetric_room_cannot_fix_an_unknown_heading(self):
        # Opposite viewpoints in a featureless rectangular enclosure generate the same panorama.
        patches={}
        for orientation,extent,span in ((0,1.20,1.50),(1,1.50,1.20)):
            for side in (-1,1):
                for along in np.arange(-span,span,.12):
                    pt=np.zeros(3)
                    pt[orientation],pt[1-orientation],pt[2]=side*extent,along,.32
                    n=np.zeros(3)
                    n[orientation]=side
                    patches[len(patches)]=(pt,n)
        pts,normals=np.array(list(patches.values())).transpose(1,0,2)
        origin=np.array([.32,.16,0.])
        view=View({},None,None,.12,normals,pts-origin)
        room=SimpleNamespace(patches=patches,floor={(x,y) for x in range(-6,7) for y in range(-8,9)})
        with self.assertRaisesRegex(ValueError,"ambiguous"):
            locate_in_saved_room([view],room,False,False)
        xy,heading,_=locate_in_saved_room([view],room,True,False)
        np.testing.assert_allclose(xy,origin[:2],atol=.025)
        self.assertLess(abs(heading),1)

    def test_doorway_threshold_requires_extended_tall_walls_on_both_sides(self):
        patches = {}
        for side in (-1,1):
            for x in range(3,9):
                for height in (.30, .95):
                    patches[side,x,height] = ([side*x*CELL, 1.6, height], [0., 1., 0.])
        self.assertIn((0,10),doorway_cells(patches))
        for scope, boundary in (("room",True),("connected",False)):
            planner=RoomExplorer(scope)
            planner.open.add((0,10))
            planner.survey_viewpoint(np.zeros(2),patches)
            self.assertEqual((0,10) in planner.thresholds,boundary)
        self.assertFalse(doorway_cells({k:v for k,v in patches.items() if k[-1]<.8}))
        self.assertFalse(doorway_cells({k:v for k,v in patches.items() if k[0]==1}))

    def test_slip_and_raw_replay(self):
        # Same finite gait replies yield a short first travel and a stalled second gait.
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            result,hw=self.run_room(state, stride=.075, second_stride=0.)
            self.assertEqual(result["state"],"partial",result)
            self.assertIn("without measurable translation",result["reason"])
            self.assertEqual(hw.commands.count(("gait","forward")),2)
            self.assertEqual(result["confirmed_steps"],1)
            self.assertAlmostEqual(result["travel_m"],.075,delta=.015)
            output=state/"replay"
            replay=survey.replay(state/survey.SURVEYS/"test-run/raw.jsonl",output,survey.load_mount(state/survey.SURVEYS))
            self.assertEqual(replay["confirmed_steps"],1)
            np.testing.assert_allclose(replay["last_localized_xy_m"],hw.truth[0],atol=.015)
            self.assertEqual(replay["returns"],result["returns"])

    def test_floor_only_after_moving_cannot_contaminate_world(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            result,hw=self.run_room(state,lost_after_step=True)
            self.assertEqual(result["state"],"partial",result)
            self.assertIn("two horizontal directions",result["reason"])
            self.assertEqual((len(hw.truth),result["confirmed_steps"]),(1,0))
            world=RangeWorld(state/"range.sqlite3",survey.WORLD)
            try:
                with (state/survey.SURVEYS/"test-run/raw.jsonl").open() as stream:
                    motions=[v for tag,v in map(json.loads,stream) if tag=="motion"]
                frames=world.frames(world.revision,"spider","test-run").values()
                self.assertLessEqual(max(f["capture_us"] for f in frames),motions[0]["after_us"])
            finally:
                world.close()

    def test_missing_floor_support_prevents_a_forward_gait(self):
        with tempfile.TemporaryDirectory() as tmp:
            r,hw=self.run_room(Path(tmp),drop=True)
            self.assertEqual(r["state"],"partial")
            self.assertNotIn(("gait","forward"),hw.commands)

    def test_uncalibrated_magnetic_heading_uses_verified_relative_motion(self):
        def snapshot(tick, yaw_deg, rate, acceleration=(0.,0.,9.81)):
            q=Rotation.from_euler("z",yaw_deg,degrees=True).as_quat()[[3,0,1,2]].tolist()
            def vec(values):
                return dict(zip("xyz", values), valid=True,observed_monotonic_us=tick)
            bno=dict(ready=True,valid=True,gyro_rads=vec([0.,0.,rate]),accel_ms2=vec(acceleration))
            return dict(snapshot=dict(receiver_id=SOURCE,boot_id="b",fresh=True,
                telemetry=dict(bno085=bno),sensors=dict(attitude=dict(valid=True,effective_age_ms=40,
                data=dict(accuracy=0,observed_monotonic_us=tick,quaternion_wxyz=q,reference_epoch=[SOURCE,"b",0])))))
        source=survey.SurveyAttitude()
        self.assertIsNone(source.read(snapshot(100000,30,0.,acceleration=(0.,0.,0.))))
        first=source.read(snapshot(200000,30,0.))
        mag_jump=source.read(snapshot(400000,140,0.))
        np.testing.assert_allclose(first["q"],mag_jump["q"])
        self.assertEqual(mag_jump["accuracy"],0)
        rotating=source.read(snapshot(600000,146,np.deg2rad(60)))
        self.assertAlmostEqual(np.degrees(survey.rotation(rotating).magnitude()),6.,places=3)
        lidar=dict(boot="b",us=600000,src=SOURCE,age=.03)
        self.assertEqual(len(list(paired([lidar],[rotating]))),1)
        invalid=snapshot(800000,153,0.)
        invalid["snapshot"]["telemetry"]["bno085"]["gyro_rads"]["valid"]=False
        self.assertIsNone(source.read(invalid))
        foreign=snapshot(800000,153,0.)
        foreign["snapshot"]["boot_id"]="other"
        with self.assertRaisesRegex(ValueError,"reference changed"):
            source.read(foreign)

    def test_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            r,hw=self.run_room(Path(tmp),offline=True)
            self.assertEqual((r["state"],hw.commands),("unavailable",[]))

    def test_epoch_change_stops_after_first_intent(self):
        with tempfile.TemporaryDirectory() as tmp:
            r,hw=self.run_room(Path(tmp),change_epoch=True)
            self.assertEqual(r["state"],"partial")
            self.assertIn("reference changed",r["reason"])
            self.assertNotIn(("gait","turn_left"),hw.commands)

    def test_uncommanded_reorientation_in_same_boot_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            r,hw=self.run_room(Path(tmp),carry=True)
            self.assertEqual(r["state"],"partial")
            self.assertIn("attitude jumped",r["reason"])
            self.assertNotIn(("gait","turn_left"),hw.commands)

    def test_turn_without_rotation_is_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            r,hw=self.run_room(Path(tmp),no_turn=True)
            self.assertEqual(r["state"],"partial")
            self.assertIn("stalled",r["reason"])
            self.assertEqual(hw.commands.count(("gait","turn_left")),3)

    def test_carpet_actuator_uses_high_lift_and_tries_measured_forward(self):
        with tempfile.TemporaryDirectory() as tmp:
            r,hw=self.run_room(Path(tmp),carpet=True,no_turn=True)
            self.assertIn(("carpet_gait","turn_right"),hw.commands)
            self.assertIn(("carpet_gait","forward"),hw.commands)
            self.assertNotIn("gait",[mode for mode,_ in hw.commands])
            self.assertEqual(r["state"],"partial")

    def test_continuation_keeps_heading_and_rejects_changed_scan(self):
        ident = dict(session="test",completed_walk_cycles=3,last_acknowledged_sequence=9,
                     joints=dict(actuator_boot=45))
        q = Rotation.from_euler("z",17,degrees=True)
        d = dict(d=[500]*64,status=[5]*64,us=1000)
        prior = [(d,dict(gyro=[0,0,0]),q)]
        now = [(dict(d,us=2000),{},Rotation.identity())]
        zero = dict(boot="b",epoch=["native","survey-relative","new"],q_xyzw=[0,0,0,1])
        with tempfile.TemporaryDirectory() as tmp, patch.object(survey,"records",return_value=prior):
            p=Path(tmp)
            for name,value in [("zero",dict(zero,epoch=["native","survey-relative","old"])),
                ("status",dict(state="partial",phase="scanning_viewpoint",forward_commands=0)),
                ("settled-actuator",survey.motion_receipt(ident))]:
                (p/(name+".json")).write_text(json.dumps(value))
            self.assertAlmostEqual(survey.continued_heading(p,zero,now,ident)["initial_heading_deg"],17)
            now[0][0]["d"]=[800]*64
            with self.assertRaisesRegex(ValueError,"fingerprint"):
                survey.continued_heading(p,zero,now,ident)

    def test_capture_time_and_boot_fences(self):
        r=dict(src=SOURCE,boot="a",age=.1,us=200000)
        q=dict(src=SOURCE,boot="a",age_ms=50,us=195000,q=[1,0,0,0],gyro=[0,0,0],accuracy=1,epoch=["a"])
        self.assertEqual(len(list(paired([r,r],[q]))),1)
        for invalid in (dict(q,boot="b"),dict(q,us=2000),dict(q,accuracy=0),dict(q,age_ms=1200)):
            self.assertFalse(list(paired([r],[invalid])))
        self.assertFalse(list(paired([r],[q,dict(q,us=220000,epoch=["b"])])))

    def test_stationary_floor_cannot_calibrate_two_sensors(self):
        self.assertIsNone(fit_mount([(UP,UP)]*60))


if __name__=="__main__":
    unittest.main()
