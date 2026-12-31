"""Clocks and physical identity through native sensing and model projection."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import appearance
import articulation
import performance
from world import World


class TactileProvenance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = World(Path(tmp.name) / 'room.sqlite', 100, silk=True)
        self.addCleanup(self.w.db.close)
        state = self.w.snapshot(100)
        xyz = [0., 0., 0.]
        self.report = dict(
            physicalEpoch=state['physicalEpoch'], capturedAt=100.,
            positions={k: xyz for k in ('Pelvis', 'Head', 'HandL', 'HandR', 'FootL', 'FootR')},
            rotations={'Head': [0, 0, 0, 1]}, localRotations={}, progress=0, localPelvis=xyz,
            nativeControls={k: [0] * len(v) for k, v in performance.AXES.items()},
            tactile=dict(status='measured', contacts=[]))
        self.packet = dict(articulation=self.report, clock=state['clock'],
                           actionId=state['actionId'], revision=state['roomRevision'], outfit=state['outfit'])

    def view(self, now):
        return articulation.model_view(self.w.appearance(now)['articulation'])

    def test_age_uses_measurement_time_without_refreshing_contact(self):
        self.assertTrue(appearance.receive(self.w, self.packet, 100.25))
        accepted = deepcopy(self.w.articulation_observation)
        for now in (101, 401):
            body = self.view(now)
            self.assertEqual(body['physicalEpoch'], self.report['physicalEpoch'])
            for key in ('clock', 'revision', 'actionId'):
                self.assertEqual(body[key], self.packet[key])
            self.assertEqual(body['observedAt'], 100.25)
            self.assertEqual(body['capturedAt'], 100.)
            self.assertEqual(body['measurementAgeSeconds'], now - 100.)
            self.assertEqual(body['receiptAgeSeconds'], now - 100.25)
            self.assertEqual(body['ageSeconds'], now - 100.25)
            self.assertEqual(body['tactile']['contacts'], [])
            self.assertIsNone(body['tactile']['force'])
        self.assertEqual(accepted, self.w.articulation_observation)
        self.assertIsNone(self.w.s['activity'])

    def test_old_epoch_and_delayed_or_invalid_timestamps_cannot_replace_receipt(self):
        self.assertTrue(appearance.receive(self.w, self.packet, 100.25))
        accepted = self.w.articulation_observation
        for stamp in (100., 99., 102., False, None, float('nan')):
            self.report['capturedAt'] = stamp
            self.assertFalse(appearance.receive(self.w, self.packet, 100.5))
            self.assertIs(self.w.articulation_observation, accepted)
        self.report['capturedAt'] = 100.375
        self.w.s['physicalEpoch'] = 'replacement'
        self.assertFalse(appearance.receive(self.w, self.packet, 100.5))
        self.assertNotEqual(self.view(101)['status'], 'measured')
        self.w.s['lastArticulation'] = dict(measurement=accepted)
        historical = self.view(110)
        self.assertIn('last measured operation', historical['status'])
        self.assertEqual(historical['receipt']['physicalEpoch'], self.report['physicalEpoch'])
        self.assertEqual(historical['receipt']['measurementAgeSeconds'], 10.)
        self.assertNotIn('measurementAgeSeconds', accepted)

    def test_old_sender_has_no_invented_measurement_clock(self):
        del self.report['capturedAt'], self.report['physicalEpoch']
        self.assertTrue(appearance.receive(self.w, self.packet, 100.25))
        body = self.view(101)
        self.assertEqual(body['receiptAgeSeconds'], .75)
        self.assertNotIn('capturedAt', body)
        self.assertNotIn('measurementAgeSeconds', body)
