"""Qualified camera intrinsics and mechanical response for one enrolled imaging mode."""
import json
from pathlib import Path

from vision_config import atomic_json


def capture_binding(model, packet):
    return dict(model_id=model["model_id"], receiver_id=packet["receiver_id"],
                camera_id=packet.get("camera_id"), width=packet["width"], height=packet["height"],
                image_mode="native_first_dma_jpeg", boot_id=packet["boot_id"],
                # This firmware does not report its imager window. Limit reuse to the
                # same enrolled boot and resolution when no geometry identity is present.
                camera_geometry=packet.get("camera_geometry"))


def load_qualified(state, binding):
    path = Path(state) / "gimbal-capture-calibration.json"
    try:
        profile = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return {}
    if (profile.get("schema") != "rover.gimbal-capture-calibration/1" or
            profile.get("binding") != binding or profile.get("validation", {}).get("status") != "qualified"):
        return {}
    return profile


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
