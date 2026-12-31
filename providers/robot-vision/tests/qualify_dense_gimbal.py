"""Exercise the complete dense camera graph on a reproducible spherical JPEG fixture."""

import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from visual_gimbal_rotation import VisualGimbalRotation


def orientation(pan, tilt):
    yaw = Rotation.from_rotvec(np.radians([0, 0.7984 * pan, 0]))
    pitch = Rotation.from_rotvec(np.radians([-0.7513 * tilt, 0, 0]))
    return (yaw * pitch).as_matrix()


def main():
    cv2.setNumThreads(1)
    width, height = 1280, 720
    focal = 1724.535
    cx, cy = (width - 1) / 2, (height - 1) / 2
    estimator = VisualGimbalRotation(
        width,
        height,
        dense=True,
        intrinsics={
            "validated": True,
            "width": width,
            "height": height,
            "fx": focal,
            "fy": focal,
            "cx": cx,
            "cy": cy,
            "distortion": [0, 0, 0, 0, 0],
            "provenance": "rendered_spherical_fixture",
        },
    )
    pano_w, pano_h = 6000, 2400
    random = np.random.default_rng(193)
    image = random.integers(20, 220, (pano_h, pano_w), dtype=np.uint8)
    image = cv2.GaussianBlur(image, (5, 5), 1.15)
    for _ in range(20000):
        x, y = random.integers([0, 0], [pano_w, pano_h])
        cv2.circle(
            image, (x, y), int(random.integers(1, 8)), int(random.integers(0, 255)), -1
        )
    yy, xx = np.indices((height, width))
    rays = np.stack([(xx - cx) / focal, (yy - cy) / focal, np.ones_like(xx)], axis=-1)
    rays /= np.linalg.norm(rays, axis=-1)[:, :, None]
    pans = list(range(-60, 61, 10))
    aims = [(0, 0)]
    for row, tilt in enumerate(range(-30, 31, 5)):
        aims.extend(
            (pan, tilt)
            for pan in (reversed(pans) if row % 2 else pans)
            if (pan, tilt) != (0, 0)
        )
    elapsed = time.monotonic()
    checkpoints = []
    for i, (pan, tilt) in enumerate(aims):
        vectors = rays @ orientation(pan, tilt).T
        u = (
            pano_w / 2
            + pano_w * np.arctan2(vectors[:, :, 0], vectors[:, :, 2]) / (2 * np.pi)
        ).astype(np.float32)
        v = (pano_h / 2 + pano_w * np.arcsin(vectors[:, :, 1]) / (2 * np.pi)).astype(
            np.float32
        )
        exposure = cv2.remap(image, u, v, cv2.INTER_LINEAR)
        jpeg = cv2.imencode(".jpg", exposure, [cv2.IMWRITE_JPEG_QUALITY, 91])[
            1
        ].tobytes()
        admission = estimator.add_view((pan, tilt), jpeg, f"fixture:{i}")
        if not admission["accepted"]:
            raise RuntimeError(f"Fixture rejected at {(pan, tilt)}: {admission}")
        if (i + 1) % 36 == 0 or i + 1 == len(aims):
            state = estimator.solve()
            checkpoints.append(
                {
                    "offered": i + 1,
                    "direct": state["solved_views"],
                    "qualified_edges": state["qualified_edges"],
                }
            )
    errors = []
    for pan, tilt in aims:
        result = estimator.rotation_for(pan, tilt)
        if not result or result["source"] != "camera_pure_rotation":
            raise RuntimeError(f"No direct camera solution at {(pan, tilt)}")
        relative = np.asarray(result["R_neutral_from_optical"]).T @ orientation(
            pan, tilt
        )
        errors.append(float(np.degrees(Rotation.from_matrix(relative).magnitude())))
    if np.percentile(errors, 95) > 0.15 or len(estimator.matches) > len(aims) * 11:
        raise RuntimeError("Dense graph coverage or angular accuracy regressed")
    print(
        json.dumps(
            {
                "size": [width, height],
                "seconds": time.monotonic() - elapsed,
                "synthetic_camera_views": len(aims),
                "candidate_pairs": len(estimator.matches),
                "angle_error_median_p95_max_deg": np.percentile(
                    errors, [50, 95, 100]
                ).tolist(),
                "checkpoints": checkpoints,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
