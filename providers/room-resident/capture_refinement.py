"""Private, content-addressed accepted scenes. No world restore or wall-clock tick here."""
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import sqlite3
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


def init_retained(db):
    db.execute("CREATE TABLE IF NOT EXISTS owner_capture_sources(id TEXT PRIMARY KEY, receipt TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS owner_capture_source_refs(request TEXT PRIMARY KEY, source TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS owner_capture_source_reservations(source TEXT PRIMARY KEY, session TEXT NOT NULL, proof TEXT NOT NULL)")
    import wardrobe_checkpoint
    wardrobe_checkpoint.init_interactive_patches(db)
    existed=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner_capture_source_deliveries'").fetchone()
    db.execute("""CREATE TABLE IF NOT EXISTS owner_capture_source_deliveries(
        ordinal INTEGER PRIMARY KEY AUTOINCREMENT, viewer TEXT NOT NULL, source TEXT NOT NULL,
        UNIQUE(viewer,source))""")
    if not existed:
        # Existing archived frames were published before durable delivery
        # bookkeeping. Preserve them rather than guessing nobody clicked.
        db.execute("INSERT INTO owner_capture_source_deliveries(viewer,source) SELECT 'legacy',id FROM owner_capture_sources")


def capture_delivered(db,viewer,source):
    if retained(db,source):
        db.execute("INSERT OR IGNORE INTO owner_capture_source_deliveries(viewer,source) VALUES(?,?)",(viewer,source))


def acknowledge_delivery(db,viewer,source,pending):
    # ACK only retires deliveries strictly earlier than the acknowledged
    # frame. A later frame may already be in transit. Pending browser
    # shutter POSTs keep their earlier exact source even across restart.
    row=db.execute("SELECT ordinal FROM owner_capture_source_deliveries WHERE viewer=? AND source=?",(viewer,source)).fetchone()
    if not row:return
    for item in db.execute("SELECT ordinal,source FROM owner_capture_source_deliveries WHERE viewer=? AND ordinal<?",(viewer,row[0])).fetchall():
        if item[1] not in pending:db.execute("DELETE FROM owner_capture_source_deliveries WHERE ordinal=?",(item[0],))



def retained(db, key):
    if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{32}',key):return None
    row=db.execute('SELECT receipt FROM owner_capture_sources WHERE id=?',(key,)).fetchone()
    return json.loads(row[0]) if row else None


def prune_retained(world,data,keep):
    # Keep the current accepted source, actual delivered/acknowledged
    # viewer sources, and every durable click reference. No timer or
    # fixed source-count limit may delete a requested exposure.
    with world.lock:
        obsolete=[]
        with world.db:
            rows=world.db.execute("""SELECT id,receipt FROM owner_capture_sources
                WHERE id NOT IN (SELECT source FROM owner_capture_source_refs)
                AND id NOT IN (SELECT source FROM owner_capture_source_deliveries)""").fetchall()
            for row in rows:
                if row[0] in keep:continue
                receipt=json.loads(row[1])
                world.db.execute('DELETE FROM owner_capture_sources WHERE id=?',(row[0],))
                world.db.execute('DELETE FROM owner_capture_source_wardrobe WHERE source=?',(row[0],))
                obsolete.append(_path(data,receipt['digest']))
            import wardrobe_checkpoint
            obsolete.extend(wardrobe_checkpoint.prune_interactive(world.db) or [])
        # Only after durable reference removal, while owner lock still fences reuse.
        for path in obsolete:path.unlink(missing_ok=True)

def _overlay(data,digest):
    return _path(data,digest).with_suffix('.view.json')


def _source_body(data,ref):
    raw=_decode(_path(data,ref['digest']).read_bytes())
    if hashlib.sha256(raw).hexdigest()!=ref['digest'] or len(raw)!=ref['bytes']:
        raise ValueError('Changed retained accepted source')
    doc=json.loads(raw)
    if doc['physical'].get('format')=='room-physical-reference/1':
        return materialize_wardrobe_reference(data,doc)
    return doc

