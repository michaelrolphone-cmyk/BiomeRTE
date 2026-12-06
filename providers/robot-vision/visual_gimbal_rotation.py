"""Measured relative camera rotations for a stationary pan/tilt scan.

Frames use OpenCV optical coordinates: right, down, forward. A returned matrix
maps a ray at exposure into the neutral exposure. There is no translation,
gravity alignment, surveyed pose, or servo-angle observation in this estimator.
"""

from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import combinations

import cv2
import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix
from scipy.spatial.transform import Rotation

from calibrated_gimbal_response import fit_head_response, response_rotation


NEUTRAL = (0, 0)


@dataclass
class View:
    aim: tuple
    capture: str
    digest: str
    points: np.ndarray
    descriptors: np.ndarray
    settled: bool


@dataclass
class Matches:
    a: int
    b: int
    pa: np.ndarray
    pb: np.ndarray
    count: int


@dataclass
class Edge:
    match: Matches
    rotation: np.ndarray
    inliers: int
    median: float
    p90: float
    coverage: float


def align_rays(a, b):
    """Least-squares proper rotation taking b to a."""
    u, _, vt = np.linalg.svd(a.T @ b)
    if np.linalg.det(u @ vt) < 0:
        u[:, -1] *= -1
    return u @ vt


def rays(points, K, distortion):
    xy = cv2.undistortPoints(points.reshape(-1, 1, 2), K, distortion).reshape(-1, 2)
    v = np.column_stack((xy, np.ones(len(xy))))
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def central_projection(unit, K):
    # Error in equivalent undistorted pixels. No depth or baseline is assumed.
    return unit[:, :2] / np.maximum(unit[:, 2:3], 0.05) * [K[0, 0], K[1, 1]]


def symmetric_residual(ra, rb, rot, K):
    return np.hstack(
        (
            central_projection(rb @ rot.T, K) - central_projection(ra, K),
            central_projection(ra @ rot, K) - central_projection(rb, K),
        )
    )


def pixel_errors(residual):
    return np.maximum(
        np.linalg.norm(residual[:, :2], axis=1), np.linalg.norm(residual[:, 2:], axis=1)
    )


def extent(points, size):
    hull = cv2.convexHull(points.astype(np.float32))
    return cv2.contourArea(hull) / (size[0] * size[1])


def mutual_matches(a, b):
    matcher = cv2.BFMatcher(cv2.NORM_L2)

    def ratio_matches(src, dst):
        result = {}
        for pair in matcher.knnMatch(src, dst, k=2):
            if len(pair) == 2 and pair[0].distance < 0.78 * pair[1].distance:
                m = pair[0]
                result[m.queryIdx] = m.trainIdx
        return result

    ab, ba = ratio_matches(a, b), ratio_matches(b, a)
    return [(i, j) for i, j in ab.items() if ba.get(j) == i]


