"""Offline exercise of the installed survey entry point and its two device boundaries."""
import asyncio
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
from spider_room_exploration import CELL, doorway_cells

BASE = np.array([[0.,0.,1.], [-1.,0.,0.], [0.,-1.,0.]])


class Room:
    """Ray-cast a small room against each actual optical zone, using an independent pose."""
    def __init__(self, state, *, offline=False, change_epoch=False, no_turn=False, carry=False, stride=.16, partition=False, lost_after_step=False, drop=False, second_stride=None):
        self.t = 100.
        self.heading = self.pitch = 0.
        self.xy = np.zeros(2)
        self.truth = []
        self.stride, self.partition, self.lost_after_step, self.drop = stride, partition, lost_after_step, drop
        self.walked = False
        self.second_stride = second_stride
        self.start_at = 0.
        self.action = None
        self.commands = []
        self.offline, self.change_epoch, self.no_turn = offline, change_epoch, no_turn
        self.ack = self.cycles = 0
        self.carry = carry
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
                                timed_gaits=True,available_routines=["fighting"],control_source="socket",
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
            elif self.action=="gait":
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
        q=rotation.as_quat()
        tick=int(self.t*1e6)
        epoch=[SOURCE,"boot",int(self.change_epoch and bool(self.commands))]
        imu=dict(us=tick,q=q[[3,0,1,2]].tolist(),src=SOURCE,boot="boot",epoch=epoch,accuracy=2,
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
        r=dict(us=tick,seq=tick,src=SOURCE,boot="boot",age=.02,d=mm.tolist(),status=[5]*64,t=self.t)
        return imu,r,status


class SurveyTest(unittest.TestCase):
    def run_room(self, state, **conditions):
        hw=Room(state,**conditions)
        run=state/"test-run"
        run.mkdir()
        root=state/survey.SURVEYS
        root.mkdir(parents=True)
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
            path=json.loads((state/"test-run/trajectory.json").read_text())["positions"][1:]
            self.assertEqual(len(path), len(hw.truth))
            np.testing.assert_allclose([v["xy_m"] for v in path], hw.truth, atol=.045)
            self.assertTrue(all(v["observable_xy"]==2 for v in path))
            points=np.loadtxt(state/"test-run/room.ply",skiprows=8)
            hidden=(abs(points[:,0]-.58)<.025)&(points[:,1]>.20)&(points[:,1]<.68)&(points[:,2]>.05)&(points[:,2]<.45)
            self.assertGreater(hidden.sum(), 2)
            self.assertTrue((state/"test-run/room.ply").is_file())
            world=RangeWorld(state/"range.sqlite3",survey.WORLD)
            try:
                self.assertEqual(world.revision,result["revision"])
                self.assertGreater(world.occupancy(limit=1)["cell_count"],100)
                self.assertEqual(world.links(world.revision)["spider","test-run"]["zero_id"],"test-run")
            finally:
                world.close()

    def test_doorway_threshold_requires_extended_tall_walls_on_both_sides(self):
        patches = {}
        for side in (-1,1):
            for x in range(3,9):
                for height in (.30, .95):
                    patches[side,x,height] = ([side*x*CELL, 1.6, height], [0., 1., 0.])
        self.assertIn((0,10),doorway_cells(patches))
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
            replay=survey.replay(state/"test-run/raw.jsonl",output,survey.load_mount(state/survey.SURVEYS))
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
                with (state/"test-run/raw.jsonl").open() as stream:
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
