"""Rebase patch positions and compare to the unshifted native reference."""
import array
import hashlib
import json
import pathlib
import subprocess
import tempfile

import metal_precision as probe


def main():
    rows = list(probe.cases())
    # One fixed origin per patch. Preserve velocity by applying the same
    # change to the entire previous frame before either interval.
    local = [[row[i] - row[i % 3] for i in range(24)] + row[24:] for row in rows]
    src = probe.SOURCE.read_text()
    with tempfile.TemporaryDirectory() as td:
        cpp = pathlib.Path(td) / 'local.cpp'
        exe = cpp.with_suffix('')
        cpp.write_text(probe.harness(src, False))
        subprocess.run(['c++', '-std=c++17', '-ffp-contract=off', '-O2', str(cpp), '-o', str(exe)], check=True)
        packet = array.array('d', sum(rows + local, []))
        raw = subprocess.run([str(exe), str(2 * len(rows))], input=packet.tobytes(),
                             check=True, stdout=subprocess.PIPE).stdout
    values = array.array('d', raw)
    n = len(rows) * probe.NO
    if len(values) != 2 * n * len(probe.MODES):
        raise ValueError('Incomplete local arithmetic comparison')
    out = dict(scope='CPU arithmetic diagnostic, synthetic rebased patches only',
               sourceSha256=hashlib.sha256(src.encode()).hexdigest(), intervalCount=len(rows)*2)
    for i, name in enumerate(probe.MODES):
        start = (2*i + 1)*n
        trial = values[start:start+n]
        for k in range(0, n, probe.NO//2):
            row = rows[k//probe.NO]
            for j in range(12):
                trial[k+12+j] += row[j % 3]
            # Undo the gravity potential shift for the two equal-area faces.
            trial[k+30] += 6 * row[46] * row[49] * row[1]
        out[name] = probe.compare(values[:n], trial)
    print(json.dumps(out, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