def materialize_wardrobe_reference(data,doc):
    # Resolve the original accepted source only, never the current World.
    import wardrobe_checkpoint
    physical=doc['physical'];ref=physical['wardrobeReference']
    with sqlite3.connect('file:'+str(Path(data)/'room.sqlite')+'?mode=ro',uri=True) as db:
        anchor,patch=wardrobe_checkpoint.read_interactive_source(db,doc['requestId'],ref)
    if anchor.get('signature')!=ref['patternSignature'] or patch['pattern'].get('signature')!=ref['patternSignature']:
        raise ValueError('Changed retained pattern identity')
    payload=physical['payload'];body=payload['body'];native=body['native'];extras=native['native']
    controller=patch['controller']
    if native['garments']['textilesSignature']!=ref['patternSignature']:raise ValueError('Changed retained garment signature')
    actual=dict(patch['native']);posed=[]
    for item in extras['posed']:
        original=actual['posed'][item['ordinal']]
        if original['name']!=item['name']:raise ValueError('Changed retained posed mesh identity')
        posed.append({**original,**({'color':item['color']} if 'color' in item else {})})
    actual['posed']=posed
    if extras.get('fastening') not in (None,{'$room':'undefined'}):actual['fastening']=extras['fastening']
    native['native']=actual
    native['garments']={**controller['garment'],'textiles':{'signature':ref['patternSignature'],
        'pattern':{'format':'wardrobe-interactive-source/1','signature':ref['patternSignature'],'anchor':anchor,'patch':patch['pattern']}}}
    native['tissue']=controller['tissue'];native['locks']=controller['locks']
    physical['format']='room-physical/1';del physical['wardrobeReference']
    return doc

def materialized_source(data,source):
    # A private on-demand warm-mount envelope. Retained source receipt
    # remains the original compact identity; the derived bytes get their
    # own exact content digest and camera-preserving binding.
    doc=_source_body(data,source)
    if source.get('wardrobeReference'):
        binding=dict(source=source,requestId=source['id'],camera=doc['camera'])
        raw=_bound_document(data,binding,verified_source=doc)
        digest=hashlib.sha256(raw).hexdigest();doc=json.loads(raw)
        path=_overlay(data,digest)
        if not path.is_file():
            fd,tmp=tempfile.mkstemp(dir=path.parent)
            try:
                with os.fdopen(fd,'w') as f:json.dump(binding,f,allow_nan=False,separators=(',',':'));f.flush();os.fsync(f.fileno())
                os.replace(tmp,path)
            finally:Path(tmp).unlink(missing_ok=True)
    else:
        raw=read_snapshot(data,source['digest']);digest=source['digest']
    return raw,digest,doc

def _compact(value):
    return json.dumps(value,allow_nan=False,separators=(',',':')).encode()


class MountedSource:
    """Keep one canonical encoding of the large, camera-independent payload."""
    def __init__(self,source,document):
        self.digest=source['digest']
        self.document=document
        self.physical=_compact(document['physical'])

    def chunks(self,doc):
        # Identical bytes and field order to _compact(doc), including nested
        # escapes. Avoid another physical serialization and a giant join.
        yield b'{'
        for i,(key,value) in enumerate(doc.items()):
            if i:yield b','
            yield _compact(key)+b':'
            yield self.physical if key=='physical' else _compact(value)
        yield b'}'


def _bound_document(data,binding,*,verified_source=None,include_document=False):
    mounted=verified_source if isinstance(verified_source,MountedSource) else None
    if mounted:
        if mounted.digest!=binding['source']['digest']:raise ValueError('Wrong canonical shutter digest')
        verified_source=mounted.document
    doc=_source_body(data,binding['source']) if verified_source is None else dict(verified_source,state=dict(verified_source['state']))
    source=binding['source']
    if (doc.get('requestId')!=source['id'] or doc['capturedAt']!=source['capturedAt']
            or doc['state']['clock']!=source['clock'] or doc['state'].get('portraitDigest')!=source['portraitDigest']
            or doc['state']['roomRevision']!=source['roomRevision']):
        raise ValueError('Wrong canonical shutter source')
    doc['requestId']=binding['requestId']
    doc['camera']=binding['camera']
    doc['state']['lens']=binding['camera']['lens']
    if not include_document:return _compact(doc)
    return (mounted.chunks(doc) if mounted else (_compact(doc),)),doc


