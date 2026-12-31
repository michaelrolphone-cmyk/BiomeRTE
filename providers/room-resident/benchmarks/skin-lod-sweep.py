"""Run python3 benchmarks/skin-lod-sweep.py on Linux to regenerate the report."""
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = HERE / 'skin-lod-sweep.cpp'
DEST = HERE / 'results/skin-lod-sweep-linux.json'
FLAGS = ['-O3', '-std=c++17', '-ffp-contract=off']
UNTAPPED = 2**32 - 1


def run(exe, mode):
    env = dict(os.environ, ROOM_PHYSICAL_SKIN_LOD=str(mode))
    lines = subprocess.check_output([exe], env=env, text=True, timeout=120).splitlines()
    cases = {}
    for line in lines:
        data = json.loads(line, parse_int=lambda s: -0.0 if s == '-0' else int(s))
        key = (data.pop('bodyCells'), data.pop('clothCells'), data.pop('separated'))
        if key in cases or data.pop('lod') != bool(mode) or len(data['warm']) != 5:
            raise ValueError('Duplicate or invalid geometry measurement')
        cases[key] = data
    if len(cases) != 20:
        raise ValueError('Missing geometry cases')
    return cases


def profile(row):
    columns = list(zip(*row['warm']))
    return dict(leaves=row['leaves'], partitions=row['partitions'],
                prepareMs=round(statistics.median(columns[0]), 6),
                solveMs=round(statistics.median(columns[1]), 6),
                totalMs=round(statistics.median(columns[2]), 6),
                processCpuMs=round(statistics.median(columns[3]), 6),
                totalRangeMs=[min(columns[2]), max(columns[2])])


def physics(row):
    # 17 decimal significant digits round-trip each binary64. Include
    # signed zeros, rank order and untouched markers in the equality test.
    return json.dumps({k: row[k] for k in ('points', 'forceN', 'workJ', 'signedWorkJ', 'contacts')},
                      sort_keys=True, allow_nan=False)


def delta(a, b):
    points = list(zip(a['points'], b['points'], strict=True))
    errors = [math.dist(x[:3], y[:3]) * 1000 for x, y in points]
    return dict(maxPositionMm=round(max(errors), 9),
                rmsPositionMm=round(math.sqrt(statistics.mean(e*e for e in errors)), 9),
                missedContacts=sum(x[3] == UNTAPPED and y[3] != UNTAPPED for x, y in points),
                extraContacts=sum(x[3] != UNTAPPED and y[3] == UNTAPPED for x, y in points),
                absForceN=abs(a['forceN']-b['forceN']), absWorkJ=abs(a['workJ']-b['workJ']))


def main():
    if platform.system() != 'Linux':
        raise SystemExit('This output is for the Linux sweep only.')
    compiler = os.environ.get('CXX', 'c++')
    pairs = [{}, {}]
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'skin'
        subprocess.run([compiler, *FLAGS, SOURCE, '-o', exe], check=True, cwd=ROOT)
        for mode in (0, 1, 1, 0):
            for key, row in run(exe, mode).items():
                old = pairs[mode].get(key)
                if old is None:
                    pairs[mode][key] = row
                elif physics(old) != physics(row) or any(old[k] != row[k] for k in ('inputs', 'leaves', 'partitions')):
                    raise ValueError(f'Nonrepeatable contact output for {key} mode {mode}')
                else:
                    old['warm'].extend(row['warm'])
    full, demand = pairs
    rows = []
    for key, a in full.items():
        cells, patch, separated = key
        b = demand[key]
        if physics(a) != physics(b) or a['inputs'] != b['inputs'] or a['leaves'] != a['inputs']:
            raise ValueError(f'Skin traversal changed the physical result for {key}')
        ref = full[(96, patch, separated)]
        left, right = profile(a), profile(b)
        label = 'separated' if separated else {3:'narrow', 12:'half-width', 24:'full-width'}[patch]
        rows.append(dict(coverage=label, bodyPitchMm=384//cells, clothCellsPerSide=patch,
                         bodyTriangles=2*cells*cells, bodyPrimitives=a['inputs'],
                         eager=left, demand=right, speedup=round(left['totalMs']/right['totalMs'], 3),
                         cpuSpeedup=round(left['processCpuMs']/right['processCpuMs'], 3),
                         matchingState=True, contactNodes=a['contacts'], forceN=a['forceN'],
                         workJ=a['workJ'], vs4mm=delta(a, ref)))
        print(label, 384//cells, left['totalMs'], right['totalMs'], rows[-1]['speedup'],
              rows[-1]['vs4mm']['maxPositionMm'], rows[-1]['vs4mm']['missedContacts'])
    digest = hashlib.sha256()
    for path in [SOURCE, *sorted((ROOT/'native/textile_gpu').glob('*.hpp')), ROOT/'native/textile_gpu/solver.cpp']:
        digest.update(path.relative_to(ROOT).as_posix().encode()+b'\0'+path.read_bytes()+b'\0')
    report = dict(
        scope='Linux synthetic moving surface projection only. No enrolled geometry, material integration, accepted clock advance or rendering.',
        machine=platform.machine(), compiler=subprocess.check_output([compiler, '--version'], text=True).splitlines()[0],
        flags=FLAGS, sourceSHA256=digest.hexdigest(),
        fixture='384 mm square unsigned skin, 0.8 mm sinusoidal relief. Cloth pitch 16 mm, swept contact radius 0.5 mm. Narrow, half-width and full-width cloth spans are 48, 192 and 384 mm. The separated patch is displaced one body width.',
        protocol='Actual portable Worker.updateOuterSkin(0.125,0.875) and Worker.solveSkin(1/120) with fresh interpolated trees. Two independent processes per policy in eager, demand, demand, eager order. Each discards one cold sample then times five identical projections. Timings are medians of ten warm calls. Total wall time is measured independently from its component medians. processCpuMs uses std::clock and excludes scheduling delays. Endpoints and profiles are read after each set of five.',
        comparison='matchingState compares all cloth positions, ordered contact ranks, count, force, work and signed work at equal body pitch. vs4mm compares coarser eager meshes with the 4 mm eager sample, a discretization reference without a physical accuracy guarantee. A node is counted once for missed or extra contact. No triangle count threshold is inferred.',
        rows=rows)
    DEST.write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')


if __name__ == '__main__':
    main()
