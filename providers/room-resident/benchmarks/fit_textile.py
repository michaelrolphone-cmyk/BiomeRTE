"""Offline weighted fit of a coupled textile law to coupon measurements.

See TEXTILE_MATERIALS.md. NumPy is used only by the offline fitter.
"""
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from textile_materials import MATERIALS, check_response, compose, require, symmetric, vector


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


def fit(data):
    properties = deepcopy(MATERIALS[data['base']])
    require(isinstance(data['source'],str) and data['source'].strip(), 'Record the measurement source')
    response = properties['response']
    reports = {}
    for mode in ('membrane','bending'):
        if mode in data:
            reports[mode] = fit_group(data[mode], mode, response)
    require(reports, 'Supply membrane or bending measurements')
    inferred = list(reports)
    if 'membrane' in reports:
        inferred.append('hardening')
    properties.update(name=data['name'],provenance=dict(default='assumed',inferred=inferred,
        source=data['source'],uncertainty='Weighted by supplied standard uncertainties. See fit residuals.'))
    return dict(supply=dict(kind='panel', material=data['name'], properties=compose(data['name'],properties)),
                diagnostics=reports)


if __name__=='__main__':
    print(json.dumps(fit(json.load(sys.stdin)),indent=2,allow_nan=False))
