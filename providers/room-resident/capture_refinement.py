"""Private, content-addressed accepted scenes. No world restore or wall-clock tick here."""
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import tempfile
import zlib

# Same envelope for compressed input and decoded loopback data. Never put a
# solver packet in the camera roll, a public asset directory or a model prompt.
LIMIT = 512 * 1024**2


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS capture_boundaries(
        request TEXT, frame INTEGER, receipt TEXT NOT NULL,
        PRIMARY KEY(request,frame))""")


def _path(data, digest):
    if not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('Invalid accepted scene digest')
    return Path(data) / 'Gallery' / '.physical-scenes' / (digest + '.gz')


def _decode(blob):
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(blob)) as stream:
            raw = stream.read(LIMIT + 1)
    except (OSError, EOFError, zlib.error) as exc:
        raise ValueError('Could not unpack accepted scene') from exc
    if len(raw) > LIMIT:
        raise ValueError('Accepted scene exceeds storage envelope')
    return raw


def read_snapshot(data, digest):
    raw = _decode(_path(data, digest).read_bytes())
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('Changed accepted scene')
    return raw


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _validate(doc):
    key = doc['requestId']
    camera, state, physical = doc['camera'], doc['state'], doc['physical']
    identity = physical['identity']
    if (doc.get('version') != 1 or not re.fullmatch('[a-f0-9]{32}', key)
            or physical.get('format') != 'room-physical/1'
            or not all(k in physical['payload'] for k in ('body', 'quilt', 'textiles'))
            or not physical['payload']['body'].get('pose')
            or not _number(doc['capturedAt']) or not _number(state['clock'])
            or state['clock'] != identity['clock'] or identity.get('roomRevision') != state['roomRevision']
            or any(state.get(k) != v for k, v in identity.items())
            or type(doc['frame']) != int or doc['frame'] < 0
            or len(camera['matrix']) != 16 or not all(map(_number, camera['matrix']))
            or not all(_number(camera[k]) for k in ('fov','near','far','focus'))
            or not (0 < camera['near'] < camera['far'] and 0 < camera['fov'] < 180 and camera['focus'] > 0)):
        raise ValueError('Inconsistent accepted capture')
    return key, camera, state


def _check_request(world, key, lens, state, index):
    if state['roomRevision'] != world.s['roomRevision']:
        raise ValueError('Expired capture revision')
    recording = world.s.get('residentRecording')
    action = world.s.get('activity')
    if recording and key == recording['id']:
        if lens == recording['lens'] and index < recording['seconds'] * 24:
            return
    elif action and key == action['id'] == state.get('actionId') and not action.get('issued'):
        if action['action'] in ('photo','video') and lens == (action.get('target') or 'rear'):
            if index < (1 if action['action']=='photo' else action['seconds'] * 24):
                return
    else:
        row = world.db.execute("SELECT request FROM owner_view_captures WHERE id=? AND status='queued'", (key,)).fetchone()
        if row and index == 0 and json.loads(row[0])['lens'] == lens:
            return
    raise ValueError('Expired capture request or wrong lens')


def save(world, data, compressed):
    # Decompress, hash, validate and fsync without holding the simulation lock.
    raw = _decode(compressed)
    doc = json.loads(raw)
    try:
        key, camera, state = _validate(doc)
    except (TypeError, KeyError, AttributeError) as exc:
        raise ValueError('Incomplete accepted capture') from exc
    digest = hashlib.sha256(raw).hexdigest()
    index = doc['frame']
    record = dict(frame=index, clock=state['clock'], capturedAt=doc['capturedAt'],
                  digest=digest, bytes=len(raw), packedBytes=len(compressed),
                  camera=camera, portraitDigest=state.get('portraitDigest'),
                  roomRevision=state['roomRevision'])
    serialized = json.dumps(record, allow_nan=False, separators=(',', ':'))
    path = _path(data, digest)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(compressed)
            out.flush()
            os.fsync(out.fileno())
        with world.lock, world.db:
            _check_request(world, key, camera['lens'], state, index)
            prior = world.db.execute('SELECT receipt FROM capture_boundaries WHERE request=? AND frame=?',
                                     (key,index)).fetchone()
            if prior and prior[0] != serialized:
                raise ValueError('Cannot replace an accepted exposure')
            os.replace(temp, path)
            world.db.execute('INSERT OR IGNORE INTO capture_boundaries VALUES(?,?,?)', (key,index,serialized))
    finally:
        Path(temp).unlink(missing_ok=True)
    return dict(record, requestId=key)


def has_shutter(db, key, clock):
    # A large upload can outlive the old JPEG freshness window. Only the
    # same accepted clock and request can extend that window.
    row = db.execute('SELECT receipt FROM capture_boundaries WHERE request=? ORDER BY frame DESC LIMIT 1',
                     (key,)).fetchone()
    return bool(row and json.loads(row[0])['clock'] == clock)


def manifest(db, key, created, plan):
    """Sample-and-hold accepted states. Preserve BOTH clocks and source slots."""
    rows = [json.loads(r[0]) for r in db.execute(
        'SELECT receipt FROM capture_boundaries WHERE request=? ORDER BY frame', (key,))]
    result = dict(version=1, requestId=key, created=created, frames=[])
    if not rows:
        return dict(result, status='unresolved', reason='No accepted scene at exposure')
    if any(r['camera']['lens'] != plan['lens'] or r['frame'] >= plan['frames']
           or r['portraitDigest'] != plan.get('portraitDigest') for r in rows):
        return dict(result, status='unresolved', reason='Changed lens, rig or recording interval')
    if len(rows) == 1 and plan['kind'] == 'photo':
        if rows[0]['clock'] != plan['state']['clock'] or (plan.get('captureCamera') and
                any(rows[0]['camera'].get(k) != v for k,v in plan['captureCamera'].items())):
            raise ValueError('Shutter and accepted scene differ')
    # Resolve the first exposure to the first observed pose if the camera was
    # requested between solver intervals. No prediction or moving a future
    # pose to a synthetic simulation clock. Report the leading gap explicitly.
    result.update(status='queued', accepted=len(rows), leadingFrames=rows[0]['frame'])
    j = 0
    for i in range(plan['frames']):
        if j+1 < len(rows) and rows[j+1]['frame'] == i:
            j += 1
        src = rows[j]
        result['frames'].append(dict(src, frame=i, sourceFrame=src['frame']))
    return result


def discard(db, data, key):
    # The request UUID is inside the hashed payload. A different request
    # cannot own this file, even if it used the same immutable rig.
    for (receipt,) in db.execute('SELECT receipt FROM capture_boundaries WHERE request=?', (key,)):
        _path(data,json.loads(receipt)['digest']).unlink(missing_ok=True)
    db.execute('DELETE FROM capture_boundaries WHERE request=?', (key,))
