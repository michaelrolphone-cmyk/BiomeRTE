"""Isolated engineering probe. Requires Node, Three and the Room test dependencies.

Uses a temporary Room data directory. No access to a user's renderer,
camera roll, private portrait, model workers or controller is required.
"""
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'tests')]
from test_studio import ShutterTests
import studio


def sample(app, running):
    elapsed, errors = [], 0
    while running():
        start = time.monotonic()
        try:
            state = app.api('/api/state', 'renderer')
            if 'clock' not in state:
                raise ValueError('Missing clock')
            elapsed.append(1000 * (time.monotonic() - start))
        except (OSError, ValueError, AssertionError):
            errors += 1
        time.sleep(.10)
    if not elapsed:
        raise RuntimeError('No successful samples')
    return dict(ok=len(elapsed), errors=errors, medianMs=statistics.median(elapsed),
                p95Ms=sorted(elapsed)[math.ceil(.95*len(elapsed))-1], maximumMs=max(elapsed))


def seconds(duration):
    end = time.monotonic() + duration
    return lambda: time.monotonic() < end


def run():
    app = ShutterTests()
    try:
        app.setUp()
        w = app.app.world
        result = dict(scope='Linux isolated HTTP room, synthetic blocked upload, separate 13-pose solver process')
        result['idle'] = sample(app, seconds(1.5))
        key = '7'*32
        with w.lock, w.db:
            w.db.execute("INSERT INTO photos VALUES(?,?,?)", (key, b'fixture', 'renderer'))
            w.db.execute("INSERT INTO renders(id,created,recipe,status) VALUES(?,?,?,'queued')",
                         (key,time.time(),json.dumps(dict(kind='video',frames=96))))
            w.db.execute("INSERT INTO capture_uploads VALUES(?,?,?,?)", (key,2,'{}',time.time()+180))
            if studio.claim(w) is not None:
                raise AssertionError('Studio claimed missing geometry')
        result['queued'] = sample(app, seconds(1.5))
        with w.lock, w.db:
            w.db.execute('DELETE FROM capture_uploads WHERE request=?',(key,))
            if studio.claim(w)['id'] != key:
                raise AssertionError('Upload release did not make job eligible')
        # Run real material solves in another process as the studio does.
        # This interval also includes Node startup and fixture verification.
        with tempfile.TemporaryFile(mode='w+') as log, subprocess.Popen(['node','--test','--test-name-pattern=measure distinct moving',
                               'tests/capture-material.test.mjs'],cwd=ROOT,
                              env=dict(os.environ, ROOM_CAPTURE_MEASURE='1'),
                              stdout=log,text=True) as child:
            result['active'] = sample(app, lambda:child.poll() is None)
            log.seek(0)
            out = log.read()
            if child.returncode or 'MEASURE' not in out:
                raise AssertionError('Material workload failed')
        result['post'] = sample(app, seconds(1.5))
        return result
    finally:
        app.doCleanups()


if __name__=='__main__':
    print(json.dumps(run(),indent=2))