class VisualGimbalRotation:
    """One in-memory graph per stationary acquisition/session and device boot."""

    def __init__(
        self, width=1280, height=720, intrinsics=None, response=None, dense=False
    ):
        self.size = (width, height)
        self.scale = width / 1280.0
        self.fixed = None
        self.saved_response = response
        self.response = response
        if isinstance(intrinsics, dict) and intrinsics.get("validated") is True:
            if (
                intrinsics.get("width"),
                intrinsics.get("height"),
            ) != self.size or not intrinsics.get("provenance"):
                raise ValueError("camera calibration size/provenance mismatch")
            K = np.array(
                [
                    [intrinsics["fx"], 0, intrinsics["cx"]],
                    [0, intrinsics["fy"], intrinsics["cy"]],
                    [0, 0, 1],
                ],
                float,
            )
            D = np.asarray(intrinsics["distortion"], float).ravel()
            if (
                not np.isfinite(K).all()
                or min(K[0, 0], K[1, 1]) <= 0
                or len(D) not in (0, 4, 5, 8)
                or not np.isfinite(D).all()
                or not 0 <= K[0, 2] < width
                or not 0 <= K[1, 2] < height
                or intrinsics.get("lens_model", "opencv_pinhole")
                not in ("opencv_pinhole", "centered_square_pixels_k1")
            ):
                raise ValueError("unsupported camera intrinsics")
            self.fixed = K, D, dict(intrinsics)
        self.detector = cv2.SIFT_create(nfeatures=1300, contrastThreshold=0.012)
        self.contrast = cv2.createCLAHE(clipLimit=2, tileGridSize=(8, 8))
        self.views = []
        self.hashes = set()
        self.ids = set()
        self.indices = {}
        self.matches = {}
        self.dense = dense
        self.matched_views = 0
        self.cached_lens = None
        self.fitted_edges = {}
        self.result = {}
        self.revision = 0
        self.dirty = False
        self.summary = {"status": "collecting", "revision": 0, "solved_views": 0}

    def add_view(self, key, jpeg, capture_id, settled=True):
        key = tuple(key)
        if (
            len(key) != 2
            or not np.isfinite(key).all()
            or not isinstance(capture_id, str)
            or not capture_id
            or not isinstance(jpeg, (bytes, bytearray, memoryview))
        ):
            return {"accepted": False, "reason": "invalid_frame_metadata"}
        if capture_id in self.ids:
            return {"accepted": False, "reason": "duplicate_or_view_limit"}
        members = self.indices.get(key, [])
        first = settled and not members
        if (
            first
            and not self.dense
            and any(
                0 < np.linalg.norm(np.subtract(key, aim)) <= 10.1
                for aim in self.indices
            )
        ):
            self.dense = True
        # Preserve room for every unique stop, independent of early transit,
        # repeat exposures or the point at which the graph first solves.
        if self.dense:
            extras = len(self.views) - len(self.indices)
            if (first and len(self.indices) >= 192) or (not first and extras >= 64):
                return {
                    "accepted": False,
                    "reason": "primary_or_supplemental_view_limit",
                }
        elif len(self.views) >= 96:
            return {"accepted": False, "reason": "duplicate_or_view_limit"}
        # Two independent settled exposures per direction can expose hysteresis.
        if settled and len(members) >= 2:
            return {"accepted": False, "reason": "aim_sample_limit"}
        digest = sha256(jpeg).hexdigest()
        if digest in self.hashes:
            return {"accepted": False, "reason": "duplicate_pixels"}
        if len(jpeg) > 4_000_000:
            return {"accepted": False, "reason": "oversized_frame"}
        gray = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
        if gray is None or gray.shape[::-1] != self.size:
            return {"accepted": False, "reason": "image_size_or_decode"}
        # Work at a bounded resolution; report and calibrate in sensor pixels.
        mag = min(1.0, 896.0 / self.size[0])
        im = (
            cv2.resize(gray, None, fx=mag, fy=mag, interpolation=cv2.INTER_AREA)
            if mag < 1
            else gray
        )
        # Local contrast normalization preserves the original image coordinates.
        # RootSIFT is less sensitive to exposure variation during a real sweep.
        kp, desc = self.detector.detectAndCompute(self.contrast.apply(im), None)
        if desc is None or len(kp) < 24:
            return {"accepted": False, "reason": "insufficient_image_texture"}
        desc = np.sqrt(desc / np.maximum(desc.sum(axis=1, keepdims=True), 1e-6))
        pts = np.float64([k.pt for k in kp]) / mag
        if extent(pts, self.size) < 0.18:
            return {"accepted": False, "reason": "localized_image_texture"}
        idx = len(self.views)
        self.views.append(View(key, capture_id, digest, pts, desc, bool(settled)))
        self.ids.add(capture_id)
        self.hashes.add(digest)
        if settled:
            self.indices.setdefault(key, []).append(idx)
        self.dirty = True
        return {"accepted": True, "features": len(kp), "index": idx}

    def _match(self, ia, ib):
        a, b = self.views[ia], self.views[ib]
        pairs = mutual_matches(a.descriptors, b.descriptors)
        if len(pairs) < 18:
            return None
        ai, bi = np.asarray(pairs).T
        pa, pb = a.points[ai], b.points[bi]
        H, mask = cv2.findHomography(
            pb,
            pa,
            cv2.RANSAC,
            max(3.0, 5.0 * self.scale),
            maxIters=2400,
            confidence=0.995,
        )
        if H is None or mask is None:
            return None
        selected = np.flatnonzero(mask.ravel())
        if len(selected) < 16 or len(selected) < 0.45 * len(pairs):
            return None
        pa, pb = pa[selected], pb[selected]
        if min(extent(pa, self.size), extent(pb, self.size)) < 0.045:
            return None
        # Limit repeated features on a single moving object or planar region.
        order = np.lexsort((pa[:, 0], pa[:, 1]))
        cells = {}
        for i in order:
            cell = tuple((pa[i] / self.size * [6, 4]).astype(int))
            cells.setdefault(cell, []).append(i)
        if len(cells) < 5:
            return None
        keep = [
            int(i)
            for group in cells.values()
            for i in np.asarray(group)[
                np.linspace(0, len(group) - 1, min(len(group), 6), dtype=int)
            ]
        ]
        if len(keep) < 12:
            return None
        return Matches(ia, ib, pa[keep], pb[keep], len(pairs))

    def _dense_candidates(self, index):
        # Nearby different azimuth/elevation sectors add cross-row and loop
        # constraints. Capture-adjacent transit frames can bridge image motion.
        current = self.views[index]
        choice = {}
        for i, previous in enumerate(self.views[:index]):
            dx = previous.aim[0] - current.aim[0]
            dy = previous.aim[1] - current.aim[1]
            if abs(dx) > 36 or abs(dy) > 34:
                continue
            sector = (
                8
                if dx == 0 and dy == 0
                else int(np.floor(np.arctan2(dy, dx) / (np.pi / 4) + 0.5)) % 8
            )
            rank = (dx * dx + dy * dy, not previous.settled, index - i)
            if sector not in choice or rank < choice[sector][0]:
                choice[sector] = (rank, i)
        adjacent = [
            i
            for i in range(max(0, index - 2), index)
            if (not current.settled or not self.views[i].settled)
        ]
        return sorted({row[1] for row in choice.values()} | set(adjacent))

    def _collect_matches(self):
        if self.dense:
            for ib in range(self.matched_views, len(self.views)):
                for ia in self._dense_candidates(ib):
                    if (ia, ib) not in self.matches:
                        self.matches[ia, ib] = self._match(ia, ib)
            self.matched_views = len(self.views)
            return [m for m in self.matches.values() if m is not None]
        for ia, ib in combinations(range(len(self.views)), 2):
            if (ia, ib) in self.matches:
                continue
            a, b = self.views[ia], self.views[ib]
            # Setpoints simply bound candidate searches. They never supply a
            # measured rotation, neutral aside. Neighboring video frames can
            # overlap even while the head is travelling between target labels.
            dp, dt = abs(a.aim[0] - b.aim[0]), abs(a.aim[1] - b.aim[1])
            close = dp <= 36 and dt <= 34 and (dp < 3 or dt < 19)
            sequential = ib - ia <= 2 and (not a.settled or not b.settled)
            self.matches[ia, ib] = self._match(ia, ib) if close or sequential else None
        return [m for m in self.matches.values() if m is not None]

    def _parameters(self, x):
        w, h = self.size
        K = np.asarray(
            [[x[0] * w, 0, (w - 1) / 2], [0, x[0] * w, (h - 1) / 2], [0, 0, 1]]
        )
        return K, np.asarray([x[1], 0, 0, 0, 0])

    def _lens_fit(self, matches):
        usable = []
        for m in matches:
            shift = np.median(m.pa - m.pb, axis=0) / self.size
            if np.linalg.norm(shift) > 0.065:
                usable.append((m, shift))
        if len(usable) < 3:
            return None
        # Calibration needs motion in two independent image directions, not
        # repeated views of one axis or multiple identical poses.
        U = np.asarray([s / np.linalg.norm(s) for _, s in usable])
        if np.linalg.svd(U, compute_uv=False)[1] < 0.5:
            return None
        # A bounded, diverse subset keeps an online solve independent of scan length.
        usable.sort(key=lambda row: (np.arctan2(*row[1]), -len(row[0].pa)))
        selected = [
            usable[i][0]
            for i in np.linspace(0, len(usable) - 1, min(16, len(usable)), dtype=int)
        ]

        def residuals(x, holdout=False):
            K, D = self._parameters(x)
            residual = []
            for m in selected:
                # Independent image locations for the out-of-fit error estimate.
                use = np.arange(len(m.pa)) % 4 != 0
                ra, rb = rays(m.pa, K, D), rays(m.pb, K, D)
                rot = align_rays(ra[use], rb[use])
                sub = ~use if holdout else use
                residual.extend(symmetric_residual(ra[sub], rb[sub], rot, K).ravel())
            return np.asarray(residual)

        lo, hi = [0.38, -0.65], [2.4, 0.65]
        fit = least_squares(
            residuals,
            [1.0, 0.0],
            bounds=(lo, hi),
            loss="soft_l1",
            f_scale=max(0.75, 1.3 * self.scale),
            max_nfev=35,
        )
        if np.any(fit.x - lo < 0.012) or np.any(hi - fit.x < 0.012):
            return None
        # Relative focal-length and distortion observability after eliminating
        # rotations. Reject near-affine shifts, for which focal length is free.
        j = fit.jac
        if np.linalg.cond(j) > 200 or np.linalg.matrix_rank(j) < 2:
            return None
        cov = np.linalg.inv(j.T @ j) * max(1.0, np.median(np.abs(fit.fun)) ** 2)
        focal_sigma = np.sqrt(cov[0, 0]) / fit.x[0]
        errors = pixel_errors(residuals(fit.x, True).reshape(-1, 4))
        val = np.quantile(errors, [0.5, 0.85])
        if (
            focal_sigma > 0.065
            or val[0] > max(2.0, 4 * self.scale)
            or val[1] > max(4.0, 9 * self.scale)
        ):
            return None
        K, D = self._parameters(fit.x)
        cal = {
            "provenance": "stationary_multiview_rotation_selfcal",
            "lens_model": "centered_square_pixels_k1",
            "width": self.size[0],
            "height": self.size[1],
            "fx": float(K[0, 0]),
            "fy": float(K[1, 1]),
            "cx": float(K[0, 2]),
            "cy": float(K[1, 2]),
            "distortion": D.tolist(),
            "pair_count": len(selected),
            "heldout_median_px": float(val[0]),
            "heldout_p85_px": float(val[1]),
            "relative_focal_fit_sigma": float(focal_sigma),
        }
        return K, D, cal

    def _calibrate(self, matches):
        if self.fixed is not None:
            return self.fixed
        full = self._lens_fit(matches)
        if not full:
            return None
        # Per-feature residuals can look excellent with a foreground plane and
        # a wrong focal length. Use disjoint exposure groups, with independent
        # intrinsics and eliminations of all per-pair rotations.
        split = len(self.views) // 2
        groups = (
            [m for m in matches if m.b < split],
            [m for m in matches if m.a >= split],
        )
        checks = [self._lens_fit(group) for group in groups]
        if any(check is None for check in checks):
            self.summary["calibration_rejection"] = (
                "insufficient_independent_capture_groups"
            )
            return None
        w, h = self.size
        field = np.array(
            [(x * w, y * h) for x in (0.04, 0.5, 0.96) for y in (0.04, 0.5, 0.96)],
            float,
        )
        camera_rays = [rays(field, c[0], c[1]) for c in [full, *checks]]
        angles = [
            np.degrees(np.arccos(np.clip((a * b).sum(axis=1), -1, 1))).max()
            for a, b in combinations(camera_rays, 2)
        ]
        focals = [float(c[0][0, 0]) for c in [full, *checks]]
        spread = max(focals) / min(focals) - 1
        if spread > 0.10 or max(angles) > 1.5:
            self.summary["calibration_rejection"] = "capture_group_intrinsics_disagree"
            self.summary["group_focal_px"] = focals
            self.summary["group_max_bearing_delta_deg"] = float(max(angles))
            return None
        full[2].update(
            group_focal_px=focals,
            group_max_bearing_delta_deg=float(max(angles)),
            group_relative_focal_spread=spread,
            validation="disjoint_exposure_groups",
        )
        return full

    def _fit_edge(self, m, K, D):
        ra, rb = rays(m.pa, K, D), rays(m.pb, K, D)
        limit = max(2.5, 5 * self.scale)
        rng = np.random.default_rng(853)
        best = np.zeros(len(ra), bool)
        for _ in range(52):
            s = rng.choice(len(ra), 3, replace=False)
            R = align_rays(ra[s], rb[s])
            good = pixel_errors(symmetric_residual(ra, rb, R, K)) <= limit
            if good.sum() > best.sum():
                best = good
        if best.sum() < 12 or best.mean() < 0.65:
            return None
        R = align_rays(ra[best], rb[best])
        errors = pixel_errors(symmetric_residual(ra, rb, R, K))
        good = errors <= limit
        if good.sum() < 12 or good.mean() < 0.65:
            return None
        cov = min(extent(m.pa[good], self.size), extent(m.pb[good], self.size))
        if cov < 0.042:
            return None
        R = align_rays(ra[good], rb[good])
        deg = np.degrees(Rotation.from_matrix(R).magnitude())
        a, b = self.views[m.a], self.views[m.b]
        cmd = np.linalg.norm(np.subtract(a.aim, b.aim))
        if deg > 80 or (
            a.settled
            and b.settled
            and (deg > 2 * cmd + 8 or (cmd >= 12 and deg < 0.16 * cmd))
        ):
            return None
        err = pixel_errors(symmetric_residual(ra[good], rb[good], R, K))
        return Edge(
            m,
            R,
            int(good.sum()),
            float(np.median(err)),
            float(np.quantile(err, 0.9)),
            cov,
        )

    @staticmethod
    def _graph(anchor, edges):
        # Use high-support edges first to initialize a maximum-confidence tree.
        poses = {anchor: np.eye(3)}
        ordered = sorted(
            edges, key=lambda e: e.inliers * e.coverage / (1 + e.p90), reverse=True
        )
        for _ in range(len(edges) + 1):
            size = len(poses)
            for e in ordered:
                a, b = e.match.a, e.match.b
                if a in poses and b not in poses:
                    poses[b] = poses[a] @ e.rotation
                elif b in poses and a not in poses:
                    poses[a] = poses[b] @ e.rotation.T
            if len(poses) == size:
                break
        indices = [i for i in sorted(poses) if i != anchor]
        if not indices:
            return poses, []
        ids = {i: k for k, i in enumerate(indices)}
        edges = [e for e in ordered if e.match.a in poses and e.match.b in poses]

        # The anchor occupies a constant final matrix slot. Batch the Lie
        # residuals so each finite-difference probe evaluates every edge in C.
        node_a = np.asarray([ids.get(e.match.a, len(indices)) for e in edges])
        node_b = np.asarray([ids.get(e.match.b, len(indices)) for e in edges])
        relative = np.asarray([e.rotation for e in edges])
        identity = np.eye(3)[None]

        def residual(x):
            matrices = np.concatenate(
                (Rotation.from_rotvec(x.reshape(-1, 3)).as_matrix(), identity)
            )
            closure = matrices[node_b].transpose(0, 2, 1) @ matrices[node_a] @ relative
            return Rotation.from_matrix(closure).as_rotvec().ravel()

        sparse = lil_matrix((3 * len(edges), 3 * len(indices)), dtype=int)
        for k, e in enumerate(edges):
            for i in (e.match.a, e.match.b):
                if i != anchor:
                    sparse[3 * k : 3 * k + 3, 3 * ids[i] : 3 * ids[i] + 3] = 1
        x0 = Rotation.from_matrix([poses[i] for i in indices]).as_rotvec().ravel()
        fit = least_squares(
            residual,
            x0,
            jac_sparsity=sparse.tocsr(),
            loss="soft_l1",
            f_scale=np.radians(0.35),
            max_nfev=30,
        )
        poses.update(
            zip(indices, Rotation.from_rotvec(fit.x.reshape(-1, 3)).as_matrix())
        )
        errors = np.degrees(np.linalg.norm(residual(fit.x).reshape(-1, 3), axis=1))
        return poses, list(zip(edges, errors))

    def solve(self):
        if not self.dirty:
            return self.summary
        self.dirty = False
        self.result = {}
        self.response = self.saved_response
        self.revision += 1
        self.summary = {
            "status": "collecting",
            "revision": self.revision,
            "solved_views": 0,
            "accepted_frames": len(self.views),
        }
        if NEUTRAL not in self.indices:
            return self.summary
        matches = self._collect_matches()
        calibration = self._calibrate(matches)
        if calibration is None:
            self.summary["reason"] = "intrinsics_not_observable"
            return self.summary
        K, D, cal = calibration
        lens_key = (K.tobytes(), D.tobytes())
        if self.cached_lens != lens_key:
            self.fitted_edges.clear()
            self.cached_lens = lens_key
        for m in matches:
            pair = (m.a, m.b)
            if pair not in self.fitted_edges:
                self.fitted_edges[pair] = self._fit_edge(m, K, D)
        edges = [e for e in self.fitted_edges.values() if e is not None]
        anchor = self.indices[NEUTRAL][0]
        poses, checked = self._graph(anchor, edges)
        consistent = [e for e, d in checked if d <= 2.0]
        if len(consistent) < len(checked):
            poses, checked = self._graph(anchor, consistent)
        incident = {}
        for e, d in checked:
            incident.setdefault(e.match.a, []).append((e, d))
            incident.setdefault(e.match.b, []).append((e, d))
        for aim, members in self.indices.items():
            candidates = [i for i in members if i in poses]
            if not candidates:
                continue
            if (
                len(candidates) > 1
                and np.degrees(
                    Rotation.from_matrix(
                        poses[candidates[0]].T @ poses[candidates[1]]
                    ).magnitude()
                )
                > 2.5
            ):
                continue  # Retained observations cannot share this aim's orientation.
            i = candidates[0]
            support = incident.get(i, [])
            if not support or any(d > 2 for e, d in support):
                continue
            best = min((e for e, d in support), key=lambda e: e.p90)
            cap = self.views[i].capture
            self.result[aim] = {
                "R_neutral_from_optical": poses[i].tolist(),
                "source": "camera_pure_rotation",
                "intrinsics": cal,
                "capture_id": cap,
                "neutral_capture_id": self.views[anchor].capture,
                "frame_ids": [
                    self.views[j].capture
                    for j in sorted({i, anchor, best.match.a, best.match.b})
                ],
                "revision": self.revision,
                "quality": {
                    "incident_edges": len(support),
                    "inliers": best.inliers,
                    "median_px": best.median,
                    "p90_px": best.p90,
                    "overlap_fraction": best.coverage,
                    "max_graph_residual_deg": max(d for e, d in support),
                },
            }
        self.response = (
            fit_head_response(self.result) if NEUTRAL in self.result else None
        )
        self.response = self.response or self.saved_response
        self.summary.update(
            status="solved" if self.result else "collecting",
            calibration=cal,
            head_response=self.response,
            solved_views=len(self.result),
            matched_pairs=len(matches),
            qualified_edges=len(checked),
        )
        return self.summary

    def validate_saved_optics(self, intrinsics, response=None):
        """Requalify a prior lens on this boot before using it or its head response."""
        from calibrate_stationary_camera import holdout_stats, qualify_lens

        if len(self.indices) < 4 or NEUTRAL not in self.indices:
            return {
                "status": "collecting",
                "reason": "need_neutral_and_multiaxis_overlap",
            }
        # Validate full calibration shape, provenance, detector size and lens model.
        try:
            checked = VisualGimbalRotation(*self.size, intrinsics=intrinsics).fixed
        except (TypeError, ValueError, KeyError):
            checked = None
        if checked is None:
            return {"status": "rejected", "reason": "invalid_lens_prior"}
        K, D, _ = checked
        matches = self._collect_matches()
        moving = []
        for m in matches:
            shift = np.median((m.pa - m.pb) / self.size, axis=0)
            length = np.linalg.norm(shift)
            if length > 0.045:
                moving.append(shift / length)
        if len(moving) < 4 or np.linalg.svd(moving, compute_uv=False)[1] < 0.6:
            return {"status": "collecting", "reason": "axes_not_independently_observed"}
        train = []
        unseen = []
        pixels = []
        ordered = sorted(
            matches, key=lambda m: ((m.a + 1) * 73856093) ^ ((m.b + 1) * 19349663)
        )
        for index, m in enumerate(ordered):
            if index % 6 == 0:
                unseen.append(m)
                continue
            mask = np.arange(len(m.pa)) % 5 != 0
            train.append(replace(m, pa=m.pa[mask], pb=m.pb[mask]))
            pixels.append(replace(m, pa=m.pa[~mask], pb=m.pb[~mask]))
        anchor = self.indices[NEUTRAL][0]
        observations = []
        baseline_pairs = None
        base_edges = [
            edge for m in train if (edge := self._fit_edge(m, K, D)) is not None
        ]
        for ratio in (1.0, 0.80, 1.20):
            candidate = K.copy()
            candidate[0, 0] *= ratio
            candidate[1, 1] *= ratio
            edges = []
            for edge in base_edges:
                m = edge.match
                a, b = rays(m.pa, candidate, D), rays(m.pb, candidate, D)
                mask = np.ones(len(a), bool)
                for _ in range(3):
                    rot = align_rays(a[mask], b[mask])
                    err = pixel_errors(symmetric_residual(a, b, rot, candidate))
                    mask = err <= np.percentile(err, 80)
                edges.append(replace(edge, rotation=align_rays(a[mask], b[mask])))
            poses, residuals = self._graph(anchor, edges)
            if len(poses) < 4:
                return {"status": "collecting", "reason": "insufficient_shared_overlap"}
            eligible = {(e.match.a, e.match.b) for e, d in residuals if d <= 2.0}
            if baseline_pairs is None:
                baseline_pairs = eligible
            try:
                seen_score = holdout_stats(pixels, poses, candidate, D, baseline_pairs)
                unseen_score = holdout_stats(unseen, poses, candidate, D)
            except ValueError:
                return {"status": "collecting", "reason": "missing_independent_pairs"}
            if (
                min(seen_score["features"], unseen_score["features"]) < 25
                or unseen_score["edges"] < 2
            ):
                return {
                    "status": "collecting",
                    "reason": "insufficient_independent_features",
                }
            observations.append((poses, seen_score, unseen_score))
        _, ref, held = observations[0]
        evidence = {
            "heldout_features": ref,
            "heldout_edges": held,
            "tested_focal_factors": [0.8, 1.2],
        }
        scale = self.size[0] / 1280
        if (
            max(ref["median_px"], held["median_px"]) > 4 * scale
            or max(ref["p85_px"], held["p85_px"]) > 9 * scale
        ):
            return {
                "status": "rejected",
                "reason": "prior_misses_heldout_features",
                **evidence,
            }
        scores = [
            0.5 * (p["median_px"] + h["median_px"]) + 0.25 * (p["p85_px"] + h["p85_px"])
            for _, p, h in observations
        ]
        margin = max(0.12 * scale, 0.06 * scores[0])
        evidence["heldout_lens_scores_px"] = scores
        if min(scores[1:]) < scores[0] - margin:
            return {
                "status": "rejected",
                "reason": "different_lens_explains_new_captures",
                **evidence,
            }
        if min(scores[1:]) < scores[0] + margin:
            # A pure pair score can be equivocal despite strongly observable
            # loop closure. Compare to a genuinely new, cross-validated lens
            # estimate before admitting the stored prior in this case.
            independent = None
            if len(self.views) >= 12:
                try:
                    independent = qualify_lens(self)
                except ValueError:
                    pass
            if independent is None:
                return {
                    "status": "collecting",
                    "reason": "current_view_geometry_weak",
                    **evidence,
                }
            observed = independent["intrinsics"]
            K2 = np.float64(
                [
                    [observed["fx"], 0, observed["cx"]],
                    [0, observed["fy"], observed["cy"]],
                    [0, 0, 1],
                ]
            )
            D2 = np.asarray(observed["distortion"])
            w, h = self.size
            field = np.float64(
                [[x * w, y * h] for x in (0.04, 0.5, 0.96) for y in (0.04, 0.5, 0.96)]
            )
            bearing = np.degrees(
                np.arccos(
                    np.clip(
                        np.sum(rays(field, K, D) * rays(field, K2, D2), axis=1), -1, 1
                    )
                )
            )
            evidence["independent_bundle"] = {
                "intrinsics": observed,
                "max_bearing_delta_deg": float(bearing.max()),
                "heldout_edges": independent["validation"]["heldout_edges"],
            }
            if abs(observed["fx"] / K[0, 0] - 1) > 0.08 or bearing.max() > 1.5:
                return {
                    "status": "rejected",
                    "reason": "qualified_new_lens_disagrees",
                    **evidence,
                }
        # Do not transfer head response just because its lens is consistent.
        # This also catches reversed output geometry after camera replacement.
        accepted_response = None
        if response:
            poses = observations[0][0]
            rotation_errors = []
            commands = []
            for aim, members in self.indices.items():
                pred = response_rotation(response, aim)
                sample = next((i for i in members if i in poses), None)
                if pred is not None and sample is not None and aim != NEUTRAL:
                    rotation_errors.append(
                        np.degrees(
                            Rotation.from_matrix(
                                np.asarray(pred).T @ poses[sample]
                            ).magnitude()
                        )
                    )
                    commands.append(aim)
            if (
                len(commands) >= 3
                and np.linalg.matrix_rank(commands) == 2
                and np.percentile(rotation_errors, 85) < 2.5
                and max(rotation_errors) < 4
            ):
                accepted_response = response
        self.fixed = checked
        self.saved_response = self.response = accepted_response
        self.dirty = True
        return {
            "status": "qualified",
            "response_revalidated": accepted_response is not None,
            **evidence,
        }

    def rotation_for(self, pan, tilt):
        direct = self.result.get((pan, tilt))
        if direct:
            return direct
        matrix = response_rotation(self.response, (pan, tilt))
        if matrix is None:
            return None
        response = self.response
        intrinsics = self.fixed[2] if self.fixed else self.summary.get("calibration")
        return {
            "R_neutral_from_optical": matrix,
            "source": "calibrated_head_response",
            "intrinsics": intrinsics,
            "capture_id": None,
            "neutral_capture_id": response["neutral_capture_id"],
            "frame_ids": response["frame_ids"],
            "revision": self.revision,
            "quality": {
                k: response[k]
                for k in response
                if k == "angle_count"
                or k == "validation_scheme"
                or k.startswith(("leave_one_aim_out_", "heldout_aim_"))
            },
        }
