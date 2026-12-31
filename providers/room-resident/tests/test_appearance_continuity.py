"""Synthetic RGB, camera projection and depth data. No identity model required."""
import io
import json
import unittest
import zipfile

import numpy as np
from PIL import Image

import appearance_continuity as continuity


SIZE = (200, 160)


def pose(x=100, span=60, angle=0):
    def point(dx, dy, distance=1.):
        u, v = span * np.cos(angle), span * np.sin(angle)
        return dict(inFrame=True, pixel=[2 * (x + u*dx - v*dy), 2 * (70 + v*dx + u*dy)],
                    distanceMetres=distance)
    return dict(EyeR=point(-.5, 0), EyeL=point(.5, 0), Nose=point(0, .45, .985),
                Face000=point(0, .72))


def views(rows):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as handle:
        for i, (joints, depth) in enumerate(rows):
            doc = dict(frame=i, width=400, height=320, joints=joints,
                       reflectedPoses=[dict(joints=pose())])
            handle.writestr(f'pose/{i:06d}.json', json.dumps(doc))
            if depth is not None:
                with handle.open(f'depth-mm/{i:06d}.png', 'w') as stream:
                    Image.fromarray(np.broadcast_to(depth, (320, 400)).astype('uint16')).save(stream, format='PNG')
    return continuity.read_views(archive, range(len(rows)), SIZE)


def texture(offset=0):
    y, x = np.indices(SIZE[::-1])
    scene = 115 + ((x - offset) // 12 + y // 15) % 2 * 20
    return Image.fromarray(np.stack([scene, scene - 18, scene - 8], axis=2).astype('uint8'))


def detail(scene):
    y, x = np.indices(SIZE[::-1])
    rgb = np.array(scene)
    rgb[(x // 4 + y // 4) % 2 == 1] += 44
    return Image.fromarray(rgb)


class Appearance(unittest.TestCase):
    def test_reference_uses_projected_size_and_angle_excluding_occlusions(self):
        blocked = np.full((320, 400), 1000)
        blocked[130:150, 120:175] = 750
        turned = pose()
        turned['EyeR'], turned['EyeL'] = turned['EyeL'], turned['EyeR']
        profile = pose()
        profile['Nose']['pixel'][0] += 48
        clipped = pose()
        clipped['EyeR']['inFrame'] = False
        result = views([(pose(span=35), 1000), (pose(), blocked), (turned, 1000),
                        (profile, 1000), (clipped, 1000), (pose(), 1000), (pose(span=9), 1000)])
        self.assertEqual([i for i, value in result.items() if value is not None], [0, 5])
        self.assertEqual(continuity.choose_reference(result), 5)

    def test_no_rig_no_depth_and_bad_geometry_abstain(self):
        broken = pose()
        broken['EyeL']['pixel'] = [float('nan'), 1.]
        result = views([({}, 1000), (pose(), None), (pose(), 0), (broken, 1000)])
        self.assertEqual(result, dict.fromkeys(range(4)))
        self.assertEqual(continuity.choose_reference(result), 0)
        src = texture()
        self.assertEqual(continuity.guide(src, src, detail(src), None, None).tobytes(), src.tobytes())
        metrics = continuity.compare(src, src, src, src, None, None)
        self.assertFalse(metrics['retry'])
        self.assertIsNone(metrics['faceDrift'])
        json.dumps(metrics, allow_nan=False)

    def test_opposing_head_angles_do_not_share_texture(self):
        left, right = pose(), pose()
        left['Nose']['pixel'][0] -= 22
        right['Nose']['pixel'][0] += 22
        a, b = views([(left, 1000), (right, 1000)]).values()
        self.assertIsNotNone(a)
        self.assertIsNotNone(b)
        src = texture()
        self.assertEqual(continuity.guide(src, src, detail(src), a, b).tobytes(), src.tobytes())
        self.assertIsNone(continuity.compare(src, src, src, src, a, b)['faceDrift'])

    def test_guidance_preserves_background_eyes_lips_and_foreground(self):
        blocked = np.full((320, 400), 1000)
        blocked[166:182, 300:316] = 600
        ref, current = views([(pose(x=70), 1000), (pose(x=130), blocked)]).values()
        self.assertIsNotNone(current)
        src, ref_src = texture(60), texture()
        before = src.tobytes()
        guided = continuity.guide(src, ref_src, detail(ref_src), current, ref)
        stronger = continuity.guide(src, ref_src, detail(ref_src), current, ref, strong=True)
        self.assertEqual(src.tobytes(), before)
        diff = np.abs(np.asarray(guided, int) - np.asarray(src))
        self.assertEqual(diff[:, :75].max(), 0)
        self.assertEqual(diff[:, 185:].max(), 0)
        self.assertEqual(diff[65:74, 96:105].max(), 0)  # right eye
        self.assertEqual(diff[65:74, 156:165].max(), 0)
        self.assertEqual(diff[114:].max(), 0)  # lips and jaw
        self.assertEqual(diff[85:89, 152:156].max(), 0)
        self.assertGreater(diff[77:97, 115:143].mean(), 1.)
        self.assertLessEqual(diff.max(), 17)
        self.assertGreater(np.abs(np.asarray(stronger, int) - np.asarray(src)).sum(), diff.sum())
        self.assertEqual(continuity.guide(src, ref_src, ref_src, current, ref).tobytes(), before)

    def test_light_and_motion_are_not_appearance_drift(self):
        ref, current = views([(pose(x=70), 1000), (pose(x=130, angle=.12), 1000)]).values()
        a, b = texture(), texture(60)
        lit = Image.fromarray(np.asarray(b) + 55)
        metrics = continuity.compare(lit, lit, a, a, current, ref)
        self.assertFalse(metrics['retry'])
        self.assertEqual(metrics['score'], 1.)
        self.assertEqual(metrics['faceDrift'], 0.)
        # A uniform exposure offset is not texture to transfer.
        brighter = Image.fromarray(np.asarray(a) + 30)
        self.assertEqual(continuity.guide(b, a, brighter, current, ref).tobytes(), b.tobytes())

    def test_face_drift_in_a_small_region(self):
        angle = .1
        ref, current = views([(pose(x=70), 1000), (pose(x=130, angle=angle), 1000)]).values()
        a, b = texture(), texture(60)
        changed = np.array(b)
        changed[37:110, 84:176] += 105
        bad = continuity.compare(b, Image.fromarray(changed), a, a, current, ref)
        self.assertTrue(bad['retry'])
        self.assertEqual(bad['reason'], 'face_drift')
        good = continuity.compare(b, b, a, a, current, ref)
        self.assertGreater(good['score'], bad['score'])
        self.assertFalse(good['retry'])

    def test_scene_and_blank_checks_without_landmarks(self):
        src = texture()
        shifted = Image.fromarray(np.asarray(src) + 94)
        drift = continuity.compare(src, shifted, src, src, None, None)
        self.assertEqual(drift['reason'], 'scene_drift')
        self.assertTrue(drift['retry'])
        for invalid in (Image.new('RGB', SIZE), Image.new('RGB', SIZE, 'white'), src.resize((16, 16)), None):
            metric = continuity.quality(src, invalid)
            self.assertTrue(metric['retry'])
            self.assertTrue(metric['invalid'])
            self.assertEqual(metric['score'], 0.)
            json.dumps(metric, allow_nan=False)