# Ordinary physical frames can reserve immutable accepted material before
# the renderer's asynchronous document upload. A reservation is NOT a
# delivered frame, a photo, or a ready source. Only completed archive
# acknowledgement can publish the frozen ordinary pose.
_RESERVATION_FIELDS=('id','clock','capturedAt','portraitDigest','roomRevision','quiltSeq','shopSeq','physicalEpoch','cameraBases','wardrobeReference')

def _reservation_proof(value):
    if not isinstance(value,dict) or not all(k in value for k in _RESERVATION_FIELDS):
        raise ValueError('Incomplete accepted source reservation')
    proof={k:value[k] for k in _RESERVATION_FIELDS}
    ref=proof['wardrobeReference']
    if (not isinstance(proof['id'],str) or not re.fullmatch('[a-f0-9]{32}',proof['id'])
            or not _number(proof['clock']) or not _number(proof['capturedAt'])
            or not isinstance(ref,dict) or not all(isinstance(ref.get(k),str) for k in ('sha256','anchorDigest','patchDigest','patternSignature'))
            or not all(re.fullmatch('[a-f0-9]{64}',ref[k]) for k in ('sha256','anchorDigest','patchDigest'))
            or hashlib.sha256((ref['anchorDigest']+':'+ref['patchDigest']).encode()).hexdigest()!=ref['sha256']
            or not isinstance(proof['cameraBases'],dict)
            or not all(k in proof['cameraBases'] for k in ('eyes','phone','follow','room','eyePosition'))):
        raise ValueError('Invalid accepted source reservation')
    return proof

def _marker_for_reference(world,proof):
    import wardrobe_checkpoint
    marker=wardrobe_checkpoint.current_marker(world,proof['portraitDigest'])
    part=(marker or {}).get('interactive') or {}
    ref=proof['wardrobeReference']
    if (not marker or marker['frameClock']!=proof['clock'] or marker['sha256']!=ref['sha256']
            or part.get('anchorDigest')!=ref['anchorDigest'] or part.get('patchDigest')!=ref['patchDigest']
            or marker['identity']['quiltSeq']!=proof['quiltSeq'] or marker['identity']['shopSeq']!=proof['shopSeq']):
        raise ValueError('Retained reference does not identify accepted material')
    return marker

def reserve_retained(world,value,session,*,current=None):
    import wardrobe_checkpoint
    proof=_reservation_proof(value)
    if not isinstance(session,str) or not session:raise ValueError('Missing accepted source session')
    key=proof['id'];encoded=json.dumps(proof,allow_nan=False,separators=(',',':'))
    with world.lock,world.db:
        if current is not None and not current():raise ValueError('Superseded capture source session')
        if proof['physicalEpoch']!=world.s.get('physicalEpoch') or proof['roomRevision']!=world.s['roomRevision']:
            raise ValueError('Expired accepted source boundary')
        init_retained(world.db)
        old=retained(world.db,key)
        if old:
            if _reservation_proof(old)!=proof:raise ValueError('Cannot replace an accepted source')
            return dict(status='ready',source=old)
        reserved=world.db.execute('SELECT session,proof FROM owner_capture_source_reservations WHERE source=?',(key,)).fetchone()
        if reserved:
            if reserved[0]!=session or json.loads(reserved[1])!=proof:raise ValueError('Changed accepted source reservation')
            return dict(status='reserved',id=key,clock=proof['clock'])
        # A superseded renderer never displayed a reservation. Actual ready
        # sources and every delivered/click pin are independent of this table.
        retired=world.db.execute('SELECT source FROM owner_capture_source_reservations WHERE session<>?',(session,)).fetchall()
        for (source,) in retired:
            if not retained(world.db,source):
                world.db.execute('DELETE FROM owner_capture_source_wardrobe WHERE source=?',(source,))
            world.db.execute('DELETE FROM owner_capture_source_reservations WHERE source=?',(source,))
        marker=_marker_for_reference(world,proof)
        wardrobe_checkpoint.pin_interactive_source(world.db,key,marker)
        world.db.execute('INSERT INTO owner_capture_source_reservations VALUES(?,?,?)',(key,session,encoded))
    return dict(status='reserved',id=key,clock=proof['clock'])

