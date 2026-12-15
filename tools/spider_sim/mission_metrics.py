"""Evaluator-only errors and observed surface coverage for a registered mesh.

The entire produced mesh is placed with ONE fixed initial Rover gauge. Fixture
geometry never supplies a transform to a mapper or repairs an individual robot's
alignment. Coverage is area-weighted quadrature on exposed interior AABB faces;
it counts proximity to existing mesh triangles, never a filled hull.
"""
import itertools
import math

import numpy as np


def _scene(scene):
    if isinstance(scene, dict):
        size, boxes = scene["size_m"], scene.get("boxes", [])
    else:
        size, boxes = scene.size, scene.boxes
    size = np.asarray(size, float)
    if size.shape != (3,) or not np.isfinite(size).all() or np.any(size <= 0):
        raise ValueError("invalid_evaluation_room_size")
    interior, seen = [], set()
    for row in np.asarray(boxes, float).reshape((-1, 6)):
        if not np.isfinite(row).all() or np.any(row[3:] < row[:3]):
            raise ValueError("invalid_evaluation_box")
        lo, hi = np.maximum(row[:3], 0.), np.minimum(row[3:], size)
        if np.any(hi-lo <= 1e-10):
            continue  # Outside wall slabs are represented by the room faces.
        key = tuple(np.r_[lo, hi])
        if key not in seen:
            seen.add(key)
            interior.append((lo, hi))
    return size, interior


def _subtract(rect, cut):
    x0, x1, y0, y1 = rect
    a, b, c, d = max(x0, cut[0]), min(x1, cut[1]), max(y0, cut[2]), min(y1, cut[3])
    if b-a <= 1e-10 or d-c <= 1e-10:
        return [rect]
    pieces = [(x0, a, y0, y1), (b, x1, y0, y1),
              (a, b, y0, c), (a, b, d, y1)]
    return [p for p in pieces if p[1]-p[0] > 1e-10 and p[3]-p[2] > 1e-10]


def _exposed_faces(size, boxes):
    """Exact rectangular boundary of free interior, with buried faces removed."""
    candidates = []
    for axis in range(3):
        uv = [a for a in range(3) if a != axis]
        rect = (0., size[uv[0]], 0., size[uv[1]])
        for value, sign in ((0., 1.), (size[axis], -1.)):
            category = ("floor" if value == 0. else "ceiling") if axis == 2 else "walls"
            candidates.append((axis, value, sign, rect, category))
    for lo, hi in boxes:
        for axis in range(3):
            uv = [a for a in range(3) if a != axis]
            rect = (lo[uv[0]], hi[uv[0]], lo[uv[1]], hi[uv[1]])
            candidates.extend((axis, value, sign, rect, "obstacles")
                              for value, sign in ((lo[axis], -1.), (hi[axis], 1.)))
    faces = []
    for axis, value, sign, rect, category in candidates:
        probe = value+sign*1e-8
        if probe <= 0. or probe >= size[axis]:
            continue
        uv = [a for a in range(3) if a != axis]
        pieces = [rect]
        for lo, hi in boxes:
            if lo[axis] < probe < hi[axis]:
                cut = (lo[uv[0]], hi[uv[0]], lo[uv[1]], hi[uv[1]])
                pieces = [p for old in pieces for p in _subtract(old, cut)]
        # Overlapping boxes can have coincident exposed faces. Count their union.
        for previous in faces:
            if previous["axis"] == axis and abs(previous["value"]-value) < 1e-9:
                pieces = [p for old in pieces for p in _subtract(old, previous["rect"])]
        for piece in pieces:
            normal = np.zeros(3)
            normal[axis] = sign
            faces.append(dict(axis=axis, value=value, uv=uv, rect=piece,
                              normal=normal, category=category))
    return faces


