"""A bounded command-to-attitude fit from optically measured stationary views."""

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial import ConvexHull
from scipy.spatial.transform import Rotation


def predicted(parameters, aims):
    radians = np.radians(np.asarray(aims, dtype=float))
    pan = Rotation.from_rotvec(radians[:, :1] * parameters[:3])
    tilt = Rotation.from_rotvec(radians[:, 1:] * parameters[3:])
    return pan * tilt


def errors(parameters, aims, measured):
    return (predicted(parameters, aims).inv() * measured).as_rotvec()


def fit_parameters(aims, measured):
    # Magnitude is actual rotation per commanded radian. Small off-axis terms
    # allow the measured camera axes to be tilted relative to the gimbal axes.
    seed = [0, 1, 0, -1, 0, 0]
    lo = [-0.4, 0.4, -0.4, -1.6, -0.4, -0.4]
    hi = [0.4, 1.6, 0.4, -0.4, 0.4, 0.4]
    return least_squares(
        lambda x: errors(x, aims, measured).ravel(),
        seed,
        bounds=(lo, hi),
        loss="soft_l1",
        f_scale=np.radians(0.6),
    ).x


def fit_head_response(poses):
    if len(poses) < 7:
        return None
    aims = np.asarray(list(poses), dtype=float)
    if (
        np.min(np.ptp(aims, axis=0)) < 12
        or min(len(set(a)) for a in aims.T) < 3
        or np.linalg.matrix_rank(aims - aims.mean(axis=0)) < 2
    ):
        return None
    measured = Rotation.from_matrix(
        [p["R_neutral_from_optical"] for p in poses.values()]
    )
    # Drop entire aim groups. Both edges of a retained image cannot appear in
    # training and evaluation of that aim's command response.
    heldout = []
    for i in range(len(aims)):
        mask = np.arange(len(aims)) != i
        fit = fit_parameters(aims[mask], measured[mask])
        heldout.append(
            np.degrees(np.linalg.norm(errors(fit, aims[i : i + 1], measured[i])))
        )
    p50, p90 = np.quantile(heldout, [0.5, 0.9])
    if p50 > 1.5 or p90 > 2.5 or max(heldout) > 4.0:
        return None
    params = fit_parameters(aims, measured)
    hull = ConvexHull(aims)
    return {
        "schema": "gimbal_optically_fitted_axes.v1",
        "provenance": "stationary_direct_camera_rotations",
        "parameters": params.tolist(),
        "domain": aims[hull.vertices].tolist(),
        "leave_one_aim_out_median_deg": float(p50),
        "leave_one_aim_out_p90_deg": float(p90),
        "leave_one_aim_out_max_deg": float(max(heldout)),
        "angle_count": len(aims),
        "frame_ids": [p["capture_id"] for p in poses.values()],
        "neutral_capture_id": poses[(0, 0)]["capture_id"],
    }


def response_rotation(response, aim):
    if not response or response.get("schema") != "gimbal_optically_fitted_axes.v1":
        return None
    params = np.asarray(response["parameters"], float)
    polygon = np.asarray(response["domain"], float)
    q = np.asarray(aim, float)
    if (
        q.shape != (2,)
        or params.shape != (6,)
        or polygon.ndim != 2
        or polygon.shape[1] != 2
        or len(polygon) < 3
        or not all(np.isfinite(v).all() for v in (q, polygon, params))
        or np.linalg.matrix_rank(polygon - polygon.mean(axis=0)) < 2
    ):
        return None
    bounds = ConvexHull(polygon).equations
    if np.max(bounds[:, :2] @ q + bounds[:, 2]) > 1e-7:
        return None
    return predicted(params, q.reshape(1, 2)).as_matrix()[0].tolist()
