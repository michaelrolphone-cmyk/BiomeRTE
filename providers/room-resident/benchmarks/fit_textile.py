"""Offline weighted fit of a coupled textile law to coupon measurements.

See TEXTILE_MATERIALS.md. Histories also require SciPy and Node.
"""
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from textile_materials import MATERIALS, check_response, compose, finite, require, symmetric, vector


def design(x, compression=None):
    """Columns for diagonal and cross terms, then optional cubic coefficients."""
    u,v,s = x
    a,b,c = [e*k if e < 0 else e for k,e in zip(compression or [1]*3,x)]
    rows = np.array([[a,0,0,v,s,0], [0,b,0,u,0,s], [0,0,c,0,u,v]], dtype=float)
    return rows if compression is None else np.column_stack([rows, np.diag(np.power(x,3.0))])


def fit_group(samples, mode, response):
    membrane = mode == 'membrane'
    rows, targets, held = [], [], []
    for sample in samples:
        x = sample['strain' if membrane else 'curvaturePerM']
        y = sample['resultantNPerM' if membrane else 'momentN']
        sigma = sample['sigma']
        require(all(vector(a,3) for a in (x,y,sigma)) and min(sigma)>0,
                'Each sample needs three inputs, outputs and positive standard uncertainties')
        rows.extend(design(x,response['compression'] if membrane else None)/np.array(sigma)[:,None])
        targets.extend(np.divide(y,sigma))
        held.extend([sample.get('holdout', False)]*3)
    require(rows and all(type(v) is bool for v in held), 'Supply sample rows and boolean holdout flags')
    rows, targets, held = map(np.asarray, (rows, targets, held))
    train, target = rows[~held], targets[~held]
    # Equilibrate columns before checking identifiability. In particular, small
    # strains alone cannot separate linear and cubic response coefficients.
    scale = np.linalg.norm(train, axis=0)
    require(np.all(scale>0) and np.linalg.matrix_rank(train/scale)==len(scale),
            f'Insufficient independent {mode} measurements for the requested coefficients')
    best = None
    # Only three nonnegative parameters. Solve all active faces exactly.
    for free in product((False, True),repeat=3 if membrane else 0):
        active = np.array([True]*6+list(free))
        weights = np.zeros(len(scale))
        weights[active] = np.linalg.lstsq((train/scale)[:,active],target,rcond=None)[0]/scale[active]
        if np.any(weights[6:]<0):
            continue
        loss = np.linalg.norm(train@weights-target)
        if best is None or loss < best[0]:
            best = loss, weights
    weights = best[1]
    response[mode] = symmetric(*weights[:6].tolist())
    if membrane:
        response['hardening'] = weights[6:].tolist()
    # Reject invalid bases explicitly. Do not silently regularize a bad fit.
    check_response(response)
    error = rows@weights-targets
    def residuals(mask):
        return dict(components=int(mask.sum()),
                    rmsSigma=float(np.sqrt(np.mean(error[mask]**2))) if mask.any() else None)
    return dict(train=residuals(~held), holdout=residuals(held),
                condition=float(np.linalg.cond(train/scale)))


