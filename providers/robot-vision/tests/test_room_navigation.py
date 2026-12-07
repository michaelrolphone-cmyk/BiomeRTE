import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from range_navigation import Navigation, cells_for_route
from range_pose_graph import PoseGraph
from range_world import RangeWorld
from test_range_mapping import Session


class RoomNavigationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.transform = np.array([[0.,-1,0,3],[1,0,0,4],[0,0,1,0],[0,0,0,1]])
        self.args = dict(session_id="a", generation=1, world_id="survey")

    def navigator(self, robot, native_id):
        world = RangeWorld(self.root / (robot+".sqlite"), native_id)
        self.addCleanup(world.close)
        room = SimpleNamespace(world_id="survey", index_path=self.root/"room-index.sqlite",
                               revision=7, resolution=.1, submap_transform=Mock(return_value=self.transform),
                               source_transform=Mock(return_value=None), source_places=Mock(return_value=[]))
        service = SimpleNamespace(robot_identity=dict(robot_id=robot,model=robot), map_id="local",
                                  robot_sessions=Session(), room_atlas=room)
        graph = PoseGraph(service, world)
        graph._activate("local")
        graph.state = dict(map_id="local", valid=True, T_submap_body=np.eye(4).tolist(),
                           observed_monotonic_s=time.monotonic())
        nav = Navigation(service, graph, {})
        self.addCleanup(nav.close)
        return nav

    def test_room_home_and_source_landmark_available_through_both_providers(self):
        spider = self.navigator("spider","local-floor")
        rover = self.navigator("rover","survey")  # The rover's two frames share a historical identifier.
        home = spider.query("robot.world.places.set_home",self.args)
        self.assertTrue(np.allclose(home["T_world_pose"],self.transform))
        carpet = dict(id="carpet-mark", world_id="survey", T_world_pose=np.eye(4).tolist())
        rover.service.room_atlas.source_places.return_value = [carpet]
        self.assertEqual(rover.query("robot.world.places.list", {})["places"],[home,carpet])
        self.assertEqual(spider.world.places(),[])
        self.assertEqual(rover.world.places(),[])
        with self.assertRaisesRegex(ValueError,"home_belongs"):
            rover.query("robot.world.places.set", dict(self.args,place=home))

        atlas = rover.service.room_atlas
        atlas.submap_transform.return_value = None
        atlas.source_transform.return_value = np.eye(4).tolist()
        rover.graph.location = Mock(return_value=dict(valid=True,map_id="local",world_id="survey",
                                                       T_world_body=np.eye(4).tolist()))
        with self.assertRaisesRegex(ValueError,"localized_home_pose_required"):
            rover.query("robot.world.places.set_home", self.args)
        self.assertEqual(rover.query("robot.world.places.list",{})["places"],[home,carpet])

    def test_shared_clearance_uses_pinned_room_evidence_and_each_body_envelope(self):
        rover = self.navigator("rover","survey")
        room = rover.service.room_atlas
        rows = [dict(index=[x,y,0],state="free",free_space_certified=True)
                for x in range(7) for y in range(7)]
        rows.append(dict(index=[5,3,0],state="occupied",free_space_certified=False))
        room.occupancy_rows = Mock(return_value=rows)
        body = dict(body_radius_m=.04,stopping_distance_m=.01,body_bottom_m=0,height_m=.08)
        safe, observed = cells_for_route(room,[.35,.35,0],body,[0,0,.7,.7],room_revision=7)
        self.assertIn((3,3),safe)
        self.assertNotIn((4,3),safe)
        self.assertIn((5,3),observed)
        bigger = dict(body,height_m=.15)
        self.assertFalse(cells_for_route(room,[.35,.35,0],bigger,[0,0,.7,.7],room_revision=7)[0])
        self.assertEqual(room.occupancy_rows.call_args.args,(7,))

    def test_navigation_uses_other_robots_room_grid_and_reports_enu_pose(self):
        nav = self.navigator("spider","floor")
        room = nav.service.room_atlas
        room.occupancy_rows = Mock(return_value=[])
        nav.service.capabilities = ["robot.motion.command"]
        nav.config.update(qualification="measured",height_m=.1,body_radius_m=.06,
                          body_bottom_m=0.,stopping_distance_m=.05,speed_upper_m_s=.2)
        nav._motion = Mock(return_value={"command_route_ready":True})
        result = nav.query("robot.navigate.to",dict(self.args,pose=self.transform.tolist(),stop_on=[]))
        nav.thread.join(2)
        status = nav.query("robot.run.status",dict(self.args,run_id=result["run_id"]))
        self.assertEqual(status["last_fault"],"insufficient_obstacle_clearance")
        self.assertEqual((status["world_id"],status["map_revision"]),("survey",7))
        self.assertTrue(np.allclose(status["pose"],self.transform))
        room.occupancy_rows.assert_called_once_with(7)
        self.assertEqual(nav._motion.call_count,1)  # Read motion status only.

    def test_return_home_reanchor_requires_the_same_registered_submap(self):
        spider = self.navigator("spider","native")
        with self.assertRaisesRegex(ValueError,"home_submap_changed"):
            spider.graph.reanchor_home(np.eye(4), submap_id="previous")
        target = np.eye(4)
        target[0,3] = .25
        spider.graph.reanchor_home(target, submap_id="local")
        self.assertTrue(np.array_equal(spider.graph.pose, target))
