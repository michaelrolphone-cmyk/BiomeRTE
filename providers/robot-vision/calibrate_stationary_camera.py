"""Fit and cross-validate a stationary camera lens from its original gimbal JPEGs."""

import argparse
from dataclasses import replace
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix
from scipy.spatial.transform import Rotation

from visual_gimbal_rotation import (
    VisualGimbalRotation,
    align_rays,
    rays,
    pixel_errors,
    symmetric_residual,
)


def lens(size, focal, radial):
    w, h = size
    return (
        np.float64([[focal, 0, (w - 1) / 2], [0, focal, (h - 1) / 2], [0, 0, 1]]),
        np.float64([radial, 0, 0, 0, 0]),
    )


def prepare_edges(matches, size, focal, radial):
    K, D = lens(size, focal, radial)
    scale = size[0] / 1280
    edges = []
    for m in matches:
        a, b = rays(m.pa, K, D), rays(m.pb, K, D)
        good = np.ones(len(a), bool)
        for _ in range(4):
            R = align_rays(a[good], b[good])
            err = pixel_errors(symmetric_residual(a, b, R, K))
            cutoff = np.clip(np.percentile(err, 72) * 1.3, 3 * scale, 9 * scale)
            good = err < cutoff
            if good.sum() < 8:
                break
        if (
            good.sum() >= 12
            and good.mean() >= 0.60
            and np.median(err[good]) <= 4 * scale
        ):
            edges.append((m, R, good))
    return edges


def fit_bundle(edges, anchor, size, initial_focal, initial_radial):
    # Initialize only the connected camera orientations. Stationary pivot is
    # an observational model; translating points never become SLAM output.
    ordered = sorted(edges, key=lambda e: e[2].sum(), reverse=True)
    init = {anchor: np.eye(3)}
    for _ in range(len(edges)):
        previous = len(init)
        for m, R, _ in ordered:
            if m.a in init and m.b not in init:
                init[m.b] = init[m.a] @ R
            elif m.b in init and m.a not in init:
                init[m.a] = init[m.b] @ R.T
        if len(init) == previous:
            break
    if len(init) < 3:
        raise ValueError("insufficient_connected_views")
    ids = {i: j for j, i in enumerate(init)}
    A, B, ai, bi = [], [], [], []
    accepted = set()
    for m, _, g in edges:
        if m.a not in ids or m.b not in ids:
            continue
        good = np.flatnonzero(g)
        ix = good[np.linspace(0, len(good) - 1, min(len(good), 24), dtype=int)]
        A.extend(m.pa[ix])
        B.extend(m.pb[ix])
        ai.extend([ids[m.a]] * len(ix))
        bi.extend([ids[m.b]] * len(ix))
        accepted.add((m.a, m.b))
    A, B, ai, bi = map(np.asarray, (A, B, ai, bi))
    w = size[0]

    def parameters(x):
        f = x[0] * w
        return (
            f,
            x[1] * (f / w) ** 2,
            np.concatenate(
                (
                    np.eye(3)[None],
                    Rotation.from_rotvec(x[2:].reshape(-1, 3)).as_matrix(),
                )
            ),
        )

    def residual(x):
        f, k, pose = parameters(x)
        K, D = lens(size, f, k)
        u = np.einsum("nij,nj->ni", pose[ai], rays(A, K, D))
        v = np.einsum("nij,nj->ni", pose[bi], rays(B, K, D))
        return ((u - v) * f).ravel()

    rot = Rotation.from_matrix(list(init.values())[1:]).as_rotvec().ravel()
    x0 = np.r_[initial_focal / w, initial_radial / (initial_focal / w) ** 2, rot]
    lower, upper = np.full_like(x0, -np.inf), np.full_like(x0, np.inf)
    lower[:2], upper[:2] = [0.5, -0.3], [2.0, 0.35]
    sparse = lil_matrix((3 * len(ai), len(x0)), dtype=int)
    sparse[:, :2] = 1
    for j in range(1, len(ids)):
        rows = np.flatnonzero((ai == j) | (bi == j))
        rows = (3 * rows[:, None] + [0, 1, 2]).ravel()
        for c in range(3):
            sparse[rows, 2 + 3 * (j - 1) + c] = 1
    result = least_squares(
        residual,
        x0,
        bounds=(lower, upper),
        jac_sparsity=sparse.tocsr(),
        loss="soft_l1",
        f_scale=2 * w / 1280,
        x_scale="jac",
        ftol=2e-7,
        gtol=1e-8,
        max_nfev=100,
    )
    if np.any(result.x[:2] - lower[:2] < 0.01) or np.any(
        upper[:2] - result.x[:2] < 0.01
    ):
        raise ValueError("lens_reached_search_boundary")
    f, k, pose = parameters(result.x)
    err = np.linalg.norm(result.fun.reshape(-1, 3), axis=1)
    return (
        {
            "fx": f,
            "k1": k,
            "rotation_views": len(init),
            "edges": len(accepted),
            "ray_pairs": len(A),
            "median_px": float(np.median(err)),
            "p85_px": float(np.percentile(err, 85)),
        },
        {i: pose[j] for i, j in ids.items()},
        accepted,
    )


