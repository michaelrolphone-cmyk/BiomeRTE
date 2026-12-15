import unittest

import numpy as np

from cooperative_sweep import Coverage,CooperativeSweep,View,zone_rays
from scan_surface_mesh import ScanSurfaceMesh


class CooperativeSweepTests(unittest.TestCase):
    def setUp(self):
        self.coverage = Coverage("room","epoch")
        self.rays = zone_rays()
        self.planner = CooperativeSweep(self.coverage,{"mapping_sweep":self.rays})

    def observation(self,**changes):
        row = dict(frame_id="room",epoch="epoch",robot_id="spider",exposure_id="boot:1",
                   origin=[0,0,.1],rays=self.rays,ends=self.rays*2+[0,0,.1],valid=np.ones(64,bool))
        row.update(changes)
        return self.coverage.observe(**row)

    def test_retransmission_and_missing_ranges_cannot_invent_coverage(self):
        self.observation(valid=np.zeros(64,bool))
        self.assertEqual(len(self.coverage.surfaces),0)
        self.assertEqual(len(self.coverage.directions),0)
        self.assertGreater(len(self.coverage.attempts),0)
        result = self.observation()
        self.assertFalse(result["accepted"])
        self.assertEqual(len(self.coverage.surfaces),0)

    def test_peer_points_are_not_static_and_second_robot_shares_same_frame(self):
        self.observation(peer_mask=np.ones(64,bool))
        self.assertEqual(len(self.coverage.surfaces),0)
        self.observation(exposure_id="boot:2")
        self.observation(robot_id="rover",exposure_id="boot:1")
        self.assertGreater(self.coverage.summary()["shared_voxels"],0)
        with self.assertRaisesRegex(ValueError,"frame_or_epoch"):
            self.observation(frame_id="independent-room")

    def test_completed_view_is_outweighed_by_missing_sector(self):
        self.observation()
        views = [View("spider",str(y),(0,0,.1),y,6.) for y in (0,30)]
        plan = self.planner.choose(views,headings={"spider":0},now_s=0)
        self.assertEqual(plan["target_heading_deg"],30)
        self.assertFalse(plan["room_complete"])

    def test_body_rock_near_spatial_bin_boundary_does_not_reset_coverage(self):
        self.observation(origin=[1.244,1.1,.09])
        gain,_ = self.coverage.gain([1.2,1.1,.09],self.rays)
        self.assertLess(gain,.3)
        new,_ = self.coverage.gain([2.,1.1,.09],self.rays)
        self.assertGreater(new,.9)

    def test_unobserved_route_is_not_selected_and_budget_respected(self):
        views = [View("spider","far",(4,4,.1),0,6.,reachable=False)]
        self.assertEqual(self.planner.choose(views,headings={},now_s=0)["action"],"no_reachable_view")
        self.assertEqual(self.planner.choose([View("spider","ok",(0,0,.1),0,6.)],
                         headings={},now_s=0,budget_s=5)["action"],"no_reachable_view")

    def test_peer_revisit_is_explicit_and_loss_does_not_stop_local_mapping(self):
        views = [View("spider","peer",(0,0,.1),0,6.),View("spider","away",(0,0,.1),30,6.)]
        peer = dict(peer_id="rover",frame_id="room",epoch="epoch",position_m=[2,0,.1],
                    age_s=5,position_sigma_m=.02)
        plan = self.planner.choose(views,headings={},now_s=10,peers={"spider":peer})
        self.assertTrue(plan["peer_window"]["required"])
        self.assertTrue(plan["peer_window"]["visible"])
        lost = self.planner.choose(views,headings={},now_s=10)
        self.assertEqual(lost["action"],"scan_sector")
        self.assertEqual(lost["peer_window"]["action"],"acquire_identity")

    def test_bounded_memory_reports_eviction(self):
        small = Coverage("r","e",max_cells=5,replay_window=2)
        for i in range(3):
            small.observe(frame_id="r",epoch="e",robot_id="s",exposure_id=str(i),origin=[i,0,0],
                          rays=self.rays,ends=self.rays*2+[i,0,0],valid=np.ones(64,bool))
        self.assertLessEqual(len(small.surfaces),5)
        self.assertEqual(len(small.seen),2)
        self.assertGreater(small.evictions,0)

    def test_joint_choice_returns_both_views_and_reserves_an_observer(self):
        candidates = [View(name,str(y),pos,y,6.) for name,pos in
                      (("spider",(0,0,.1)),("rover",(1,0,.1))) for y in (0,90,180)]
        plan = self.planner.choose_pair(candidates,headings={},now_s=0)
        self.assertEqual(plan["action"],"paired_scan")
        self.assertEqual(set(plan["plans"]),{"spider","rover"})
        moving = [View(name,name,(0,0,.1),0,6.,travel_s=2) for name in ("spider","rover")]
        self.assertEqual(self.planner.choose_pair(moving,headings={},now_s=0)["action"],"wait_for_observer")


class MeshTests(unittest.TestCase):
    def test_missing_peer_and_door_edge_remain_open(self):
        mesh = ScanSurfaceMesh("room","epoch")
        p = zone_rays()*2
        z = np.full(64,2.)
        reg = dict(status="qualified",frame_id="room",epoch="epoch",source_id="spider/submap1",revision=1)
        v = np.ones(64,bool)
        mask = np.zeros(64,bool)
        mask[18] = True
        v[19] = False
        # Far side of a doorway: no triangles across its boundary.
        p[32:] *= 1.75
        z[32:] *= 1.75
        mesh.add(points=p,depths=z,valid=v,peer_mask=mask,registration=reg,exposure_id="1")
        result = mesh.export()
        self.assertTrue(result["faces"])
        points = np.asarray(result["vertices"])
        for face in result["faces"]:
            self.assertLess(np.ptp(points[face,0]),.01)
            triangle = points[face]
            self.assertLess(np.cross(triangle[1]-triangle[0],triangle[2]-triangle[0])[0],0)
        self.assertFalse(result["watertight"])
        self.assertFalse(result["changes_native_maps"])
        repeated = mesh.add(points=p,depths=z,valid=v,peer_mask=mask,registration=reg,exposure_id="1")
        self.assertTrue(repeated["duplicate"])
        with self.assertRaisesRegex(ValueError,"revision_changed"):
            mesh.add(points=p,depths=z,valid=v,peer_mask=mask,registration={**reg,"revision":2},exposure_id="2")
        with self.assertRaisesRegex(ValueError,"registered_source"):
            mesh.add(points=p,depths=z,valid=v,peer_mask=mask,registration={**reg,"status":"candidate"},exposure_id="2")


if __name__ == "__main__":
    unittest.main()
