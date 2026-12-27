"""Run from the candidate provider with two disposable checkouts (same harness).
Example: python3 benchmarks/textile_compare.py ../control . out.jsonl --rounds 2
Use --measure for accepted solver clocks or --witnesses for a separate
geometry audit. Both write the measurements in each row's diagnostic list.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import signal
import resource
import subprocess
import sys
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('baseline', type=Path)
parser.add_argument('candidate', type=Path)
parser.add_argument('out', type=Path)
parser.add_argument('--rounds', type=int, default=2)
parser.add_argument('--timeout', type=int, default=180)
parser.add_argument('--only', nargs='+')
mode = parser.add_mutually_exclusive_group()
mode.add_argument('--measure', action='store_true', help='Collect accepted time per complete solver interval')
mode.add_argument('--witnesses', action='store_true', help='Audit swept responses and fresh endpoints. Do not use for timing')
args = parser.parse_args()
measured = args.measure or args.witnesses
commands = {
    'replay': ['node', 'benchmarks/textile_parity.mjs', '90', '3', 'skirt', 'grasp', 'layers', 'quilt', 'scraps', 'slide'],
    'loose': ['node', 'benchmarks/textile_parity.mjs', '90', '3', 'scraps', 'slide'],
    'cut': ['node', 'benchmarks/textile_strokes.mjs'],
    'band': ['node', 'benchmarks/sewn_band.mjs'],
    'bed': ['node', 'benchmarks/unified_quilt.mjs', '30', '.'],
    'pull': ['node', 'benchmarks/unified_quilt.mjs', '30', '.', 'pull'],
    'folded': ['node', 'benchmarks/textile_folded.mjs', '12'],
    'scan': ['node', 'benchmarks/textile_broadphase.mjs', '100'],
    'retry': ['node', '--import', './benchmarks/textile_retries.mjs', 'benchmarks/textile_parity.mjs', '90', '3', 'grasp', 'skirt'],
    'allocation': ['node', '--import', './benchmarks/textile_profile.mjs', 'benchmarks/textile_strokes.mjs'],
}
scenarios = ('skirt', 'grasp', 'layers', 'quilt', 'scraps', 'slide')
for name in scenarios:
    commands[name] = ['node', 'benchmarks/textile_parity.mjs', '90', '3', name]
for fit in ['Pink', 'layered', 'longShirt', 'longSkirt']:
    preload = [] if measured else ['--import', './benchmarks/textile_progress.mjs']
    commands[fit] = ['node', *preload, 'benchmarks/textile_enrolled.mjs', fit, '8']
    commands[fit+'Profile'] = ['node', '--import', './benchmarks/textile_profile.mjs', 'benchmarks/textile_enrolled.mjs', fit, '1']

def parse(data):
    out = []
    for line in (data or b'').decode('utf-8', errors='replace').splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out

def run(directory, cmd, key):
    env = dict(os.environ, LAST='616', TEXTILE_TIMING='1')
    if measured:
        env['TEXTILE_WITNESSES'] = str(int(args.witnesses))
        cmd = ['node', '--import', './benchmarks/textile_measure.mjs', *cmd[1:]]
    if key == 'allocation':
        env.update(TEXTILE_HEAP='1', LAST='565')
    if sys.platform == 'darwin':
        cmd = [sys.executable, 'benchmarks/textile_mac.py', *cmd]
    row = dict(load=os.getloadavg(), system=platform.system(), machine=platform.machine(), started=time.time())
    def child_cpu():
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        return usage.ru_utime + usage.ru_stime
    before = child_cpu()
    with subprocess.Popen(cmd, cwd=directory, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=args.timeout)
            row['status'] = proc.returncode
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = proc.communicate()
            row['status'] = 'timeout'
    row.update(childCpuS=child_cpu()-before, elapsed=time.time()-row['started'], results=parse(stdout), diagnostic=parse(stderr))
    if row['status']:
        # Keep exceptions local. Do not publish model data or environment.
        sys.stderr.buffer.write((stderr or b'')[-800:])
    return row

def physical(group, report):
    if report['status'] or not report['results']:
        raise ValueError('Incomplete measurement')
    if group == 'scan':
        return [c['snapshotSha256'] for c in report['results'][0]['cases']]
    if group in (*scenarios, 'replay', 'cut', 'loose', 'bed', 'pull', 'band', 'folded', 'retry', 'allocation'):
        timing = {'coldMs', 'warmMs', 'wallMs', 'cpuMs', 'withDiagnosticsMs', 'peakHeap',
                  'peakRss', 'stats', 'elapsedMs', 'stepMs', 'medianMs', 'p95Ms', 'p99Ms', 'maxMs'}
        return [{k: v for k, v in result.items() if k not in timing} for result in report['results']]
    fields = ('name', 'i', 'substeps', 'retries', 'iterationRetries', 'unresolvedJ', 'rows')
    return [[r.get(k) for k in fields] for r in report['results']]


def observations(report):
    if not measured:
        return []
    rows = [r for r in report['diagnostic'] if 'intervals' in r]
    if not rows or any(r.get('audit') != args.witnesses or not r['intervals'] for r in rows):
        raise ValueError('Missing measurement')
    fields = ('name', 'acceptedS', 'acceptedUnresolvedJ', 'acceptedContactNodes', 'substeps', 'retries')
    if args.witnesses:
        fields += ('stateSha256', 'sweptResponses', 'staticEndpoints')
    return [([r[k] for k in fields], [i[2:] for i in r['intervals']]) for r in rows]


if args.baseline.resolve() == args.candidate.resolve() or args.rounds <= 0:
    parser.error('Use distinct reference and candidate directories and a positive round count')
groups = args.only or ['replay', 'cut', 'band', 'bed', 'pull', 'folded' if measured else 'scan']
for group in groups:
    if group not in commands:
        parser.error(f'Unknown workload {group}')
    if measured and (group == 'scan' or '--import' in commands[group]):
        parser.error(f'Run {group} separately without --measure or --witnesses')
failures = []
with args.out.open('x') as dest:
    for i in range(args.rounds):
        for name in groups:
            pair = []
            for tag in (['candidate', 'baseline'] if i % 2 else ['baseline', 'candidate']):
                print(i, name, tag, flush=True)
                result = run(getattr(args, tag), commands[name], name)
                print(json.dumps(dict(round=i, group=name, variant=tag, **result)), file=dest, flush=True)

                pair.append(result)
            try:
                if (physical(name, pair[0]) != physical(name, pair[1]) or
                        observations(pair[0]) != observations(pair[1])):
                    failures.append((i, name, 'parity mismatch'))
            except ValueError:
                failures.append((i, name, 'incomplete'))
if failures:
    sys.exit(str(failures))
