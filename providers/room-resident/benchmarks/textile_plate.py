"""Independent small-deflection plate equilibrium for the KES ramp/jaw check.

Use the same triangulation, free lateral edges and measured bending
rigidities as textile_cantilever.mjs. Assemble the stiffness analytically
in the undeformed plane, with no XPBD, stepping, strain history or contact.
Valid for small angles only. Run with an optional JSONL dynamic report.
"""
import json
import math
import sys

import numpy as np
from scipy.sparse import csr_matrix, diags
from scipy.sparse.linalg import spsolve


# Miguel et al. (2020), Tables 1–2, DOI 10.18502/keg.v5i6.7060.
# Bending rigidities in micro N m and bending lengths in mm.
SAMPLES = {
    'single': ([16.01, 14.03], [4.4, 4.8]),
    'double': ([36.36, 23.16], [5.7, 4.8]),
}


def equilibrium(name, axis, n):
    rigidity, lengths = SAMPLES[name]
    overhang = lengths[axis]*.002
    pitch = overhang/n
    transverse = math.ceil(.025/pitch-1e-10)
    nx, nz = (n+1, transverse) if not axis else (transverse, n+1)
    dx, dz = (pitch, .025/transverse) if not axis else (.025/transverse, pitch)
    nodes = (nx+1)*(nz+1)
    mass = np.zeros(nodes)
    points, edges = [], {}
    for j in range(nz+1):
        for i in range(nx+1):
            k = len(points)
            points.append([i*dx, j*dz])
            if i and j:
                for face in [(k-nx-2, k-1, k), (k-nx-2, k, k-nx-1)]:
                    for r in range(3):
                        a, b, c = face[r:]+face[:r]
                        mass[a] += dx*dz*.34/6
                        edges.setdefault(tuple(sorted([a, b])), []).append(c)
    points = np.array(points)
    rows, cols, slopes, stiffness = [], [], [], []
    # Every internal edge samples the difference of two triangle slopes
    # along its normal. The common perpendicular height is dx*dz/length.
    twist = math.sqrt(rigidity[0]*rigidity[1])
    for (a, b), opposite in edges.items():
        if len(opposite) != 2:
            continue
        edge = points[b]-points[a]
        length = np.linalg.norm(edge)
        nx2, nz2 = (edge[::-1]/length)**2
        bend = 1e-6*(rigidity[0]*nx2**2+rigidity[1]*nz2**2+twist*nx2*nz2)
        if np.all(np.abs(points[[a, b], axis]-pitch) < 1e-10):
            bend *= 2  # half-cell rotational compliance at the jaw
        u, v = (points[opposite]-points[a])@edge/length**2
        rows.extend([len(stiffness)]*4)
        cols.extend([a, b, *opposite])
        slopes.extend(np.array([u+v-2, -u-v, 1, 1])*length/(dx*dz))
        stiffness.append(bend*length**2/(dx*dz))
    jacobian = csr_matrix((slopes, (rows, cols)), shape=(len(stiffness), nodes))
    jaw = 1e5*(points[:, axis] <= pitch*1.01)
    matrix = jacobian.T@diags(stiffness)@jacobian + diags(jaw)
    force = mass*9.81
    displacement = spsolve(matrix, force)
    tip = displacement[points[:, axis] > overhang+pitch*.98]
    angle = np.rad2deg(np.arctan(tip/overhang)).mean()
    return dict(name=name, axis='weft' if axis else 'warp', n=n, linearDeg=angle,
                relativeResidual=np.linalg.norm(matrix@displacement-force)/np.linalg.norm(force))


def compare(filename):
    dynamic = {}
    if filename:
        with open(filename, encoding='utf8') as src:
            for row in map(json.loads, src):
                if row['source'] != 'KES' or not row['jaw'] or not row['ramp']:
                    raise ValueError('Use the small-deflection KES ramp jaw result')
                key = row['name'], row['axis'], row['n']
                if key in dynamic:
                    raise ValueError('Repeated geometry')
                dynamic[key] = row['angleDeg']
    for name in SAMPLES:
        for axis in (0, 1):
            for n in (4, 5):
                result = equilibrium(name, axis, n)
                if filename:
                    measured = dynamic.pop((name, result['axis'], n))
                    result.update(dynamicDeg=measured, errorDeg=measured-result['linearDeg'])
                yield result
    if dynamic:
        raise ValueError('Unexpected coupon geometry')


if __name__ == '__main__':
    for record in compare(sys.argv[1] if len(sys.argv) > 1 else None):
        print(json.dumps(record, allow_nan=False))