def cancel_retained_reservation(world,key,session,*,current=None):
    if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{32}',key):raise ValueError('Invalid accepted source')
    with world.lock,world.db:
        if current is not None and not current():raise ValueError('Superseded capture source session')
        init_retained(world.db)
        ready=retained(world.db,key)
        if ready:return dict(status='ready',source=ready)
        row=world.db.execute('SELECT session FROM owner_capture_source_reservations WHERE source=?',(key,)).fetchone()
        if row and row[0]==session:
            world.db.execute('DELETE FROM owner_capture_source_reservations WHERE source=?',(key,))
            world.db.execute('DELETE FROM owner_capture_source_wardrobe WHERE source=?',(key,))
            return dict(status='cancelled',id=key)
        return dict(status='unavailable',id=key)

def save_retained(world,data,compressed,*,current=None,eye_viewer=None,eye_pins=None,reservation_session=None):
    # Trusted renderer only. One immutable physical source may serve any
    # number of independent owner shutters. Neither current state nor a
    # later owner request is used to recreate its geometry.
    raw=_decode(compressed);doc=json.loads(raw)
    try:key,camera,state=_validate(doc,allow_reference=True)
    except (TypeError,KeyError,AttributeError) as exc:raise ValueError('Incomplete retained accepted scene') from exc
    bases=doc.get('cameraBases')
    if doc['frame']!=0 or not isinstance(bases,dict) or not all(k in bases for k in ('eyes','phone','follow','room','eyePosition')):
        raise ValueError('Missing accepted camera bases')
    digest=hashlib.sha256(raw).hexdigest()
    rec=dict(id=key,digest=digest,bytes=len(raw),clock=state['clock'],capturedAt=doc['capturedAt'],
             portraitDigest=state.get('portraitDigest'),roomRevision=state['roomRevision'],cameraBases=bases,
             quiltSeq=(state.get('quiltSurface') or {}).get('seq'),shopSeq=(state.get('textiles') or {}).get('seq'))
    ref=doc['physical'].get('wardrobeReference') if doc['physical'].get('format')=='room-physical-reference/1' else None
    if ref:rec['wardrobeReference']=ref
    if 'physicalEpoch' in state:rec['physicalEpoch']=state['physicalEpoch']
    if 'eyeBoundary' in doc:
        boundary=doc['eyeBoundary']
        if (not isinstance(boundary,dict) or type(boundary.get('recovered')) is not bool
                or type(boundary.get('materialPending')) is not bool
                or not _number(boundary.get('poseAt')) or not 0<boundary['poseAt']<=doc['capturedAt']):
            raise ValueError('Invalid eye boundary')
        rec.update({k:boundary[k] for k in ('poseAt','materialPending','recovered')})
    encoded=json.dumps(rec,allow_nan=False,separators=(',',':'))
    path=_path(data,digest);path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:f.write(compressed);f.flush();os.fsync(f.fileno())
        with world.lock,world.db:
            if current is not None and not current():raise ValueError('Superseded capture source session')
            if 'eyeBoundary' in doc and state.get('physicalEpoch')!=world.s.get('physicalEpoch'):
                raise ValueError('Expired physical epoch')
            init_retained(world.db)
            old=retained(world.db,key)
            if ref and not old:
                import wardrobe_checkpoint
                reserved=world.db.execute('SELECT session,proof FROM owner_capture_source_reservations WHERE source=?',(key,)).fetchone()
                if reserved:
                    if reserved[0]!=reservation_session or json.loads(reserved[1])!=_reservation_proof(rec):
                        raise ValueError('Changed accepted source reservation')
                    pin=world.db.execute('SELECT anchor,patch FROM owner_capture_source_wardrobe WHERE source=?',(key,)).fetchone()
                    if not pin or tuple(pin)!=(ref['anchorDigest'],ref['patchDigest']):raise ValueError('Reserved source material missing')
                else:
                    # Legacy/cold/explicit archive still binds to the current
                    # actual marker exactly as before.
                    marker=_marker_for_reference(world,rec)
                    wardrobe_checkpoint.pin_interactive_source(world.db,key,marker)
            if old and old!=rec:raise ValueError('Cannot replace an accepted source')
            if not old and state['roomRevision']!=world.s['roomRevision']:
                raise ValueError('Expired retained source revision')
            os.replace(tmp,path)
            world.db.execute('INSERT OR IGNORE INTO owner_capture_sources VALUES(?,?)',(key,encoded))
            world.db.execute('DELETE FROM owner_capture_source_reservations WHERE source=?',(key,))
            if eye_viewer:
                # A child may still encode this actual source when the next
                # accepted material interval arrives. Keep it through real ACK.
                world.db.execute("DELETE FROM owner_capture_source_deliveries WHERE viewer LIKE 'resident-eye:%' AND viewer<>?",(eye_viewer,))
                if eye_pins is not None:
                    # Actual transport slots, not a timer or arbitrary source
                    # count: the displayed, in-flight, queued and encoding poses.
                    keep=set(eye_pins)|{key}
                    for item in world.db.execute('SELECT source FROM owner_capture_source_deliveries WHERE viewer=?',(eye_viewer,)).fetchall():
                        if item[0] not in keep:world.db.execute('DELETE FROM owner_capture_source_deliveries WHERE viewer=? AND source=?',(eye_viewer,item[0]))
                    for item in world.db.execute('SELECT id FROM owner_capture_sources ORDER BY rowid').fetchall():
                        if item[0] in keep:capture_delivered(world.db,eye_viewer,item[0])
                else:capture_delivered(world.db,eye_viewer,key)
    finally:Path(tmp).unlink(missing_ok=True)
    return rec


