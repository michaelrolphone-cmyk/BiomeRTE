"""Qualified camera intrinsics and mechanical response for one enrolled imaging mode."""
import json
from pathlib import Path

from vision_config import atomic_json


def capture_binding(model, packet):
    from rover_gimbal import projection
    mount = model["gimbal"]
    optical_head = dict(projection(mount), model_revision=model["revision"],
                        pivot_body_m=mount["pivot_body_m"], tilt_axis_from_pan_m=mount["tilt_axis_from_pan_m"],
                        lidar_from_tilt_m=mount["lidar_from_tilt_m"])
    return dict(model_id=model["model_id"],head_mount=optical_head,receiver_id=packet["receiver_id"],
                camera_id=packet.get("camera_id"), width=packet["width"], height=packet["height"],
                image_mode="native_first_dma_jpeg", boot_id=packet["boot_id"],
                # The current sender omits the physical sensor/window signature. A new
                # boot requires a new independent image check before a saved prior is active.
                camera_geometry=packet.get("camera_geometry"))


def load_qualified(state, binding):
    path = Path(state) / "gimbal-capture-calibration.json"
    try:
        profile = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return {}
    if (profile.get("schema") != "rover.gimbal-capture-calibration/1" or
            profile.get("validation", {}).get("status") != "qualified"):
        return {}
    saved = profile.get("binding") or {}
    if saved == binding:
        return profile
    optical = lambda scope: {k:v for k,v in scope.items() if k not in ("head_mount","boot_id")}
    if optical(saved) != optical(binding) or not saved.get("boot_id") or not binding.get("boot_id"):
        return {}
    # Translating the mounted head cannot change focal length. Mechanical angle
    # interpolation is separately scoped to its calibrated axes and mount revision.
    reusable = profile if saved.get("head_mount") == binding.get("head_mount") else dict(profile,head_response=None)
    if saved["boot_id"] == binding["boot_id"]:
        return reusable
    return dict(reusable,requires_current_validation=True) if reusable.get("intrinsics") else {}


def save_qualified(state, binding, validation, *, intrinsics=None, head_response=None):
    """Called only after independent held-out image validation, never by a single sweep fit."""
    if (validation.get("status") != "qualified" or not validation.get("evidence")
            or not binding.get("receiver_id") or not binding.get("camera_id") or not binding.get("boot_id")):
        raise ValueError("qualified_enrolled_evidence_required")
    if intrinsics and (intrinsics.get("width"),intrinsics.get("height")) != (binding["width"],binding["height"]):
        raise ValueError("optical_calibration_size_mismatch")
    if not intrinsics and not head_response:
        raise ValueError("empty_capture_calibration")
    profile = dict(schema="rover.gimbal-capture-calibration/1", binding=binding, validation=validation,
                   intrinsics=dict(intrinsics,validated=True) if intrinsics else None, head_response=head_response)
    atomic_json(Path(state) / "gimbal-capture-calibration.json",profile)
    return profile


class CaptureEstimator:
    """Share one solver and its extracted features between prior validation and fitting."""
    def __init__(self, state, binding, *, dense=False):
        from visual_gimbal_rotation import VisualGimbalRotation
        profile = load_qualified(state,binding)
        self.candidate = profile if profile.get("requires_current_validation") else None
        active = {} if self.candidate else profile
        self.solver = VisualGimbalRotation(binding["width"],binding["height"],
                                           intrinsics=active.get("intrinsics"),response=active.get("head_response"),
                                           **({"dense":True} if dense else {}))
        self.prior_response = active.get("head_response") is not None
        self.validation = None

    def add_view(self, *args, **kwargs):
        return self.solver.add_view(*args,**kwargs)

    def solve(self):
        if self.candidate:
            check = self.solver.validate_saved_optics(self.candidate["intrinsics"],self.candidate.get("head_response"))
            self.validation = dict(check,original_binding=self.candidate["binding"])
            if check["status"] == "collecting":
                return dict(status="awaiting_current_optics_check",solved_views=0,prior_validation=self.validation)
            # Qualified installs the validated existing lens. A rejected prior leaves
            # the solver free to estimate new intrinsics from these same photographs.
            self.candidate = None
        summary = self.solver.solve()
        return dict(summary,prior_validation=self.validation) if self.validation else summary

    def rotation_for(self, *angles):
        if self.candidate:
            return None
        value = self.solver.rotation_for(*angles)
        if self.validation and value:
            return dict(value,current_optics_validation=self.validation)
        return value
