"""Build a settled range frame from repeat measurements in the optical frame."""
import numpy as np

from local_lidar_slam import plane_normals


def range_evidence(frame, proof):
    from stationary_zone_consensus import update_zone_evidence
    state, selection = update_zone_evidence(frame.get("zone_evidence",{}), proof["head_tick"], proof["depths"])
    rays = {**frame.get("zone_rays",{}), **proof["rays"]}
    mount = np.asarray(proof["head_mount"])
    zones = sorted(int(zone) for zone,selected in selection.items() if selected["axial_z_m"] is not None)
    points = [mount[:3,:3] @ (np.asarray(rays[str(z)]) * selection[str(z)]["axial_z_m"]) + mount[:3,3]
              for z in zones]
    normals = plane_normals(points,zones,[proof["side"]]*len(zones),["front"]*len(zones))
    return dict(frame, zones=zones, ends=[p.tolist() for p in points], origins=[mount[:3,3].tolist() for _ in zones],
                normals=normals.tolist(), zone_evidence=state, zone_selection=selection, zone_rays=rays,
                head_mount=proof["head_mount"], camera_rotation=proof.get("camera_rotation"),
                angular_status=proof["angular_status"],
                last_fill_monotonic_us=proof["head_tick"])