def _reference(faces, spacing):
    points, normals, weights, categories = [], [], [], []
    for face in faces:
        u0, u1, v0, v1 = face["rect"]
        nu, nv = math.ceil((u1-u0)/spacing), math.ceil((v1-v0)/spacing)
        du, dv = (u1-u0)/nu, (v1-v0)/nv
        u, v = np.meshgrid(u0+(np.arange(nu)+.5)*du,
                           v0+(np.arange(nv)+.5)*dv, indexing="ij")
        p = np.zeros((nu*nv, 3))
        p[:, face["axis"]] = face["value"]
        p[:, face["uv"][0]], p[:, face["uv"][1]] = u.ravel(), v.ravel()
        points.append(p)
        normals.append(np.tile(face["normal"], (len(p), 1)))
        weights.extend([du*dv]*len(p))
        categories.extend([face["category"]]*len(p))
    return np.vstack(points), np.vstack(normals), np.asarray(weights), np.asarray(categories)


def _surface_distance(points, faces):
    """Distance to exposed rectangles, including edges; no hidden box surfaces."""
    points = np.asarray(points, float).reshape((-1, 3))
    best = np.full(len(points), np.inf)
    for face in faces:
        u0, u1, v0, v1 = face["rect"]
        u, v = points[:, face["uv"][0]], points[:, face["uv"][1]]
        du, dv = np.maximum(np.maximum(u0-u, u-u1), 0.), np.maximum(np.maximum(v0-v, v-v1), 0.)
        square = (points[:, face["axis"]]-face["value"])**2+du*du+dv*dv
        np.minimum(best, square, out=best)
    return np.sqrt(best)


def _gauge(initial):
    initial = np.asarray(initial, float)
    if initial.shape != (4, 4) or not np.isfinite(initial).all():
        raise ValueError("initial_truth_requires_4x4_body_poses")
    yaw = math.atan2(initial[1, 0], initial[0, 0])
    c, s = math.cos(yaw), math.sin(yaw)
    result = np.eye(4)
    result[:2, :2] = [[c, -s], [s, c]]
    result[:2, 3] = initial[:2, 3]
    return result  # Native floor is z=0; initial body height is not a gauge offset.


def _quadrature(n):
    # Centroids of n**2 equal-area subtriangles. Boundary samples are guarded
    # separately, rather than overweighting edges in the area-weighted RMSE.
    values = []
    for i in range(n):
        for j in range(n-i):
            values.append(((i+1/3)/n, (j+1/3)/n))
            if i+j < n-1:
                values.append(((i+2/3)/n, (j+2/3)/n))
    return np.asarray([[1-u-v, u, v] for u, v in values])


def _triangle_distance(points, tri, normal):
    a, b, c = tri
    v0, v1, v2 = b-a, c-a, points-a
    d00, d01, d11 = v0@v0, v0@v1, v1@v1
    d20, d21 = v2@v0, v2@v1
    denominator = d00*d11-d01*d01
    u, v = (d11*d20-d01*d21)/denominator, (d00*d21-d01*d20)/denominator
    inside = (u >= -1e-10) & (v >= -1e-10) & (u+v <= 1.+1e-10)
    result = np.full(len(points), np.inf)
    result[inside] = (v2[inside]@normal)**2
    for start, end in ((a, b), (b, c), (c, a)):
        edge = end-start
        t = np.clip((points-start)@edge/(edge@edge), 0., 1.)
        delta = points-(start+t[:, None]*edge)
        np.minimum(result, np.einsum("ij,ij->i", delta, delta), out=result)
    return np.sqrt(result)


