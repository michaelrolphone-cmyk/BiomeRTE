"""Local appearance checks and pre-diffusion guidance from the recorded face rig.

Scores describe visual agreement, not biometric identity. No generated frame
is pasted onto the movie. Only comparable, visible faces can exchange detail.
"""
from dataclasses import dataclass
import io
import json
import zipfile

import numpy as np
from PIL import Image, ImageFilter, ImageStat


# Coordinates in interocular distances, with the eye midpoint as origin.
_SIZE = (96, 80)
_ORIGIN = np.array([48., 32.])
_SPAN = 50.
_Y, _X = np.indices(_SIZE[::-1])
_X = (_X + .5 - _ORIGIN[0]) / _SPAN
_Y = (_Y + .5 - _ORIGIN[1]) / _SPAN


@dataclass(frozen=True)
class _View:
    matrix: np.ndarray
    mask: np.ndarray
    angle: np.ndarray
    rank: float


def _view(doc, size, depth):
    joints = doc['joints']  # Direct projection only. Mirror depth is the glass.
    width, height = doc['width'], doc['height']
    if min(width, height) <= 0 or depth.size != (width, height) or depth.mode not in ('I', 'I;16'):
        return None
    points = [joints[name] for name in ('EyeR', 'EyeL', 'Nose')]
    if not all(p.get('inFrame') for p in points):
        return None
    xy = np.array([p['pixel'] for p in points], dtype=float)
    distances = np.array([p['distanceMetres'] for p in points], dtype=float)
    if (xy.shape != (3, 2) or not np.isfinite(xy).all() or (xy < 0).any()
            or (xy >= (width, height)).any() or distances.shape != (3,)
            or not np.isfinite(distances).all() or min(distances) <= 0):
        return None

    # inFrame is a frustum test. The depth shader and the rig both report
    # distance along the camera ray. Allow a small gap at the eyelids.
    front = np.asarray(depth)[xy[:, 1].astype(int), xy[:, 0].astype(int)] / 1000.
    if np.max(np.abs(front - distances)) > .022:
        return None
    scaled = xy * (np.asarray(size) / (width, height))
    right, left, nose = scaled
    mid = (right + left) / 2
    dx, dy = left - right
    span = float(np.hypot(dx, dy))
    if span < 12:
        return None
    basis = np.array([[dx, -dy], [dy, dx]])
    angle = (nose - mid) @ basis / span**2
    # Reject reversed eye order (back of the head), profiles and foreshortening.
    if (abs(angle[0]) > .28 or not .15 < angle[1] < .80
            or abs(distances[0] - distances[1]) > .043
            or distances[2] > distances[:2].mean() + .008):
        return None
    matrix = np.eye(3)
    matrix[:2, :2] = basis / _SPAN
    matrix[:2, 2] = mid - matrix[:2, :2] @ _ORIGIN

    # Exclude the lips, eyes and moving brows from the guidance. Feather
    # inward and check the depth in BOTH views, including between landmarks.
    radius = (_X / .90)**2 + ((_Y - .05) / .68)**2
    mask = np.clip(4 * (1 - radius), 0, 1)
    eye = ((np.abs(_X) - .5) / .35)**2 + ((_Y + .07) / .27)**2
    mask *= np.clip(2 * (eye - 1), 0, 1)
    lip = joints.get('Face000', {})
    lip_y = .69
    if lip.get('inFrame'):
        pos = np.array(lip['pixel']) * (np.asarray(size) / (width, height))
        lip_y = min(lip_y, float((pos - mid) @ basis[:, 1] / span**2) - .04)
    mask *= np.clip((lip_y - _Y) * 9, 0, 1)
    to_depth = np.diag([width / size[0], height / size[1], 1.]) @ matrix
    sample = depth.transform(_SIZE, Image.Transform.AFFINE, to_depth[:2].ravel())
    metres = np.asarray(sample) / 1000.
    visible = (metres >= min(distances) - .012) & (metres <= max(distances) + .05)
    mask *= np.asarray(Image.fromarray(visible.astype('uint8')).filter(ImageFilter.MinFilter(3)))
    if mask.sum() < 900:
        return None
    rank = span * mask.mean() / (1 + 3 * abs(angle[0]) + abs(angle[1] - .45))
    return _View(matrix, mask, angle, float(rank))


def read_views(archive_path, indices, size):
    """Read only the requested poses. Missing depth or landmarks disable face transfer."""
    views = dict.fromkeys(indices)
    with zipfile.ZipFile(archive_path) as archive:
        for i in views:
            try:
                doc = json.loads(archive.read(f'pose/{i:06d}.json'))
                if doc.get('frame') != i or not doc.get('joints'):
                    continue
                with Image.open(io.BytesIO(archive.read(f'depth-mm/{i:06d}.png'))) as depth:
                    views[i] = _view(doc, size, depth)
            except (KeyError, TypeError, ValueError, OSError, AttributeError, OverflowError):
                # Optional evidence must not be guessed from a reflected face.
                continue
    return views


