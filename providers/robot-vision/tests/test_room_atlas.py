import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from range_world import RangeWorld
from room_atlas import RoomAtlas
from vision_service import VisionService
from world_snapshot_stream import WorldSnapshotFeed, snapshot_message

I = np.eye(4).tolist()


class RoomAtlasTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.room_id = "room-A"
        self.survey = self.root/"survey.json"
        self.baseline = dict(world_id=self.room_id,schema="rover.survey.world/1",survey_revision=3,
                             units="m",axes=["east","north","up"],features=[dict(kind="wall")],
                             reference=dict(T_enu_body=I,heading_deg=90),survey={},checkpoint=dict(received_at="t"))
        self.survey.write_text(json.dumps(self.baseline))
        src = [dict(robot_id="spider",world_id="floor",registration="surveyed_start",source_survey_revision="floor-marker-v1",
                    surveyed_start=dict(range_world_id="floor",room_world_id=self.room_id,origin="floor_at_surveyed_start")),
               dict(robot_id="rover",world_id=self.room_id,registration="gimbal_surveyed_start_enu")]
        self.worlds = {}
        self.services = {}
        self.manifest = self.root/"rooms.json"
        for row in src:
            robot = row["robot_id"]
            db = self.root/(robot+".db")
            row["world_db"] = str(db)
            world = self.worlds[robot] = RangeWorld(db,row["world_id"])
            self.addCleanup(world.close)
        self.manifest.write_text(json.dumps(dict(world_id=self.room_id,survey=str(self.survey),sources=src)))
        for robot,world in self.worlds.items():
            atlas = RoomAtlas(self.manifest,robot,self.root/(robot+".db"),world.world_id)
            self.addCleanup(atlas.close)
            graph = SimpleNamespace(world=world,location=lambda:dict(valid=False))
            self.services[robot] = SimpleNamespace(room_atlas=atlas,range_graph=graph,
                robot_identity={"robot_id":robot},primary_camera_role="front",camera_mapping=False,capabilities={"robot.world.read","robot.map.obstacles"},
                map_id=robot+"-map",state_dir=self.root)

    def add(self, robot, key, *points, mid=None, anchor=False, first=False):
        world = self.worlds[robot]
        mid = mid or robot+"-map"
        frame = dict(key=key,pose=I,ends=list(points),origins=[[0,0,0] for p in points],observed_at=key+1)
        zero = dict(robot_id=robot,map_id=mid,world_id=world.world_id,T_world_submap=I,
                    survey_revision="floor-marker-v1",zero_id="start") if anchor else None
        world.put_frames(robot,mid,[frame],anchor=zero,allow_first_origin=first)
        return world.revision

    def read(self,robot,inputs=None,operation="robot.world.read"):
        return VisionService._query_core(self.services[robot],operation,inputs or {})

    def test_additional_local_room_selected_explicitly_without_replacing_survey(self):
        point = [.51, .21, .12]
        rev = self.add("rover", 0, point)
        local = self.root / "dining" / "room.json"
        local.parent.mkdir()
        sources = json.loads(self.manifest.read_bytes())["sources"]
        sources = [dict(row, registration="local_reference") for row in sources]
        local.write_text(json.dumps(dict(world_id="dining", sources=sources, local_reference=dict(
            robot_id="rover", map_id="rover-map", world_id=self.worlds["rover"].world_id, revision=rev))))
        atlas = RoomAtlas(local, "rover", self.root / "rover.db", self.worlds["rover"].world_id)
        self.addCleanup(atlas.close)
        self.services["rover"].additional_rooms = {"dining": (atlas, None)}
        primary = self.read("rover")
        self.assertEqual(primary["map"]["map_id"], self.room_id)
        self.assertEqual(primary["available_world_ids"], [self.room_id, "dining"])
        other = self.read("rover", {"world_id": "dining"})
        self.assertEqual(other["map"]["map_id"], "dining")
        self.assertEqual(other["lidar_surfaces"]["room_surface"]["points"], [point])
        self.assertNotIn("room_survey", other["map"]["metadata"])

    def test_both_robots_share_one_product_and_registration_pinned_to_original_observations(self):
        p = [.51,.21,.12]
        self.add("spider",0,p,anchor=True)
        self.add("rover",0,p,[.61,.11,.27])
        raw = self.read("rover")
        self.assertEqual((raw["map"]["map_id"],raw["map"]["metadata"]["coordinate_convention"]),("room-A","east_north_up"))
        self.assertEqual(raw["lidar_surfaces"]["room_surface"]["points"],[p])
        self.assertEqual([m["map_id"] for m in raw["unlocalized_submaps"]],["rover-map"])
        rev = raw["map"]["revision"]
        self.worlds["rover"].anchor_submap("rover","rover-map",I,3,"physical-zero")
        rover = self.read("rover")
        with patch.object(self.services["spider"].room_atlas,"_geometry",side_effect=AssertionError("recomputed")):
            spider = self.read("spider")
        self.assertEqual(rover["map"],spider["map"])
        self.assertEqual(rover["entities"],spider["entities"])
        surf = rover["lidar_surfaces"]
        self.assertEqual(surf["room_surface"]["voxel_count"],2)
        self.assertEqual([s["point_indices"] for s in surf["submaps"]],[[0,1],[0]])
        self.assertEqual(surf["preferred_local_map_ids"],{"rover":"rover-map","spider":"spider-map"})
        with ThreadPoolExecutor(2) as ex:
            results = list(ex.map(lambda s:self.read(s,{"revision":rev}),self.services))
        self.assertTrue(all(r["lidar_surfaces"]["room_surface"]["points"]==[p] for r in results))
        self.assertEqual(self.worlds["rover"].revision,2)
        self.assertEqual(self.worlds["spider"].revision,1)
        # The metadata index contains no copy of the source sensor archive.
        with self.services["rover"].room_atlas.connect() as cx:
            self.assertIsNone(cx.execute("SELECT name FROM sqlite_master WHERE name='range_frames'").fetchone())

    def test_old_source_archives_and_new_peer_updates_through_normal_entry_points(self):
        old = self.add("rover",0,[1.2,.3,.5])
        before = WorldSnapshotFeed(self.services["rover"]).version()
        self.add("spider",0,[.2,.3,.5],anchor=True)
        after = WorldSnapshotFeed(self.services["rover"]).version()
        self.assertGreater(after[1],before[1])
        world = snapshot_message(lambda op,args:self.read("rover",args,op),limit=1)
        self.assertEqual(world["data"]["cell_count"],len(world["data"]["entities"]))
        self.add("rover",1,[1.1,.6,.2])
        for robot in self.services:
            pin = self.read(robot,dict(map_id="rover-map",revision=old,world_id=self.room_id),"robot.map.obstacles")
            self.assertEqual(pin["lidar_surface"]["points"],[[1.2,.3,.5]])
        with self.assertRaises(ValueError):
            self.read("rover",dict(map_id="rover-map",world_id="wrong"),"robot.map.obstacles")

    def test_survey_changes_revoke_mismatched_gimbal_alignment_and_preserve_pinned_survey(self):
        self.add("rover",0,[1,2,3])
        self.worlds["rover"].anchor_submap("rover","rover-map",I,3,"zero")
        self.add("spider",0,[11,22,33],mid="unqualified",first=True)
        orig = self.read("spider")
        self.assertEqual(orig["lidar_surfaces"]["room_surface"]["points"],[[1,2,3]])
        self.baseline["survey_revision"] = 4
        self.survey.write_text(json.dumps(self.baseline))
        current = self.read("rover")
        self.assertEqual(current["lidar_surfaces"]["room_surface"]["points"],[])
        self.assertEqual(self.read("rover",{"revision":orig["map"]["revision"]})["map"],orig["map"])

    def test_peer_alignment_is_requalified_after_the_reference_geometry_is_reprojected(self):
        import threading
        from range_pose_graph import planar
        from range_world import transform_points
        from room_relocalization import RoomRelocalizer
        from test_room_relocalization import three_surfaces
        points = three_surfaces()
        pose = planar(.7, -.42, .45)
        dst = transform_points(pose,points)
        for key, part in enumerate(np.array_split(dst,2)):
            self.add("spider",key,*part.tolist(),anchor=True)
        for key, part in enumerate(np.array_split(points,2)):
            self.add("rover",key,*part.tolist())
        service = self.services["rover"]
        atlas = service.room_atlas
        service.shared_room, service.config = atlas.shared, {}
        service.robot_definition = dict(model_id="rover-c3-gimbal-v1")
        graph = service.range_graph
        graph.robot, graph.stationary, graph.lock = "rover",None,threading.RLock()
        worker = RoomRelocalizer(service,atlas)
        worker.check()
        v = atlas.revision
        np.testing.assert_allclose(atlas.submap_transform("rover","rover-map"),pose,atol=.02)
        self.add("spider",2,[4.,4.,4.])
        np.testing.assert_allclose(atlas.submap_transform("rover","rover-map"),pose,atol=.02)
        rotation = planar(-.7,.1,-.13)
        target = self.worlds["spider"]
        saved = target.frames(target.revision,"spider","spider-map")
        target.put_frames("spider","spider-map",[dict(f,pose=rotation.tolist()) for f in saved.values()])
        self.assertIsNone(atlas.submap_transform("rover","rover-map"))
        worker.check()
        np.testing.assert_allclose(atlas.submap_transform("rover","rover-map"),rotation@pose,atol=.02)
        np.testing.assert_allclose(atlas.submap_transform("rover","rover-map",v),pose,atol=.02)

    def test_unqualified_native_ancestors_do_not_place_unrelated_submaps(self):
        self.add("rover",0,[0,0,1],mid="stray",first=True)
        self.add("rover",0,[2,0,1],mid="surveyed")
        world = self.worlds["rover"]
        world.anchor_submap("rover","surveyed",I,3,"good-zero")
        self.add("rover",0,[4,0,1],mid="derived")
        ref = world.revision
        world._write(lambda rev:world.db.execute("INSERT INTO range_links VALUES(?,?,?,?,?)",
            (self.room_id,"rover","derived",rev,json.dumps(dict(T_world_submap=I,
             method="lidar_neighbourhood_rigid_fit",reference_revision=ref)))))
        payload = self.read("spider")
        self.assertEqual(payload["lidar_surfaces"]["room_surface"]["points"],[[2,0,1]])
        self.assertEqual({m["map_id"] for m in payload["unlocalized_submaps"]},{"stray","derived"})
        self.assertIsNone(self.services["spider"].room_atlas.source_transform("rover",self.room_id))

    def test_concurrent_subscribers_share_first_build_and_reopen_existing_revision(self):
        self.add("spider",0,[.2,.1,.3],anchor=True)
        from threading import Barrier, Lock
        gate,lock,count = Barrier(2),Lock(),[]
        compute = RoomAtlas._geometry
        def build(atlas,*args):
            with lock:
                count.append(atlas.robot)
            return compute(atlas,*args)
        def read(robot):
            gate.wait()
            return self.read(robot)
        with patch.object(RoomAtlas,"_geometry",build),ThreadPoolExecutor(2) as ex:
            results = list(ex.map(read,self.services))
        self.assertEqual(len(count),1)
        self.assertEqual(results[0]["map"],results[1]["map"])
        reopened = RoomAtlas(self.manifest,"rover",self.root/"rover.db",self.room_id)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.revision,results[0]["map"]["revision"])
        with patch.object(reopened,"_geometry",side_effect=AssertionError("duplicate build")):
            self.assertTrue(reopened.occupancy_rows())

    def test_shared_room_counts_replayed_acquisitions_once_and_withholds_competing_poses(self):
        world = self.worlds["spider"]
        def insert(mid,key,points,shift=0,boot="boot-a",tick=10,head="lidar.front"):
            pose = np.eye(4)
            pose[1,3] = shift
            frame = dict(key=key,pose=pose.tolist(),origins=[[0,0,0] for _ in points],ends=points,
                         sensor=head,boot=boot,capture_us=tick,sequence=1)
            world.put_frames("spider",mid,[frame],anchor=dict(robot_id="spider",map_id=mid,
                world_id=world.world_id,T_world_submap=I,survey_revision="floor-marker-v1",zero_id=mid))
        p = [.51,.21,.11]
        insert("a",0,[p])
        insert("a-replay",0,[p,[.52,.31,.11]])
        insert("a",1,[p],tick=33)
        insert("a-replay",1,[p],tick=33,shift=.4)
        insert("a",2,[p],boot="independent-reboot")
        insert("a",3,[p],head="another-physical-head")
        result = self.read("rover")
        surface=result["lidar_surfaces"]["room_surface"]
        self.assertEqual(surface["observation_evidence"],dict(placed_frames=6,identified_exposures=4,
            repeated_exposures=2,duplicate_frames=2,withheld_conflicting_beams=0,withheld_pose_conflicts=1))
        self.assertEqual(surface["voxel_count"],2)
        hits=max(v["data"]["hits"] for v in result["entities"])
        self.assertEqual(hits,3)  # One recording + distinct head + distinct boot.
        provenance = {m["map_id"]:m["point_indices"] for m in result["lidar_surfaces"]["submaps"]}
        self.assertEqual(provenance,{"a":[0],"a-replay":[0,1]})

    def test_copied_gimbal_view_uses_measured_angles_and_keeps_independent_sweep(self):
        world = self.worlds["rover"]
        for mid,session,source,point in [("original","s1","commanded_gimbal",[.6,.6,.3]),
                ("qualified","s1","camera_pure_rotation",[.8,.1,.3]),
                ("new","s2","camera_pure_rotation",[.8,.1,.3])]:
            frame = dict(key=0,pose=I,origins=[[0,0,0]],ends=[point],zones=[43],
                parked_view=[session,"front-receiver","physical-boot",10,5],
                capture_monotonic_us=1000,angular_status=source)
            if source=="camera_pure_rotation":
                frame["camera_rotation"] = {"source":source}
            world.put_frames("rover",mid,[frame],allow_first_origin=False)
            world.anchor_submap("rover",mid,I,3,"qualified-"+mid)
        result=self.read("spider")
        surface=result["lidar_surfaces"]["room_surface"]
        self.assertEqual(surface["points"],[[.8,.1,.3]])
        self.assertEqual(max(o["data"]["hits"] for o in result["entities"]),2)
        self.assertEqual(surface["observation_evidence"],dict(placed_frames=3,identified_settled_views=2,
            repeated_settled_views=1,duplicate_frames=1,superseded_commanded_frames=1))