def evaluate_shared(scene, mesh, qualified_transforms, initial_truth, *, spacing_m=.15,
                    tolerance_m=.075, max_edge_m=.8, include_reference=False,
                    max_reference_points=6000):
    """Evaluate the produced registered mesh without correcting its registration.

    ``qualified_transforms`` maps source IDs to actual ``T_room_native`` values.
    ``initial_truth`` contains initial 4x4 body poses and is used only here. The
    mesh is already in the atlas frame, whose reference is the Rover's native
    frame. A wrong Spider transform must remain wrong in all mesh metrics.
    """
    if min(spacing_m, tolerance_m, max_edge_m, max_reference_points) <= 0:
        raise ValueError("invalid_evaluation_resolution")
    size, boxes = _scene(scene)
    surfaces = _exposed_faces(size, boxes)
    reference, reference_normals, weights, categories = _reference(surfaces, spacing_m)
    fixed_gauge = _gauge(initial_truth["rover"])
    qualified, alignment = {}, {}
    for source, value in qualified_transforms.items():
        if value is None:
            continue
        transform = np.asarray(value, float)
        if (transform.shape != (4, 4) or not np.isfinite(transform).all()
                or not np.allclose(transform[3], [0., 0., 0., 1.])):
            raise ValueError("invalid_qualified_transform")
        qualified[str(source)] = transform
        if source in initial_truth:
            expected = np.linalg.inv(fixed_gauge)@_gauge(initial_truth[source])
            residual = np.linalg.inv(expected)@transform
            angle = math.degrees(math.atan2(residual[1, 0], residual[0, 0]))
            alignment[str(source)] = dict(translation_m=float(np.linalg.norm(transform[:3, 3]-expected[:3, 3])),
                xy_m=float(np.linalg.norm(transform[:2, 3]-expected[:2, 3])), yaw_deg=abs(angle),
                expected_T_room_native=expected.tolist(), evaluated_T_room_native=transform.tolist())
    vertices = np.asarray(mesh.get("vertices", []), float).reshape((-1, 3))
    if not np.isfinite(vertices).all():
        raise ValueError("nonfinite_shared_mesh")
    points = vertices@fixed_gauge[:3, :3].T+fixed_gauge[:3, 3]
    raw = np.asarray(mesh.get("faces", []))
    if raw.size == 0:
        raw = np.empty((0, 3), int)
    if raw.ndim != 2 or raw.shape[1] != 3 or len(raw) > 100000:
        raise ValueError("invalid_or_unbounded_mesh_faces")
    sources = set(map(str, mesh.get("sources", [])))
    attribution = mesh.get("face_sources")
    if attribution is not None and len(attribution) != len(raw):
        raise ValueError("mesh_face_provenance_length_mismatch")
    valid_faces, face_sources, rejected = [], [], 0
    for i, row in enumerate(raw):
        owners = set(map(str, attribution[i])) if attribution is not None else sources
        if (not owners or not owners <= qualified.keys() or not np.isfinite(row).all()
                or not np.equal(row, np.floor(row)).all() or np.any(row < 0) or np.any(row >= len(points))):
            rejected += 1
            continue
        valid_faces.append(np.asarray(row, int))
        face_sources.append(owners)
    indices = np.asarray(valid_faces, int).reshape((-1, 3))
    tri = points[indices]
    cross = np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0])
    area = np.linalg.norm(cross, axis=1)/2.
    nonzero = area > 1e-10
    rejected += int((~nonzero).sum())
    indices, tri, cross, area = indices[nonzero], tri[nonzero], cross[nonzero], area[nonzero]
    face_sources = [s for s, keep in zip(face_sources, nonzero) if keep]
    normals = cross/(2*area[:, None]) if len(area) else np.empty((0, 3))
    edges = np.linalg.norm(tri-np.roll(tri, 1, axis=1), axis=2)
    longest = edges.max(axis=1) if len(edges) else np.empty(0)
    used = np.unique(indices) if len(indices) else np.empty(0, int)
    vertex_error = _surface_distance(points[used], surfaces)
    face_mse, face_max = np.zeros(len(tri)), np.zeros(len(tri))
    # Bound sampling work for pathological input while still penalizing its
    # geometric error. Such long faces never contribute to coverage.
    subdivisions = np.maximum(1, np.minimum(16, np.ceil(longest/(spacing_m/2)).astype(int)))
    for n in np.unique(subdivisions):
        selected = np.flatnonzero(subdivisions == n)
        barycentric = _quadrature(int(n))
        batch = max(1, 65536//len(barycentric))
        for start in range(0, len(selected), batch):
            ids = selected[start:start+batch]
            samples = np.einsum("sk,fkj->fsj", barycentric, tri[ids])
            error = _surface_distance(samples.reshape((-1, 3)), surfaces).reshape((len(ids), -1))
            face_mse[ids], face_max[ids] = np.mean(error**2, axis=1), error.max(axis=1)
    if len(tri):
        boundary = np.concatenate((tri, (tri+np.roll(tri, 1, axis=1))/2.), axis=1)
        boundary_error = _surface_distance(boundary.reshape((-1, 3)), surfaces).reshape((len(tri), 6))
        face_max = np.maximum(face_max, boundary_error.max(axis=1))
    supported_faces = (longest <= max_edge_m+1e-9) & (face_max <= tolerance_m)
    covered = np.zeros(len(reference), bool)
    buckets = {}
    for i, key in enumerate(np.floor(reference/spacing_m).astype(int)):
        buckets.setdefault(tuple(key), []).append(i)
    for triangle, normal in zip(tri[supported_faces], normals[supported_faces]):
        lo = np.floor((triangle.min(axis=0)-tolerance_m)/spacing_m).astype(int)
        hi = np.floor((triangle.max(axis=0)+tolerance_m)/spacing_m).astype(int)
        nearby = [i for cell in itertools.product(*(range(a, b+1) for a, b in zip(lo, hi)))
                  for i in buckets.get(cell, ()) if not covered[i]]
        if not nearby:
            continue
        ids = np.asarray(nearby, int)
        ids = ids[np.abs(reference_normals[ids]@normal) >= math.cos(math.radians(35.))]
        if len(ids):
            covered[ids[_triangle_distance(reference[ids], triangle, normal) <= tolerance_m]] = True
    by_category = {}
    for name in ("floor", "ceiling", "walls", "obstacles"):
        mask = categories == name
        total, observed = float(weights[mask].sum()), float(weights[mask & covered].sum())
        by_category[name] = dict(reference_area_m2=total, supported_area_m2=observed,
                                 fraction=observed/total if total else None,
                                 reference_samples=int(mask.sum()))
    total, observed = float(weights.sum()), float(weights[covered].sum())
    meshed = sorted(set().union(*face_sources)) if face_sources else []
    result = dict(schema="qualified-shared-mesh-evaluation/1", evaluator_only=True,
        gauge="single_fixed_initial_rover_yaw_xy_floor_gauge_no_per_robot_fit",
        T_fixture_room=fixed_gauge.tolist(), registered_source_ids=sorted(qualified), meshed_source_ids=meshed,
        two_robot_registration_qualified={"rover", "spider"} <= qualified.keys(),
        evaluated_vertices=len(used), evaluated_faces=len(tri), rejected_unqualified_or_invalid_faces=rejected,
        vertex_surface_rmse_m=float(np.sqrt(np.mean(vertex_error**2))) if len(vertex_error) else None,
        vertex_surface_p95_m=float(np.quantile(vertex_error, .95)) if len(vertex_error) else None,
        triangle_surface_rmse_m=float(np.sqrt(np.sum(area*face_mse)/area.sum())) if len(area) else None,
        mesh_triangle_area_m2=float(area.sum()), coverage_eligible_faces=int(supported_faces.sum()),
        rejected_gap_faces=int((~supported_faces).sum()), reference_area_m2=total,
        supported_area_m2=observed, coverage_fraction=observed/total if total else 0.,
        reference_samples=len(reference), by_category=by_category, alignment_errors=alignment,
        reference_spacing_m=float(spacing_m), accuracy_tolerance_m=float(tolerance_m),
        coverage_max_edge_m=float(max_edge_m), watertight=False, room_complete=False,
        metric_scope="exposed interior room/obstacle surface; no claim every patch is reachable or visible from a robot's current pose",
        coverage_policy="area-weighted reference quadrature near existing qualified triangles, with normal and gap guards; missing faces stay open",
        limitations=["Sub-resolution holes and features are not certified.",
                     "Surface distance alone cannot identify a symmetric registration; alignment_errors independently expose fixture pose error.",
                     "Triangle area counts overlapping reconstructed faces; coverage unions reference samples instead."])
    if include_reference:
        stride = max(1, math.ceil(len(reference)/max_reference_points))
        selected = np.arange(0, len(reference), stride)
        result["reference_points"] = [dict(position_m=reference[i].tolist(), normal=reference_normals[i].tolist(),
            area_m2=float(weights[i]), category=str(categories[i]), supported=bool(covered[i])) for i in selected]
        result["reference_points_sampling"] = dict(returned=len(selected), total=len(reference), stride=stride,
            summary_uses_all_samples=True, displayed_sample_weights_not_reweighted=True)
    return result
