"""Measured discrepancies and numerical controls for textile calibration."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import unittest

import textile_materials as tm

ROOT = Path(__file__).resolve().parents[1]

try:
    import numpy as np
    from benchmarks.fit_textile import fit
    from benchmarks.textile_history import HOLD, fit_holds, force_curve, hold_response, cycle_intervals, cycle_summary
except ModuleNotFoundError as exc:
    if exc.name not in ('numpy', 'scipy'):
        raise
    np = None


def run_node(script, *args, payload=None):
    return subprocess.check_output(['node', 'benchmarks/'+script+'.mjs', *args],
                                   cwd=ROOT, text=True, input=json.dumps(payload))


class FixtureTests(unittest.TestCase):
    def test_rigidity_units_and_held_out_twills(self):
        rows = list(map(json.loads, run_node('textile_cantilever', 'methods').splitlines()))
        self.assertEqual(len(rows), 12)
        for row in rows[:4]:
            self.assertEqual(round(row['fromLengthMicroNm'], 1), row['fastMicroNm'])
        for row in rows[4:]:
            self.assertEqual(row['lengthSource'], 'derived from FAST')
            self.assertAlmostEqual(row['fromLengthMicroNm'], row['fastMicroNm'])
        self.assertAlmostEqual(rows[4]['kesLengthMm'], 23.015409, places=5)

    def test_discrete_jaw_energy_and_convergence(self):
        rows = list(map(json.loads, run_node('textile_cantilever', 'boundary').splitlines()))
        self.assertEqual(len(rows), 48)
        for i in range(0, len(rows), 6):
            errors = []
            for r in rows[i:i+6]:
                errors.append(abs(r['continuumDeg']-r['discreteDeg']))
                self.assertLess(abs(r['membraneJ']), 1e-25)
                self.assertLess(abs(r['bendingErrorJ'])+abs(r['gravityErrorJ']), 1e-18)
            self.assertEqual(errors, sorted(errors, reverse=True))
            self.assertLess(errors[-1], errors[-2]*.26)

    def test_unmodelled_hysteresis_is_visible(self):
        for row in map(json.loads, run_node('textile_calibration').splitlines()):
            for axis, q in enumerate(row['directions']):
                gaps = q['heldOut']
                self.assertAlmostEqual(gaps['modelLostWorkJm2'], 0.)
                self.assertAlmostEqual(gaps['bendingGapN'], tm.KES[row['name']]['twoHB'][axis]*.01)
                self.assertEqual(gaps['modelGaps'], [0, 0, 0])
                self.assertGreater(gaps['lostWorkJm2'], 0.)


@unittest.skipIf(np is None, 'Offline fitting requires SciPy and NumPy')
class HistoryTests(unittest.TestCase):
    def test_independent_plate_equilibrium(self):
        from benchmarks.textile_plate import compare
        rows = list(compare(None))
        self.assertEqual(len(rows), 8)
        for row in rows:
            self.assertLess(row['relativeResidual'], 1e-10)
        self.assertAlmostEqual(rows[0]['linearDeg'], 1.18140423)

    def setUp(self):
        self.material = deepcopy(tm.MATERIALS['cotton']['response'])
        self.material.update(relaxationFraction=.28, relaxationTime=.41, viscosity=.012)
        self.input = dict(name='numerical control', base='cotton', source='synthetic',
                          histories=[self.trace('slow', .2, False), self.trace('fast', .03, True)])

    def trace(self, swatch, dt, holdout):
        # Actual browser material. Two amplitudes, hold and unload, with a
        # reversal through compression and coupling between all directions.
        samples = [dict(timeS=(i+1)*dt, strain=[e, -.3*e, .2*e], sigma=[.1]*3)
                   for i, e in enumerate([.03, .06, .06, .06, .02, 0, -.01, .05, .05, 0])]
        history = dict(swatch=swatch, holdout=holdout, samples=samples)
        result = json.loads(run_node('textile_history', payload=dict(
            response=self.material, histories=[history])))[0]
        for sample, stress in zip(samples, result['resultants']):
            sample['resultantNPerM'] = stress
        return history

    def test_identify_history_using_actual_browser_shell(self):
        out = fit(self.input)
        diag = out['diagnostics']['histories']
        self.assertEqual(diag['activeBounds'], [])
        for k in ('relaxationFraction', 'relaxationTime', 'viscosity'):
            self.assertAlmostEqual(out['supply']['properties']['response'][k], self.material[k])
            self.assertGreater(diag['conditionalStd'][k], 0)
        for result in diag['traces']:
            self.assertLess(result['rmsSigma'], 1e-8)
            e = result['energyJm2']
            self.assertGreater(e['viscosity'], 0)
            self.assertGreater(e['relaxation'], 0)
            self.assertAlmostEqual(e['work'], e['stored']+e['viscosity']+e['relaxation']+e['residual'])
        # A wrong held-out measurement must affect only its own diagnostics.
        self.input['histories'][1]['samples'][0]['resultantNPerM'][0] += 100
        changed = fit(self.input)
        self.assertEqual(out['supply'], changed['supply'])
        self.assertGreater(changed['diagnostics']['histories']['traces'][1]['rmsSigma'], 1.)

    def test_bad_histories_rejected(self):
        for change in [dict(timeS=0), dict(strain=[0, 0, 1.01]), dict(sigma=[0, .1, .1])]:
            data = deepcopy(self.input)
            data['histories'][0]['samples'][0].update(change)
            with self.assertRaises(ValueError):
                fit(data)
        data = deepcopy(self.input)
        data['histories'][0]['samples'] = data['histories'][0]['samples'][:1]
        with self.assertRaises(ValueError):
            fit(data)
        with self.assertRaisesRegex(ValueError, 'Never split'):
            fit(dict(self.input, membrane=[dict(swatch=' fast ')]))
        self.input['histories'][1]['swatch'] = 'slow'
        with self.assertRaises(ValueError):
            fit(self.input)

    def test_measured_holdout_never_used_to_fit(self):
        x = [.3e3, .5e3, 1e5, 1e5, 0., 3.]
        np.testing.assert_allclose(hold_response(x, 10)[:, 1:], 100.)
        for obs in HOLD.values():
            a = fit_holds(obs)
            mutated = deepcopy(obs)
            mutated[15][0][0] *= 1.5
            b = fit_holds(mutated)
            self.assertEqual(a['holdoutPredicted'], b['holdoutPredicted'])
            self.assertNotEqual(a['holdoutMeasured'], b['holdoutMeasured'])

    def test_signed_work_and_invalid_recovery(self):
        y = np.array([100., 110., 120., 110., 100.])
        f = np.array([0., 2., 3., 1., -1.])
        cycle = cycle_summary(f, y, 0, 2, 4, 100.)
        self.assertAlmostEqual(cycle['loadingMilliJ'], 35.)
        self.assertAlmostEqual(cycle['returnedMilliJ'], 20.)
        self.assertAlmostEqual(cycle['zeroCrossingPercent'], 5.)
        self.assertIsNone(cycle_summary(-f, y, 0, 2, 4, 100.)['returnedPercent'])

    def test_cyclic_filter_agrees_with_shell(self):
        v = np.tile([.01, .02, .05, .02, 0], 5)
        self.assertEqual(len(cycle_intervals(v)), 5)
        with self.assertRaises(ValueError):
            cycle_intervals(v[:10])
        self.material['viscosity'] = 0
        self.material['compression'][0] = .5
        h = dict(samples=[dict(timeS=(i+1)*.1, strain=[e, 0, 0]) for i, e in enumerate(v)])
        shell = json.loads(run_node('textile_history', payload=dict(
            response=self.material, histories=[h])))[0]
        expected = force_curve(v, .1, [self.material['membrane'][0][0], self.material['hardening'][0],
                                      .28, .41])
        np.testing.assert_allclose(expected, np.array(shell['resultants'])[:, 0], atol=1e-9)
