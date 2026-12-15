import math
import unittest

import numpy as np

from mission_metrics import evaluate_shared


def pose(x=0., y=0., yaw=0., height=.1):
    a = math.radians(yaw)
    T = np.eye(4)
    T[:2, :2] = [[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]
    T[:3, 3] = [x, y, height]
    return T


def gauge(body):
    T = body.copy()
    T[2, 3] = 0.
    return T


def wall(x, ymin=0., ymax=2., zmin=0., zmax=2., count=8):
    vertices = np.array([[x, y, z] for y in np.linspace(ymin, ymax, count+1)
                         for z in np.linspace(zmin, zmax, count+1)])
    faces = []
    for i in range(count):
        for j in range(count):
            k = i*(count+1)+j
            faces.extend(((k, k+1, k+count+1), (k+1, k+count+2, k+count+1)))
    return vertices, np.asarray(faces)


def mesh_of(parts):
    vertices, faces, ownership = [], [], []
    offset = 0
    for name, points, triangles in parts:
        vertices.extend(points.tolist())
        faces.extend((triangles+offset).tolist())
        ownership.extend([[name] for _ in triangles])
        offset += len(points)
    return dict(vertices=vertices, faces=faces, face_sources=ownership,
                sources=sorted({name for name, _, _ in parts}), watertight=False)


class SharedMissionMetricsTests(unittest.TestCase):
    def test_exact_wall_has_analytic_area_coverage_without_filling_room(self):
        p, f = wall(0.)
        result = evaluate_shared(dict(size_m=[2., 2., 2.], boxes=[]), mesh_of([("rover", p, f)]),
            {"rover": np.eye(4)}, {"rover": pose(height=.19)}, include_reference=True, max_reference_points=7)
        self.assertAlmostEqual(result["reference_area_m2"], 24.)
        self.assertAlmostEqual(result["supported_area_m2"], 4.)
        self.assertAlmostEqual(result["coverage_fraction"], 1/6)
        self.assertAlmostEqual(result["vertex_surface_rmse_m"], 0., places=12)
        self.assertAlmostEqual(result["triangle_surface_rmse_m"], 0., places=12)
        self.assertFalse(result["two_robot_registration_qualified"])
        self.assertFalse(result["watertight"])
        self.assertLessEqual(len(result["reference_points"]), 7)

    def test_reference_removes_buried_bottoms_and_overlapping_obstacle_faces(self):
        # Union is a1.5 x1 x1 block on the floor: remove1.5m² floor,
        # add1.5m² top and5m² exposed sides; original room area52m².
        scene = dict(size_m=[4., 3., 2.], boxes=[[1., 1., 0., 2., 2., 1.],
                     [1.5, 1., 0., 2.5, 2., 1.], [1., 1., 0., 2., 2., 1.]])
        result = evaluate_shared(scene, {}, {}, {"rover": pose()})
        self.assertAlmostEqual(result["reference_area_m2"], 57.)
        self.assertAlmostEqual(result["by_category"]["floor"]["reference_area_m2"], 10.5)
        self.assertAlmostEqual(result["by_category"]["obstacles"]["reference_area_m2"], 6.5)
        self.assertEqual(result["coverage_fraction"], 0.)
        self.assertIsNone(result["vertex_surface_rmse_m"])

    def test_wrong_spider_registration_worsens_shared_error_without_native_refit(self):
        scene = dict(size_m=[4., 3., 2.], boxes=[])
        initial = {"rover": pose(.6, .8, 90., .16), "spider": pose(2., 1.6, -25., .09)}
        rover_gauge, spider_gauge = gauge(initial["rover"]), gauge(initial["spider"])
        expected = np.linalg.inv(rover_gauge)@spider_gauge
        rp, faces = wall(0., .2, 2.8, .2, 1.8)
        sp, _ = wall(4., .2, 2.8, .2, 1.8)
        native_rover = (rp-rover_gauge[:3, 3])@rover_gauge[:3, :3]
        native_spider = (sp-spider_gauge[:3, 3])@spider_gauge[:3, :3]
        # Both native reconstructions remain perfect in their own initial gauge.
        np.testing.assert_allclose(native_spider@spider_gauge[:3, :3].T+spider_gauge[:3, 3], sp)
        placed = native_spider@expected[:3, :3].T+expected[:3, 3]
        correct = evaluate_shared(scene, mesh_of([("rover", native_rover, faces), ("spider", placed, faces)]),
            {"rover": np.eye(4), "spider": expected}, initial)
        wrong = expected.copy()
        wrong[:3, 3] += rover_gauge[:3, :3].T@np.array([.25, 0., 0.])
        misplaced = native_spider@wrong[:3, :3].T+wrong[:3, 3]
        bad = evaluate_shared(scene, mesh_of([("rover", native_rover, faces), ("spider", misplaced, faces)]),
            {"rover": np.eye(4), "spider": wrong}, initial)
        self.assertAlmostEqual(correct["vertex_surface_rmse_m"], 0., places=12)
        self.assertAlmostEqual(correct["triangle_surface_rmse_m"], 0., places=12)
        self.assertGreater(bad["vertex_surface_rmse_m"], .12)
        self.assertGreater(bad["triangle_surface_rmse_m"], .12)
        self.assertAlmostEqual(bad["alignment_errors"]["spider"]["translation_m"], .25)
        self.assertLess(bad["coverage_fraction"], correct["coverage_fraction"])
        self.assertEqual(bad["registered_source_ids"], ["rover", "spider"])

    def test_unqualified_source_cannot_contribute_to_shared_metrics(self):
        p, f = wall(0.)
        bad = p+np.array([.3, 0., 0.])
        result = evaluate_shared(dict(size_m=[2., 2., 2.], boxes=[]),
            mesh_of([("rover", p, f), ("spider", bad, f)]), {"rover": np.eye(4)},
            {"rover": pose(), "spider": pose()})
        self.assertEqual(result["meshed_source_ids"], ["rover"])
        self.assertFalse(result["two_robot_registration_qualified"])
        self.assertEqual(result["rejected_unqualified_or_invalid_faces"], len(f))
        self.assertAlmostEqual(result["vertex_surface_rmse_m"], 0.)

    def test_large_triangle_does_not_fill_unobserved_surface(self):
        p, f = wall(0., count=1)
        result = evaluate_shared(dict(size_m=[2., 2., 2.], boxes=[]), mesh_of([("rover", p, f)]),
            {"rover": np.eye(4)}, {"rover": pose()})
        self.assertAlmostEqual(result["vertex_surface_rmse_m"], 0.)
        self.assertEqual(result["rejected_gap_faces"], 2)
        self.assertEqual(result["coverage_fraction"], 0.)

    def test_triangle_across_a_door_gap_is_not_certified_by_its_vertices(self):
        scene = dict(size_m=[4., 4., 2.], boxes=[[1., .1, 0., 1.1, 1.5, 2.],
                                                       [1., 2., 0., 1.1, 3.9, 2.]])
        p = np.array([[1., 1.45, .5], [1., 2.05, .5], [1., 1.45, .9]])
        result = evaluate_shared(scene, mesh_of([("rover", p, np.array([[0, 1, 2]]))]),
            {"rover": np.eye(4)}, {"rover": pose()})
        self.assertAlmostEqual(result["vertex_surface_rmse_m"], 0., places=12)
        self.assertGreater(result["triangle_surface_rmse_m"], .02)
        self.assertEqual(result["rejected_gap_faces"], 1)
        self.assertEqual(result["coverage_fraction"], 0.)


if __name__ == "__main__":
    unittest.main()