def holdout_stats(matches, poses, K, D, accepted=None):
    errors = []
    medians = []
    for m in matches:
        if (
            m.a not in poses
            or m.b not in poses
            or (accepted is not None and (m.a, m.b) not in accepted)
        ):
            continue
        R = poses[m.a].T @ poses[m.b]
        err = pixel_errors(symmetric_residual(rays(m.pa, K, D), rays(m.pb, K, D), R, K))
        errors.extend(err)
        medians.append(np.median(err))
    if not errors:
        raise ValueError("no_independent_projection_checks")
    return {
        "edges": len(medians),
        "features": len(errors),
        "median_px": float(np.median(errors)),
        "p85_px": float(np.percentile(errors, 85)),
        "p95_px": float(np.percentile(errors, 95)),
        "edge_median_p85_px": float(np.percentile(medians, 85)),
    }


def qualify_lens(estimator):
    size = estimator.size
    matches = estimator._collect_matches()
    seed = estimator._lens_fit(matches)
    if not seed or (0, 0) not in estimator.indices:
        raise ValueError("insufficient_two_axis_lens_or_missing_neutral")
    base_f = float(seed[0][0, 0])
    base_k = float(seed[1][0])
    w, h = size
    edges = prepare_edges(matches, size, base_f, base_k)
    anchor = estimator.indices[0, 0][0]
    mid = len(estimator.views) // 2
    groups = (
        edges,
        [e for e in edges if e[0].b < mid],
        [e for e in edges if e[0].a >= mid],
    )
    fits = []
    for group in groups:
        nodes = {i for m, _, _ in group for i in (m.a, m.b)}
        if len(nodes) < 5:
            raise ValueError("insufficient_disjoint_exposures")
        pivot = (
            anchor
            if anchor in nodes
            else max(nodes, key=lambda i: sum(i in (m.a, m.b) for m, _, _ in group))
        )
        for focal_seed in (1.05 * w, 1.37 * w, 1.64 * w):
            fit, _, _ = fit_bundle(group, pivot, size, focal_seed, 0.05)
            if fit["rotation_views"] < 5 or fit["ray_pairs"] < 100:
                raise ValueError("small_anchored_bundle")
            fits.append(fit)
    focal = np.median([r["fx"] for r in fits[:3]])
    k = np.median([r["k1"] for r in fits[:3]])
    focals = [r["fx"] for r in fits]
    border = np.float64(
        [[x * w, y * h] for x in (0.04, 0.5, 0.96) for y in (0.04, 0.5, 0.96)]
    )
    edge_bearings = [rays(border, *lens(size, r["fx"], r["k1"])) for r in fits]
    max_field_spread = max(
        np.degrees(np.arccos(np.clip((a * b).sum(axis=1), -1, 1))).max()
        for a, b in combinations(edge_bearings, 2)
    )
    if max(focals) / min(focals) > 1.1 or max_field_spread > 1.5:
        raise ValueError("disjoint_optical_calibrations_disagree")
    train, unseen, held_pixels = [], [], []
    for m in matches:
        if (17 * m.a + 31 * m.b) % 6 == 0:
            unseen.append(m)
            continue
        mask = np.arange(len(m.pa)) % 5 != 0
        train.append(replace(m, pa=m.pa[mask], pb=m.pb[mask]))
        held_pixels.append(replace(m, pa=m.pa[~mask], pb=m.pb[~mask]))
    withheld_edges = prepare_edges(train, size, base_f, base_k)
    independent, poses, accepted = fit_bundle(
        withheld_edges, anchor, size, 1.28 * w, 0.06
    )
    K, D = lens(size, independent["fx"], independent["k1"])
    pixels = holdout_stats(held_pixels, poses, K, D, accepted)
    pairs = holdout_stats(unseen, poses, K, D)
    for data in (pixels, pairs):
        if (
            data["edges"] < 3
            or data["features"] < 45
            or data["median_px"] > 4 * w / 1280
            or data["p85_px"] > 9 * w / 1280
            or abs(independent["fx"] / focal - 1) > 0.08
        ):
            raise ValueError("insufficient_unused_projection_support")
    return {
        "intrinsics": {
            "fx": float(focal),
            "fy": float(focal),
            "cx": (w - 1) / 2,
            "cy": (h - 1) / 2,
            "width": w,
            "height": h,
            "distortion": [float(k), 0, 0, 0, 0],
            "lens_model": "centered_square_pixels_k1",
            "provenance": "stationary_rgb_spherical_bundle",
        },
        "validation": {
            "status": "qualified",
            "bundle": fits[0],
            "independent_refit": independent,
            "heldout_features": pixels,
            "heldout_edges": pairs,
            "group_solutions": fits,
            "max_field_bearing_spread_deg": float(max_field_spread),
        },
    }


