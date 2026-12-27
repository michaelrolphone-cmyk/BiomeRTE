"""Measured axial stress relaxation and cyclic loading checks. No preset writes.

The studies have different specimens, fixtures and observables. Fit them
separately. Only a response reproducing the actual held-out measurements
would warrant further testing. Requires NumPy and SciPy offline.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from scipy.optimize import brentq, least_squares
from scipy.signal import find_peaks, lfilter


# Urbelis et al., Stress Relaxation of Clothing Fabrics and their Systems,
# Table 5. Each row: peak N/cm, retention % at 18, 180, 1800 s. Left and
# right entries are lengthwise and crosswise. Keep 15% out of the fit.
HOLD = {
    'A1': {
        10: [[1.2, 97, 93, 85], [1.5, 92, 90, 87]],
        20: [[6.8, 85, 80, 75], [9.0, 86, 83, 70]],
        15: [[2.3, 88, 84, 72], [2.7, 89, 85, 80]],
    },
    'A2': {
        10: [[6.7, 92, 80, 76], [2.4, 94, 90, 80]],
        20: [[50.2, 78, 73, 68], [14.7, 83, 78, 75]],
        15: [[21.3, 85, 80, 75], [6.5, 87, 81, 77]],
    },
}
SECONDS = np.array([18., 180., 1800.])
# Poincloux, doi:10.5281/zenodo.17075127, CC BY 4.0. Raw files are kept
# outside the repository. Check the exact inputs including their headers.
CYCLIC = {
    'clamped': ('7cd7ac0b92a9f22b568c4bf90aa59386862c7cf4eac78e45aed96830592734bf', 117.0, 5, 3),
    'sliding': ('8ff6d6980d5229558f0aea3df78b6c20b28e0828ff5677266960b42fa5f8d4d1', 53.13, 5, 3),
    # Poincloux, doi:10.5281/zenodo.17076152. First two fast cycles,
    # then 50 with a slow loading segment. No fit on those 50.
    'variable': ('bd9c59db5969640c417bdb7023af13abaa5892099a63853727071b48bea300e5', 215., 52, 2),
}


def branch(e, c, h):
    return e*(c + h*e*e)


def hold_response(x, percent):
    """Continuum limit of the Room memory update under a linear strain ramp."""
    cu, cv, hu, hv, fraction, tau = x
    out = []
    for c, h in [(cu, hu), (cv, hv)]:
        # Measured gauge starts at 2 N across 50 mm. Unknown preload dwell.
        # Assume the relaxing stress there is zero. Solve for prestrain.
        preload = 2/.05
        end = np.cbrt(preload/((1-fraction)*h)) if h else preload/((1-fraction)*c)
        e0 = brentq(lambda e: (1-fraction)*branch(e, c, h)-preload, 0, 2*end)
        delta = .01*percent*(1+e0)
        duration = .01*percent*220/(550/60)
        transient = delta*tau*(-np.expm1(-duration/tau))/duration
        equilibrium = (1-fraction)*branch(e0+delta, c, h)
        peak = equilibrium + fraction*branch(transient, c, h)
        held = equilibrium + fraction*branch(transient*np.exp(-SECONDS/tau), c, h)
        out.append([peak, *(100*held/peak)])
    return np.array(out)


def fit_holds(samples):
    def observations(percent):
        return np.array(samples[percent])*[100, 1, 1, 1]  # N/cm to N/m

    def relative(x, percent):
        return hold_response(x, percent)/observations(percent)-1

    def residual(x):
        return np.concatenate([relative(x, p).ravel() for p in [10, 20]])

    # Data cover 3 decades. Start at multiple time scales and report the
    # lowest residual. No invented noise distribution or error bars.
    fits = [least_squares(residual, [500, 500, 1e5, 1e5, .3, t], x_scale='jac',
                          bounds=([0, 0, 0, 0, 0, 0], [np.inf]*4+[.9, np.inf]))
            for t in SECONDS]
    fit = min((result for result in fits if result.success), key=lambda result: result.cost)
    x = fit.x
    return dict(cNPerM=x[:2].tolist(), hNPerM=x[2:4].tolist(), relaxationFraction=x[4],
                relaxationTimeS=x[5], trainRmsRelativePercent=100*np.sqrt(np.mean(fit.fun**2)),
                holdoutStrain=.15, holdoutMeasured=observations(15).tolist(),
                holdoutPredicted=hold_response(x, 15).tolist(),
                holdoutRelativePercent=(100*relative(x, 15)).tolist())


def force_curve(strain, dt, x):
    """Uniform sampling, no intercycle resets. Force integrated across width.

    This fits apparent specimen force coefficients in N, never N/m. Only
    end displacement is available here. Unknown local strain prevents a
    claim about the material matrix. The pre-update q drives shell stress,
    then endShell relaxes toward the current imposed strain.
    """
    c, h, fraction, tau = x
    alpha = -np.expm1(-dt/tau)
    q = lfilter([0., alpha], [1., alpha-1], strain)
    r = strain-q

    def law(e):
        # Compression multiplier is an assumption, common to both trials.
        return e*(np.where(e < 0, .5*c, c)+h*e*e)

    return (1-fraction)*law(strain)+fraction*law(r)


def work(force, height):
    # N mm = mJ, signed. Preserve load cell zero offsets and reversals.
    return float(np.sum(.5*(force[1:]+force[:-1])*np.diff(height)))


def cycle_intervals(height, count=5):
    # Half an excursion distinguishes a reversal from sensor jitter.
    prominence = np.ptp(height)/2
    peaks = find_peaks(height, prominence=prominence)[0]
    valleys = find_peaks(-height, prominence=prominence)[0]
    if len(peaks) != count or len(valleys) != count-1:
        raise ValueError(f'Expected {count} complete loading and unloading cycles')
    ends = np.r_[0, valleys, len(height)-1]
    # Clamped trace begins with a short lead-in to the first lower reversal.
    ends[0] = np.argmin(height[:peaks[0]])
    return list(zip(ends[:-1], peaks, ends[1:]))


def cycle_summary(force, y, start, peak, stop, length):
    loading = work(force[start:peak+1], y[start:peak+1])
    returned = -work(force[peak:stop+1], y[peak:stop+1])
    # First zero crossing on unloading. Do not extrapolate when the
    # measured force stays positive. Offsets and chatter affect this.
    idx = np.flatnonzero(force[peak:stop+1] <= 0)
    strain = None
    if len(idx) and idx[0] > 0:
        i = peak+idx[0]
        a = force[i-1]/(force[i-1]-force[i])
        strain = float(100*((y[i-1]+a*(y[i]-y[i-1]))/length-1))
    return dict(loadingMilliJ=loading, returnedMilliJ=returned,
                returnedPercent=100*returned/loading if loading > 0 else None,
                zeroCrossingPercent=strain,
                peakN=float(force[peak]))


def fit_cycles(path, fixture, dt=.05, transfer=None):
    expected, length, count, train_count = CYCLIC[fixture]
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f'Unexpected {fixture} force file, check the pinned Zenodo version and SHA-256')
    t, y, force = np.loadtxt(path, skiprows=1).T
    intervals = cycle_intervals(y, count)
    # Resample only for the constitutive fit. Several timestamps coincide
    # after rounding. Combine those readings without shifting any clock.
    times, indices, counts = np.unique(t, return_index=True, return_counts=True)
    grid = np.arange(0, times[-1]+dt, dt)

    def uniform(a):
        return np.interp(grid, times, np.add.reduceat(a, indices)/counts)

    e = uniform(y)/length-1
    # Do not let a repeated timestamp at the split leak the next cycle's
    # force into training, even via the upper interpolation sample.
    boundary = intervals[train_count-1][-1]
    train = grid <= times[times < t[boundary]][-1]
    e_train = e[train]
    f_train = uniform(force)[train]
    rate = np.median([(y[b]-y[a])/(t[b]-t[a]) for a, b, _ in intervals])
    duration = np.median([t[b]-t[a] for a, b, _ in intervals[:train_count]])
    c, h = np.linalg.lstsq(np.column_stack([e_train, e_train**3]), f_train, rcond=None)[0]

    def residual(x):
        return force_curve(e_train, dt, x)-f_train

    fits = [least_squares(residual, [max(c, 1.), max(h, 1.), .4, duration*ratio], x_scale='jac',
                          bounds=([0, 0, 0, 0], [np.inf, np.inf, .9, np.inf]))
            for ratio in [.01, .1, 1.]]
    fit = min((result for result in fits if result.success), key=lambda result: result.cost)
    x = fit.x
    # Interpolate predictions back onto the measured displacement path,
    # retaining raw measured work and the complete final interval.
    prediction = np.interp(t, grid, force_curve(e, dt, x))
    # Cross-geometry challenge. Force magnitude cannot transfer between
    # stitch counts and yarn diameters. Compare only the dimensionless ratio.
    if transfer:
        frozen = [transfer[k] for k in ['cN', 'hN', 'relaxationFraction', 'relaxationTimeS']]
        other = np.interp(t, grid, force_curve(e, dt, frozen))
    rows = []
    for i, (a, b, d) in enumerate(intervals):
        err = prediction[a:d+1]-force[a:d+1]
        row = dict(cycle=i+1, holdout=i>=train_count, forceRmsN=np.sqrt(np.mean(err**2)),
                   loadingSeconds=t[b]-t[a], unloadingSeconds=t[d]-t[b],
                   measured=cycle_summary(force, y, a, b, d, length),
                   predicted=cycle_summary(prediction, y, a, b, d, length))
        if transfer:
            cross = cycle_summary(other, y, a, b, d, length)
            row['transferredPercent'] = cross['returnedPercent']
            row['transferredLoadingSign'] = int(np.sign(cross['loadingMilliJ']))
            row['transferredReturnSign'] = int(np.sign(cross['returnedMilliJ']))
        rows.append(row)
    held = rows[train_count:]
    observed = [v['measured']['returnedPercent'] for v in held]
    estimate = [v['predicted']['returnedPercent'] for v in held]
    return dict(fixture=fixture, samples=len(t), duplicateTimes=int(len(t)-len(times)),
                referenceMm=length, medianLoadingRateMmPerS=rate, dt=dt, cN=x[0], hN=x[1],
                relaxationFraction=x[2], relaxationTimeS=x[3],
                heldMeanPercent=np.mean(observed), heldSdPoints=np.std(observed, ddof=1),
                predictedMeanPercent=np.mean(estimate) if None not in estimate else None, cycles=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zenodo', type=Path, help='directory with the two *_force_data.txt files')
    parser.add_argument('--variable', type=Path, help='force_data.txt from 17076152')
    args = parser.parse_args()
    report = {'holds': {name: fit_holds(samples) for name, samples in HOLD.items()}}
    if args.zenodo:
        report['cyclic'] = [fit_cycles(args.zenodo/(name+'_force_data.txt'), name, dt)
                            for name in ['clamped', 'sliding'] for dt in [.2, .05]]
    if args.variable:
        report['variable'] = [fit_cycles(args.variable, 'variable', dt,
                              report['cyclic'][i] if args.zenodo else None)
                              for i, dt in enumerate([.2, .05])]
    print(json.dumps(report, indent=2, allow_nan=False))