def fit_histories(histories, response):
    """Identify the scalar history parameters at fixed instantaneous C, h.

    The Python evaluator exists only to fit measured histories offline. Check
    the final result against the actual JS shell, including state evolution.
    """
    from scipy.optimize import least_squares
    require(isinstance(histories, list) and histories, 'Supply dated loading histories')
    series = []
    for history in histories:
        require(isinstance(history, dict), 'Histories must be objects')
        test = history.get('holdout', False)
        samples = history.get('samples')
        require(isinstance(samples, list) and samples, 'Each history needs samples')
        for row in samples:
            require(isinstance(row, dict) and finite(row.get('timeS')) and all(vector(row.get(k), 3) for k in
                    ('strain', 'resultantNPerM', 'sigma')) and min(row['sigma']) > 0,
                    'Supply time in seconds, strain, resultants and positive uncertainties')
            u, v, g = row['strain']
            require(1+u > 0 and (1+u)*(1+v) > abs(g), 'Strain metric must be positive definite')
        dt = np.diff([0]+[s['timeS'] for s in samples])
        require(np.all(dt > 0), 'Use strictly increasing times after initial equilibrium at t=0')
        strain = np.array([s['strain'] for s in samples])
        observed = np.array([s['resultantNPerM'] for s in samples])
        sigma = np.array([s['sigma'] for s in samples])
        series.append((test, dt, strain, observed, sigma))
    train = [s for s in series if not s[0]]
    require(train, 'At least one training history is required')

    C = np.array(response['membrane'])
    reduced = np.diag(C)*(np.array(response['compression'])-1)
    h = np.array(response['hardening'])

    def elastic(e):
        return e@C.T + np.minimum(e, 0)*reduced + h*e**3

    def predict(x, dt, e):
        fraction, tau, eta = x
        # Stresses use the incoming q. The committed endShell state drives
        # the next reading. Use the actual intervals, even for irregular data.
        q = np.zeros_like(e, dtype=float)
        alpha = -np.expm1(-dt/tau)
        for i in range(1, len(e)):
            q[i] = q[i-1]+alpha[i-1]*(e[i-1]-q[i-1])
        rate = np.diff(e, axis=0, prepend=np.zeros((1, 3)))/dt[:, None]
        return (1-fraction)*elastic(e) + fraction*elastic(e-q) + eta*(rate@C.T)

    def residual(x):
        return np.concatenate([((predict(x, dt, e)-y)/sigma).ravel()
                               for _, dt, e, y, sigma in train])

    span = max(dt.sum() for _, dt, *_ in train)
    shortest = min(dt.min() for _, dt, *_ in train)
    starts = np.geomspace(shortest, span, 4)
    fits = [least_squares(residual, [.25, tau, 0], x_scale='jac',
                          bounds=([0, 0, 0], [.9, np.inf, np.inf])) for tau in starts]
    successful = [result for result in fits if result.success]
    require(successful, 'History fit failed to converge')
    best = min(successful, key=lambda r: r.cost)
    scale = np.linalg.norm(best.jac, axis=0)
    require(np.all(scale > 0) and np.linalg.matrix_rank(best.jac/scale) == 3,
            'More independent ramps, reversals and holds are needed to identify the response')
    fields = ['relaxationFraction', 'relaxationTime', 'viscosity']
    response.update(zip(fields, best.x.tolist()))
    check_response(response)

    script = Path(__file__).with_name('textile_history.mjs')
    replay = json.loads(subprocess.check_output(['node', str(script)],
        input=json.dumps(dict(response=response, histories=histories)), text=True))
    diagnostics = []
    for history, record, (_, dt, e, y, sigma) in zip(histories, replay, series):
        force = np.array(record['resultants'])
        require(np.allclose(force, predict(best.x, dt, e), rtol=1e-10, atol=1e-9),
                'Offline response differs from browser history')
        diagnostics.append(dict(swatch=history['swatch'], holdout=history.get('holdout', False),
                                components=int(y.size), rmsSigma=float(np.sqrt(np.mean(((force-y)/sigma)**2))),
                                energyJm2=record['energyJm2']))
    # Local linearized covariance assumes independent supplied standard errors.
    # No symmetric uncertainty for an active constraint or a singular design.
    _, s, vt = np.linalg.svd(best.jac/scale, full_matrices=False)
    std = np.linalg.norm(vt.T/s, axis=1)/scale
    return dict(traces=diagnostics, condition=float(s[0]/s[-1]),
                activeBounds=[f for f, active in zip(fields, best.active_mask) if active],
                conditionalStd=None if best.active_mask.any() else dict(zip(fields, std.tolist())))


def fit(data):
    properties = deepcopy(MATERIALS[data['base']])
    require(isinstance(data['source'],str) and data['source'].strip(), 'Record the measurement source')
    # Prevent swatch leakage across different test groups as well as
    # within each time series. Preserve legacy anonymous static inputs.
    splits = {}
    for kind in ('membrane', 'bending', 'histories'):
        records = data.get(kind, [])
        require(isinstance(records, list), f'Expected a list for {kind}')
        for record in records:
            require(isinstance(record, dict), 'Expected a measurement record')
            if kind != 'histories' and 'swatch' not in record:
                continue
            name = record.get('swatch')
            test = record.get('holdout', False)
            require(isinstance(name, str) and name.strip() and type(test) is bool,
                    'Supply a swatch ID and boolean holdout flag')
            require(splits.setdefault(name.strip(), test) == test,
                    'Never split a swatch across train and holdout')
    response = properties['response']
    # A new tensile or timed calibration must not silently inherit
    # another specimen's measured cyclic response.
    if 'membrane' in data or 'histories' in data:
        response.pop('tensileSoftening', None)
    reports = {}
    for mode in ('membrane','bending'):
        if mode in data:
            reports[mode] = fit_group(data[mode], mode, response)
    inferred = list(reports)
    if 'histories' in data:
        reports['histories'] = fit_histories(data['histories'], response)
        inferred.extend(['relaxationFraction', 'relaxationTime', 'viscosity'])
    require(reports, 'Supply membrane, bending or history measurements')
    if 'membrane' in reports:
        inferred.append('hardening')
    properties.update(name=data['name'],provenance=dict(default='assumed',inferred=inferred,
        source=data['source'],uncertainty='Weighted by supplied standard uncertainties. See fit residuals.'))
    return dict(supply=dict(kind='panel', material=data['name'], properties=compose(data['name'],properties)),
                diagnostics=reports)


if __name__=='__main__':
    print(json.dumps(fit(json.load(sys.stdin)),indent=2,allow_nan=False))
