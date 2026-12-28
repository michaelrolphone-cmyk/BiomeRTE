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
import time
import zlib

# Same envelope for compressed input and decoded loopback data. Never put a
# solver packet in the camera roll, a public asset directory or a model prompt.
LIMIT = 512 * 1024**2


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS capture_boundaries(
        request TEXT, frame INTEGER, receipt TEXT NOT NULL,
        PRIMARY KEY(request,frame))""")
    db.execute("""CREATE TABLE IF NOT EXISTS capture_uploads(
        request TEXT, frame INTEGER, marker TEXT NOT NULL, deadline REAL NOT NULL,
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
            target=_upload_target(world,doc)
            prior = world.db.execute('SELECT receipt FROM capture_boundaries WHERE request=? AND frame=?',
                                     (key,index)).fetchone()
            if prior and prior[0] != serialized:
                raise ValueError('Cannot replace an accepted exposure')
            os.replace(temp, path)
            world.db.execute('INSERT OR IGNORE INTO capture_boundaries VALUES(?,?,?)', (key,index,serialized))
            world.db.execute('DELETE FROM capture_uploads WHERE request=? AND frame=?',(key,index))
            if target and not world.db.execute('SELECT 1 FROM capture_uploads WHERE request=?',(key,)).fetchone():
                original=target['capturePhysical']
                refreshed=manifest(world.db,key,original['created'],target)
                if 'indices' in original:refreshed['indices']=original['indices']
                world.db.execute("""UPDATE renders SET recipe=json_set(recipe,'$.capturePhysical',json(?))
                                    WHERE id=? AND status='queued'""",
                                 (json.dumps(refreshed,separators=(',',':'),allow_nan=False),key))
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
    db.execute('DELETE FROM capture_uploads WHERE request=?', (key,))
    db.execute('DELETE FROM capture_boundaries WHERE request=?', (key,))


def _marker(doc):
    return dict(requestId=doc['requestId'], frame=doc['frame'], capturedAt=doc['capturedAt'],
                camera=doc['camera'], uploadId=doc.get('uploadId'),
                state={k:doc['state'].get(k) for k in ('clock','actionId','portraitDigest','roomRevision')})


def register(world, doc):
    """Only an active camera may declare a pending video exposure."""
    try:
        marker = _marker(doc)
        key,index,cam,state = marker['requestId'],marker['frame'],marker['camera'],marker['state']
        if (not re.fullmatch('[a-f0-9]{32}',key) or not re.fullmatch('[a-f0-9]{32}',marker['uploadId'])
                or type(index)!=int or index<0 or not _number(marker['capturedAt'])
                or not _number(state['clock']) or len(cam['matrix'])!=16
                or not all(map(_number,cam['matrix'])) or cam['lens'] not in ('front','rear')):
            raise ValueError('Invalid recording marker')
        encoded=json.dumps(marker,allow_nan=False,separators=(',',':'))
    except (KeyError,TypeError,AttributeError) as exc:
        raise ValueError('Missing recording marker') from exc
    with world.lock,world.db:
        active=world.s.get('residentRecording') or {}
        action=world.s.get('activity') or {}
        if not (key==active.get('id') or (key==action.get('id') and action.get('action')=='video')):
            raise ValueError('No active recording for marker')
        _check_request(world,key,cam['lens'],state,index)
        db=world.db
        if db.execute('SELECT 1 FROM capture_boundaries WHERE request=? AND frame=?',(key,index)).fetchone():
            raise ValueError('Already uploaded recording frame')
        db.execute('INSERT OR IGNORE INTO capture_uploads VALUES(?,?,?,?)',(key,index,encoded,time.time()+180))
        prior=db.execute('SELECT marker FROM capture_uploads WHERE request=? AND frame=?',(key,index)).fetchone()
        if json.loads(prior[0])!=marker:raise ValueError('Conflicting recording marker')
    return dict(requestId=key,frame=index,uploadId=marker['uploadId'])


def pending(db,key):
    """Studio skips only this capture. No waiting inside the claim transaction."""
    deadline=db.execute('SELECT min(deadline) FROM capture_uploads WHERE request=?',(key,)).fetchone()[0]
    if deadline is None:return False
    if deadline<=time.time():
        error='Unresolved physical recording: accepted frame upload timed out.'
        db.execute("""UPDATE renders SET status='failed',error=?,
                      recipe=json_set(recipe,'$.capturePhysical.status','unresolved',
                                      '$.capturePhysical.reason',?)
                      WHERE id=? AND status='queued'""",(error,error,key))
    return True


def _upload_target(world,doc):
    key,index=doc['requestId'],doc['frame']
    row=world.db.execute('SELECT marker,deadline FROM capture_uploads WHERE request=? AND frame=?',
                         (key,index)).fetchone()
    if not row:
        if 'uploadId' in doc:raise ValueError('Unknown recording upload')
        _check_request(world,key,doc['camera']['lens'],doc['state'],index)
        return None
    if row[1]<=time.time() or json.loads(row[0])!=_marker(doc):
        raise ValueError('Expired or mismatched recording upload')
    if (world.s.get('residentRecording') or {}).get('id')==key:return None
    # Action video can be waiting for its Android shutter acknowledgement.
    job=world.db.execute('SELECT status,recipe FROM renders WHERE id=?',(key,)).fetchone()
    if not job and (world.s.get('activity') or {}).get('id')==key:return None
    if not job or job[0]!='queued':raise ValueError('Recording no longer queued')
    plan=json.loads(job[1])
    if (plan.get('physicalRequest')!=key or plan.get('capturePhysical',{}).get('requestId')!=key
            or plan['kind']!='video' or plan['lens']!=doc['camera']['lens'] or index>=plan['frames']
            or plan.get('portraitDigest')!=doc['state'].get('portraitDigest')):
        raise ValueError('Recording exposure differs from queued capture')
    return plan
