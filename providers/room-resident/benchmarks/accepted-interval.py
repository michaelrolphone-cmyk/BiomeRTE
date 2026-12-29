"""Read-only paired replays on the host holding the enrolled wardrobe.

Supply a durable provider source directory per variant. Each requires the
matching web modules and native/textile_gpu, plus three in node_modules.
No state, solver packets, poses or rendered images leave the host.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace

import performance
import wardrobe_checkpoint
import world


def freeze(data, count, dst):
    with sqlite3.connect((data / 'room.sqlite').resolve().as_uri() + '?mode=ro', uri=True) as db:
        db.execute('BEGIN')
        s = json.loads(db.execute('SELECT data FROM state WHERE id=1').fetchone()[0])
        marker = json.loads(db.execute('SELECT marker FROM wardrobe_physical_checkpoint WHERE id=1').fetchone()[0])
        digest = marker['identity']['portraitDigest']
        item = wardrobe_checkpoint.load_current(SimpleNamespace(s=s, db=db), digest)
        db.rollback()
    saved = wardrobe_checkpoint.decode_current(item)
    if not saved or s.get('outfit') != 'Custom~Ivory~CloudSweaterShorts':
        raise ValueError('The requested current outfit and accepted material boundary are required')
    quilt = s['quiltSurface']
    if quilt['dynamics']['format'] != 'f64le-v1' or quilt['seq'] != marker['identity']['quiltSeq']:
        raise ValueError('Missing authoritative quilt dynamics')
    (dst / 'quilt').write_text(json.dumps(dict(quilt=quilt, objects=s.get('objects', {}))))
    for folder in [data / 'models' / 'releases' / digest, data / 'models']:
        model = folder / 'portrait.gz'
        if model.is_file() and hashlib.sha256(model.read_bytes()).hexdigest() == digest:
            break
    else:
        raise ValueError('No matching enrolled portrait')
    a, t = s.get('activity'), saved['frameElapsed']
    if a and (t is None or not a.get('physicalOrigin')):
        raise ValueError('Missing retained physical origin')
    states = []
    for i in range(count + 1):
        elapsed = t + i / 45 if a else None
        if a and elapsed > a['duration']:
            break
        state = world.sample(s, a['start'] + elapsed if a else s['time'] + i / 45)
        state.update(wardrobeItems=performance.wardrobe_items(state['outfit']),
                     clock=saved['frameClock'] + i / 45, physicalElapsed=elapsed,
                     physicalEpoch=s['physicalEpoch'], roomRevision=s['roomRevision'],
                     actionId=a['id'] if a else '', physicalRecoveryReconstructed=i == 0)
        if not i:
            state.update(physicalRecoveryPose=saved['pose'], physicalRecoveryPending=True,
                         physicalRecoveryRestored=True, wardrobeCheckpointDigest=saved['sha256'])
        states.append(state)
    if len(states) < 2:
        raise ValueError('No remaining interval')
    (dst / 'states').write_text(json.dumps(states, allow_nan=False))
    (dst / 'checkpoint').write_text(saved['blob'])
    print(json.dumps(dict(kind='frozen', digest=saved['sha256'], quilt=quilt['seq'],
                          available=len(states)-1, machine=platform.machine(), system=platform.system())), flush=True)
    return model


def run(side, dst, model, spacing, binary):
    env = dict(os.environ, TEXTILE_GPU_DEVICE='portable', TEXTILE_GPU_PROTOCOL='variational-v2',
               TEXTILE_GPU_POLICY='benchmark', TEXTILE_NATIVE_HOST_PROFILE='1', TEXTILE_PHYSICAL_LOCAL='1',
               TEXTILE_NATIVE_BLOCK_RETRY='1', ROOM_PHYSICAL_SKIN_LOD='1')
    with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, cwd=side) as worker:
        rd, wr = worker.stdout.fileno(), worker.stdin.fileno()
        env.update(TEXTILE_GPU_READ_FD=str(rd), TEXTILE_GPU_WRITE_FD=str(wr))
        try:
            subprocess.run(['node', '--expose-gc', 'benchmarks/accepted-interval.mjs', dst/'states', dst/'checkpoint',
                            model, str(spacing)], pass_fds=(rd, wr), env=env, cwd=side, check=True)
        finally:
            worker.stdin.close()
        if worker.wait(timeout=30):
            raise RuntimeError('Native solver failed')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', required=True, type=Path)
    p.add_argument('--side', type=Path, nargs='+', required=True)
    p.add_argument('--spacing', type=float, nargs='+', default=[0, .018, .035, .06])
    p.add_argument('--count', type=int, default=3)
    p.add_argument('--support-only', action='store_true')
    args = p.parse_args()
    if args.support_only and not any(v > 0 for v in args.spacing):
        p.error('Supply a positive chart spacing for support inspection')
    if args.count < 2:
        p.error('At least two updates required for warm measurement')
    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp)
        model = freeze(args.data.resolve(), args.count, dst)
        for side in args.side:
            side = side.resolve()
            if args.support_only:
                print(json.dumps(dict(kind='side', name=side.name)), flush=True)
                with (dst/'checkpoint').open('rb') as source:
                    subprocess.run(['node', 'benchmarks/attention-support.mjs',
                                    *[str(v) for v in args.spacing if v > 0]],
                                   cwd=side, check=True, stdin=source)
                continue
            binary = dst/'solver'
            subprocess.run(['c++', '-O3', '-std=c++17', '-ffp-contract=off',
                            'native/textile_gpu/solver.cpp', '-o', binary], cwd=side, check=True)
            print(json.dumps(dict(kind='side', name=side.name,
                                  binary=hashlib.sha256(binary.read_bytes()).hexdigest())), flush=True)
            for spacing in args.spacing:
                run(side, dst, model, spacing, binary)


if __name__ == '__main__':
    main()