def collect(manifest):
    root = manifest.parent.resolve()
    groups = {}
    scope = set()
    rows = [json.loads(line) for line in manifest.read_text().splitlines()]
    automated = any(row.get("scanning") is True for row in rows)
    for row in rows:
        key = (row["pan_deg"], row["tilt_deg"])
        if automated and not row["scanning"] and key != (0, 0):
            continue
        if (
            not automated
            and row["settled"]
            and not row.get("qualified_stationary_capture")
        ):
            continue
        if row["settled"] and not row["pose_valid"]:
            continue
        scope.add(
            (
                row["receiver_id"],
                row["camera_id"],
                row["boot_id"],
                row["width"],
                row["height"],
            )
        )
        path = (root / row["file"]).resolve()
        if not path.is_relative_to(root):
            raise ValueError("image_outside_manifest")
        gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            continue
        sharp = float(cv2.Laplacian(gray, cv2.CV_32F).var())
        groups.setdefault((key, row["settled"]), []).append((sharp, row, path))
    if len(scope) != 1:
        raise ValueError("mixed_devices_or_capture_geometry")
    binding = next(iter(scope))
    estimator = VisualGimbalRotation(*binding[-2:])
    selected = []
    for (_, settled), items in groups.items():
        for indices in np.array_split(
            np.arange(len(items)), 1 if settled or len(items) == 1 else 2
        ):
            selected.append(max((items[i] for i in indices), key=lambda r: r[0]))
    for _, row, path in sorted(selected, key=lambda r: r[1]["capture_monotonic_us"]):
        estimator.add_view(
            (row["pan_deg"], row["tilt_deg"]),
            path.read_bytes(),
            row["frame_id"],
            row["settled"],
        )
    return estimator, dict(
        zip(("receiver_id", "camera_id", "boot_id", "width", "height"), binding)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    estimator, binding = collect(args.manifest)
    result = qualify_lens(estimator)
    result["binding"] = binding
    result["validation"]["manifest_sha256"] = sha256(
        args.manifest.read_bytes()
    ).hexdigest()
    result["validation"]["frame_ids"] = [view.capture for view in estimator.views]
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