def bind_retained(world,data,request,source,*,return_document=False,verified_source=None):
    # The click already durably owns source ID and camera. Materialize a
    # small content-addressed envelope rather than duplicate its large
    # immutable physical packet. Retry produces the same digest.
    camera={k:request['view'][k] for k in ('matrix','fov','near','far','focus')}
    camera['lens']=request['lens']
    binding=dict(source=source,requestId=request['id'],camera=camera)
    chunks,doc=_bound_document(data,binding,verified_source=verified_source,include_document=True)
    key,camera,state=_validate(doc)
    signature=hashlib.sha256()
    size=0
    for chunk in chunks:
        signature.update(chunk)
        size+=len(chunk)
    digest=signature.hexdigest()
    receipt=dict(frame=0,clock=state['clock'],capturedAt=source['capturedAt'],digest=digest,
                 bytes=size,packedBytes=_path(data,source['digest']).stat().st_size,camera=camera,
                 portraitDigest=source['portraitDigest'],roomRevision=source['roomRevision'])
    serialized=json.dumps(receipt,allow_nan=False,separators=(',',':'))
    path=_overlay(data,digest);fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:json.dump(binding,f,allow_nan=False,separators=(',',':'));f.flush();os.fsync(f.fileno())
        with world.lock,world.db:
            row=world.db.execute('SELECT request,status FROM owner_view_captures WHERE id=?',(key,)).fetchone()
            if not row or row['status']!='queued' or json.loads(row['request'])!=request:
                raise ValueError('Retained owner capture changed')
            old=world.db.execute('SELECT receipt FROM capture_boundaries WHERE request=? AND frame=0',(key,)).fetchone()
            if old and old[0]!=serialized:raise ValueError('Cannot replace an accepted exposure')
            os.replace(tmp,path)
            world.db.execute('INSERT OR IGNORE INTO capture_boundaries VALUES(?,?,?)',(key,0,serialized))
    finally:Path(tmp).unlink(missing_ok=True)
    return (receipt,doc) if return_document else receipt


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
    path=_path(data,digest)
    raw=_decode(path.read_bytes()) if path.is_file() else _bound_document(data,json.loads(_overlay(data,digest).read_text()))
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('Changed accepted scene')
    return raw


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _validate(doc,allow_reference=False):
    key = doc['requestId']
    camera, state, physical = doc['camera'], doc['state'], doc['physical']
    identity = physical['identity']
    if (doc.get('version') != 1 or not re.fullmatch('[a-f0-9]{32}', key)
            or physical.get('format') not in (('room-physical/1','room-physical-reference/1') if allow_reference else ('room-physical/1',))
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
        digest=json.loads(receipt)['digest']
        _path(data,digest).unlink(missing_ok=True)
        _overlay(data,digest).unlink(missing_ok=True)
    db.execute('DELETE FROM capture_uploads WHERE request=?', (key,))
    db.execute('DELETE FROM capture_boundaries WHERE request=?', (key,))
    init_retained(db);db.execute('DELETE FROM owner_capture_source_refs WHERE request=?',(key,))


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
