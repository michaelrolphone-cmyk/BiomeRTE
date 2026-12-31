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
import time
from types import SimpleNamespace

import performance
import wardrobe_checkpoint
import world


def freeze(data, count, dst, whole=False):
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
    if whole:
        if not s.get('silk') or not s.get('objects') or not quilt.get('materialClock'):
            raise ValueError('No retained material clock, resident or room collision environment')
        from server import physical_lod_policy
        policy = physical_lod_policy()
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
        if whole:
            # The same immutable boundary is read once by the driver.
            state.pop('quiltSurface', None)
            state.update(physicalLOD=policy, portraitDigest=digest, silk=s['silk'])
        if not i:
            state.update(physicalRecoveryPose=saved['pose'], physicalRecoveryPending=True,
                         physicalRecoveryRestored=True, wardrobeCheckpointDigest=saved['sha256'])
        states.append(state)
    if len(states) < 2:
        raise ValueError('No remaining interval')
    (dst / 'states').write_text(json.dumps(states, allow_nan=False))
    if saved.get('interactive') and not whole:
        raise ValueError('A compact checkpoint requires --whole-room and its installed codec')
    (dst / 'checkpoint').write_text(json.dumps(saved) if whole else saved['blob'])
    print(json.dumps(dict(kind='frozen', digest=saved['sha256'], quilt=quilt['seq'],
                          available=len(states)-1, machine=platform.machine(), system=platform.system())), flush=True)
    return model


def run(side, dst, model, spacing, binary, device, whole):
    env = dict(os.environ, TEXTILE_GPU_DEVICE=device,
               ROOM_REPLAY_WHOLE='1' if whole else '0', TEXTILE_GPU_PROTOCOL='variational-v2',
               TEXTILE_GPU_POLICY='benchmark', TEXTILE_NATIVE_HOST_PROFILE='1', TEXTILE_PHYSICAL_LOCAL='1',
               TEXTILE_NATIVE_BLOCK_RETRY='1', ROOM_PHYSICAL_SKIN_LOD='1')
    if whole:
        for key in ('ROOM_PHYSICAL_SKIN_LOD', 'TEXTILE_NATIVE_BLOCK_RETRY'):
            if key in os.environ:
                env[key] = os.environ[key]
            else:
                env.pop(key, None)
    if device == 'cuda':
        env['TEXTILE_GPU_PROFILE'] = '1'
    # Both providers use this same driver, including when the earlier
    # checkout predates whole-room replay. Resolve its dependencies from
    # the side under test without writing to either source tree.
    driver = dst / 'driver'
    driver.mkdir(exist_ok=True)
    for name in ('web', 'node_modules', 'train_movement.mjs', 'textile_gpu.mjs'):
        link = dst / name
        link.unlink(missing_ok=True)
        link.symlink_to(side / name)
    for name in ('accepted-interval.mjs', 'accepted-profile.mjs'):
        (driver / name).write_bytes(Path(__file__).with_name(name).read_bytes())
    env["ROOM_REPLAY_START_NS"] = str(time.time_ns())
    with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, cwd=side) as worker:
        rd, wr = worker.stdout.fileno(), worker.stdin.fileno()
        env.update(TEXTILE_GPU_READ_FD=str(rd), TEXTILE_GPU_WRITE_FD=str(wr))
        try:
            subprocess.run(['node', '--expose-gc', driver/'accepted-interval.mjs', dst/'states', dst/'checkpoint',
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
    p.add_argument('--whole-room', action='store_true',
                   help='Keep installed LOD and include the restored room and quilt in each physical update')
    p.add_argument('--device', choices=['portable','cuda'], default='portable')
    p.add_argument('--binary', nargs='+', type=Path,
                   help='Existing same-host solver binary per side, required on CUDA')
    p.add_argument('--support-only', action='store_true')
    args = p.parse_args()
    if args.whole_room and args.support_only:
        p.error('Support inspection is separate from room replay')
    if args.device == 'cuda' and not args.binary:
        p.error('Supply the qualified CUDA binary on the existing execution host')
    if args.binary and len(args.binary) != len(args.side):
        p.error('Supply one matching binary for each source tree')
    if args.support_only and not any(v > 0 for v in args.spacing):
        p.error('Supply a positive chart spacing for support inspection')
    if args.count < 2:
        p.error('At least two updates required for warm measurement')
    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp)
        started = time.perf_counter()
        model = freeze(args.data.resolve(), args.count, dst, args.whole_room)
        print(json.dumps(dict(kind='snapshot', ms=1000*(time.perf_counter()-started))), flush=True)
        for index, side in enumerate(args.side):
            side = side.resolve()
            if args.support_only:
                print(json.dumps(dict(kind='side', name=side.name)), flush=True)
                with (dst/'checkpoint').open('rb') as source:
                    subprocess.run(['node', 'benchmarks/attention-support.mjs',
                                    *[str(v) for v in args.spacing if v > 0]],
                                   cwd=side, check=True, stdin=source)
                continue
            binary = args.binary[index].resolve() if args.binary else dst/'solver'
            if not args.binary:
                subprocess.run(['c++', '-O3', '-std=c++17', '-ffp-contract=off',
                                'native/textile_gpu/solver.cpp', '-o', binary], cwd=side, check=True)
            print(json.dumps(dict(kind='side', name=side.name,
                                  binary=hashlib.sha256(binary.read_bytes()).hexdigest())), flush=True)
            for spacing in ([0] if args.whole_room else args.spacing):
                run(side, dst, model, spacing, binary, args.device, args.whole_room)


if __name__ == '__main__':
    main()