def choose_reference(views):
    """Prefer the largest clearly visible frontal view. Ties favor the first frame."""
    return max(views, key=lambda i: views[i].rank if views[i] is not None else 0.)


def _overlap(view, reference_view):
    if view is None or reference_view is None:
        return None
    if np.max(np.abs(view.angle - reference_view.angle)) > .19:
        return None
    mask = np.minimum(view.mask, reference_view.mask)
    return mask if mask.sum() >= 750 else None


def _aligned(image, view, blur):
    tile = image.convert('RGB').transform(_SIZE, Image.Transform.AFFINE,
            view.matrix[:2].ravel(), resample=Image.Resampling.BILINEAR)
    return np.asarray(tile.filter(ImageFilter.GaussianBlur(blur)), dtype=np.float32)


def guide(source, reference_source, reference_output, view, reference_view, *, strong=False):
    """Adjust only the initial image. Keep current motion, lighting and expression."""
    mask = _overlap(view, reference_view)
    if mask is None:
        return source.convert('RGB')
    # Band-limit the detail added by the model relative to its own ray input.
    # This avoids transferring broad shading changes or individual noisy pixels.
    def detail(image):
        return _aligned(image, reference_view, .8) - _aligned(image, reference_view, 4.)
    change = np.clip(detail(reference_output) - detail(reference_source), -40., 40.)
    change *= mask[..., None] * (.8 if strong else .42)
    signed = Image.fromarray(np.rint(change + 128).astype('uint8'))
    restored = signed.transform(source.size, Image.Transform.AFFINE,
            np.linalg.inv(view.matrix)[:2].ravel(), resample=Image.Resampling.BILINEAR,
            fillcolor=(128, 128, 128))
    result = np.asarray(source.convert('RGB'), dtype=np.int16) + np.asarray(restored) - 128
    return Image.fromarray(np.clip(result, 0, 255).astype('uint8'))


def _sample(image):
    return np.asarray(image.convert('RGB').resize((64, 64), Image.Resampling.BOX), dtype=np.float32)


def quality(source, output):
    """Flag undecodable, wrong-size and blank images before using them as guides."""
    try:
        if output.size != source.size:
            raise ValueError('size')
        # Measure full-size RGB to avoid aliasing texture into an apparently
        # uniform image. Transparent pixels alone have no useful guide value.
        if 'A' in output.getbands() and not output.getchannel('A').getbbox():
            raise ValueError('transparent')
        contrast = float(max(ImageStat.Stat(output.convert('RGB')).stddev))
    except (OSError, ValueError, AttributeError):
        return dict(score=0., retry=True, invalid=True, reason='unreadable')
    blank = contrast < 1.
    return dict(score=0. if blank else 1., retry=blank, invalid=blank,
                reason='blank' if blank else 'usable', contrast=round(contrast, 3))


def compare(source, output, reference_source, reference_output, view, reference_view):
    """Compare the changes caused by diffusion, allowing for real scene motion."""
    metrics = quality(source, output)
    if metrics['invalid']:
        return metrics

    def drift(a, b, ref_a, ref_b):
        actual = b - ref_b
        expected = a - ref_a
        # Discount changes where the underlying scene also changed.
        return np.maximum(0, np.abs(actual - expected) - np.abs(expected))

    # Check diffuse shifts over patches. A few edges or a moving hand should
    # not trigger a retry when most of the scene remains consistent.
    error = drift(*map(_sample, (source, output, reference_source, reference_output)))
    tiles = error.reshape(8, 8, 8, 8, 3).mean(axis=(1, 3, 4))
    scene = float(np.percentile(tiles, 85))
    mask = _overlap(view, reference_view)
    face = None
    if mask is not None:
        error = drift(_aligned(source, view, 1.5), _aligned(output, view, 1.5),
                      _aligned(reference_source, reference_view, 1.5),
                      _aligned(reference_output, reference_view, 1.5))
        face = float(np.average(error.mean(axis=2), weights=mask))
    # Conservative heuristics in 8-bit channel levels. Return the underlying
    # measurements so the retry thresholds can be evaluated on actual shots.
    severity = max(scene / 66., (face or 0.) / 42.)
    retry = severity >= 1.
    reason = 'consistent'
    if retry:
        reason = 'face_drift' if (face or 0.) / 42. >= scene / 66. else 'scene_drift'
    metrics.update(score=round(1 / (1 + severity**2), 5), retry=retry, reason=reason,
                   sceneDrift=round(scene, 3), faceDrift=None if face is None else round(face, 3))
    return metrics
