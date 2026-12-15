import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from range_pose_graph import planar
from range_world import RangeWorld, transform_points
from room_atlas import RoomAtlas
from room_relocalization import RoomRelocalizer
from test_room_relocalization import three_surfaces


class LocalRoomTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.archives = {}
        files = []
        for robot in ["rover","spider"]:
            path = self.root / (robot + ".db")
            wid = "private-" + robot
            self.archives[robot] = RangeWorld(path,wid)
            self.addCleanup(self.archives[robot].close)
            files.append(dict(robot_id=robot,world_id=wid,world_db=str(path),registration="local_reference"))
        self.points = three_surfaces()
        self.pose = planar(1.34,-2.1,.7)
        self.pose[2,3] = .76
        self.capture("rover","reference",self.points)
        self.capture("spider","peer",transform_points(np.linalg.inv(self.pose),self.points))
        self.capture("spider","unrelated",np.random.default_rng(72).normal(size=(200,3)))
        self.manifest = self.root/"room.json"
        self.ref = dict(robot_id="rover",world_id="private-rover",map_id="reference",
                        revision=self.archives["rover"].revision)
        self.spec = dict(world_id="workshop",local_reference=self.ref,sources=files)
        self.manifest.write_text(json.dumps(self.spec))

    def capture(self,robot,mid,points):
        for k,part in enumerate(np.array_split(points,2)):
            row = dict(key=k,ends=part.tolist(),origins=np.zeros_like(part).tolist(),
                       pose=np.eye(4).tolist(),observed_at=2)
            self.archives[robot].put_frames(robot,mid,[row],allow_first_origin=True)

    def open(self,robot):
        a = RoomAtlas(self.manifest,robot,self.root/(robot+".db"),self.archives[robot].world_id)
        self.addCleanup(a.close)
        g = SimpleNamespace(world=self.archives[robot],robot=robot,stationary=None,
                            lock=threading.RLock(),location=lambda:dict(valid=False))
        return a,g

    def test_two_providers_share_root_and_measured_relative_match_without_enu_or_native_changes(self):
        a,ga = self.open("rover")
        b,gb = self.open("spider")
        old = a.read("robot.world.read",{},ga)
        self.assertEqual(old["map"]["metadata"]["coordinate_convention"],"x_forward_y_left_z_up")
        self.assertEqual(old["map"]["metadata"]["local_reference"],self.ref)
        self.assertNotIn("range_registration",old["map"]["metadata"])
        self.assertNotIn("room_survey",old["map"]["metadata"])
        v = old["map"]["revision"]
        self.assertEqual({m["map_id"] for m in old["unlocalized_submaps"]},{"unrelated","peer"})
        original = self.archives["spider"].links(self.archives["spider"].revision)
        rel = RoomRelocalizer(SimpleNamespace(range_graph=gb,robot_definition={}),b)
        rel.check()
        rel.check()
        live = a.read("robot.world.read",{},ga)
        self.assertGreater(live["map"]["revision"],v)
        self.assertEqual(live["submaps"],b.read("robot.world.read",{},gb)["submaps"])
        self.assertEqual({m["map_id"] for m in live["unlocalized_submaps"]},{"unrelated"})
        peer = next(m for m in live["submaps"] if m["map_id"]=="peer")
        self.assertEqual(peer["method"],"room_lidar_match")
        np.testing.assert_allclose(peer["T_world_submap"],self.pose,atol=.015)
        self.assertEqual(self.archives["spider"].links(self.archives["spider"].revision),original)
        self.assertEqual(old["submaps"],b.read("robot.world.read",{"revision":v},gb)["submaps"])
        self.assertIsNone(a.source_transform("spider","private-spider"))

    def test_relocated_rover_matches_its_independent_original_reference(self):
        atlas, graph = self.open("rover")
        current = ("rover", "revisit")
        original = ("rover", "reference")
        token = atlas.reference_version(current)
        self.capture(*current, transform_points(np.linalg.inv(self.pose), self.points))
        self.assertEqual(atlas.reference_version(current), token)
        self.assertEqual(atlas.reference_surface(original)[1], [])
        self.assertEqual(atlas.reference_witnesses(atlas.revision, original), [])
        rel = RoomRelocalizer(SimpleNamespace(range_graph=graph, robot_definition={}), atlas)
        rel.check()
        np.testing.assert_allclose(atlas.submap_transform(*current), self.pose, atol=.015)
        placed = atlas.read("robot.world.read", {}, graph)
        row = next(m for m in placed["submaps"] if m["map_id"] == "revisit")
        witnesses = row["registration_evidence"]["reference_sources"]
        self.assertEqual([(w["robot_id"], w["map_id"]) for w in witnesses], [original])
        self.assertEqual(atlas.reference_version(current), token)
        self.archives["rover"].put_frames(*original, [dict(key=2, pose=np.eye(4).tolist(),
            ends=[[2.4, 1.2, 1.7]], origins=[[0., 0., 0.]])])
        self.assertNotEqual(atlas.reference_version(current), token)

    def test_new_observations_grow_both_layers_and_reference_replay_invalidates_only_new_reads(self):
        atlas,graph = self.open("spider")
        rel = RoomRelocalizer(SimpleNamespace(range_graph=graph,robot_definition={}),atlas)
        rel.check()
        rel.check()
        def read(**args):
            return atlas.read("robot.world.read",args,graph)
        accepted = read()
        rev = accepted["map"]["revision"]
        count = accepted["lidar_surfaces"]["room_surface"]["voxel_count"]
        for robot,mid,point in [("rover","reference",[4.,1.,2.]),("spider","peer",[4.,3.,3.])]:
            self.archives[robot].put_frames(robot,mid,[dict(key=2,pose=np.eye(4).tolist(),
                ends=[point],origins=[[0.,0.,0.]])])
        grown = read()
        self.assertEqual(grown["lidar_surfaces"]["room_surface"]["voxel_count"],count+2)
        self.assertEqual(read(revision=rev)["lidar_surfaces"]["room_surface"],accepted["lidar_surfaces"]["room_surface"])
        old = self.archives["rover"].frames(self.archives["rover"].revision,"rover","reference")
        f = next(iter(old.values()))
        self.archives["rover"].put_frames("rover","reference",[dict(f,pose=planar(0.,.3,.2).tolist())])
        current = read()
        self.assertEqual(current["lidar_surfaces"]["room_surface"]["voxel_count"],0)
        self.assertEqual({m["map_id"] for m in current["unlocalized_submaps"]},{"peer","reference","unrelated"})
        self.assertEqual(read(revision=grown["map"]["revision"])["lidar_surfaces"],grown["lidar_surfaces"])

    def test_peer_replay_requires_replacement_fit_without_changing_room_origin(self):
        atlas,graph = self.open("spider")
        rel = RoomRelocalizer(SimpleNamespace(range_graph=graph,robot_definition={}),atlas)
        rel.check()
        rel.check()
        original = atlas.submap_transform("spider","peer")
        self.assertIsNotNone(original)
        v = atlas.revision
        new_pose = planar(-.8,.6,-.2)
        self.capture("spider","peer",transform_points(np.linalg.inv(new_pose),self.points))
        self.assertIsNone(atlas.submap_transform("spider","peer"))
        rel.check()
        np.testing.assert_allclose(atlas.submap_transform("spider","peer"),new_pose,atol=.015)
        np.testing.assert_allclose(atlas.submap_transform("spider","peer",v),original)
        np.testing.assert_array_equal(atlas.submap_transform("rover","reference"),np.eye(4))

    def test_explicit_reference_is_required_and_enrollment_and_measured_geometry_are_validated(self):
        for bad in [dict(self.ref,map_id="missing"),dict(self.ref,revision=200),dict(self.ref,world_id="workshop")]:
            self.manifest.write_text(json.dumps(dict(self.spec,local_reference=bad)))
            with self.assertRaisesRegex(ValueError,"local_reference"):
                self.open("spider")
