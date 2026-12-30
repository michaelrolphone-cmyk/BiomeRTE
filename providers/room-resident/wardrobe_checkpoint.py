"""Durable exact renderer-owned wardrobe, in the existing Room SQLite transaction.

A snapshot is a private opaque physical checkpoint; never include its arrays
in World state, model prompts, owner-facing state or media. Its identity is the
coherent accepted body/material boundary, not a current wall-clock target.
"""
import gzip,hashlib,json,math,sqlite3,base64,io,binascii,struct,os,tempfile
from pathlib import Path
from copy import deepcopy
import articulation,physical_state

FORMAT='wardrobe-native/1'
# The existing complete execution checkpoint resource envelope, not a new
# garment size or physical time cap.
LIMIT=256<<20

def _sha(raw):return hashlib.sha256(raw).hexdigest()
def _json(value):return json.dumps(value,separators=(',',':'),sort_keys=True,allow_nan=False)
def _pose(value):return articulation._body_pose(value)
def _pose_equal(a,b):
    e=articulation._body_error(_pose(a),_pose(b))
    return e is not None and e['maxJointErrorDegrees']<=1e-5 and e['pelvisErrorM']<=1e-8

def _room_identity(s,portrait,frame=None):
    a=s.get('activity') or {};root=s
    if a and frame and a.get('physicalOrigin') and type(frame.get('elapsed')) in (int,float):
        from world import sample
        root=sample(s,a['start']+frame['elapsed'])
    return dict(revision=s.get('roomRevision'),actionId=(s.get('activity') or {}).get('id',''),
        portraitDigest=portrait,outfit=s.get('outfit'),patternVersion=s.get('outfitPatternVersion'),
        fit=s.get('wardrobeFitScales'),root=[root.get(k) for k in ('x','z','yaw','posture')],
        quiltSeq=(s.get('quiltSurface') or {}).get('seq'),shopSeq=(s.get('textiles') or {}).get('seq'))

_UNPREPARED=object()

def prepare(row):
    """Validate immutable payload bytes without holding World authority lock.

    The returned record is local-only and bound to this exact request row;
    store rechecks current owner, fit, frame and room identities under lock.
    """
    if not isinstance(row,dict):return False
    if 'interactive' in row:
        try:
            part=row['interactive']
            if not isinstance(part,dict) or set(part)-{'anchorDigest','patchDigest','anchorPacked','patchPacked'}:return False
            if row.get('blob') is not None or row.get('packed') is not None:return False
            ad,pd=part['anchorDigest'],part['patchDigest']
            if any(not isinstance(d,str) or len(d)!=64 or any(c not in '0123456789abcdef' for c in d) for d in (ad,pd)):return False
            digest=_sha((ad+':'+pd).encode())
            if digest!=row['sha256']:return False
            def member(value,want):
                packed=base64.b64decode(value,validate=True)
                if len(packed)>LIMIT:raise ValueError('checkpoint resource envelope')
                with gzip.GzipFile(fileobj=io.BytesIO(packed)) as f:raw=f.read(LIMIT+1)
                if len(raw)>LIMIT or _sha(raw)!=want:raise ValueError('checkpoint content')
                return packed,raw,json.loads(raw)
            packed,raw,patch=member(part['patchPacked'],pd)
            if not isinstance(patch,dict) or patch.get('format')!=FORMAT or (patch.get('pattern') or {}).get('format')!='wardrobe-interactive-pattern/1' or not isinstance(patch.get('native'),dict):return False
            anchor=None
            if 'anchorPacked' in part:
                a,ar,parsed=member(part['anchorPacked'],ad)
                if not isinstance(parsed,dict) or parsed.get('format')!='wardrobe-interactive-anchor/1' or parsed.get('signature')!=patch['pattern'].get('signature'):return False
                anchor=(a,len(ar))
            return (row,digest,len(raw),packed,ad,pd,anchor,patch['pattern'].get('signature'))
        except (TypeError,ValueError,KeyError,OverflowError,OSError,binascii.Error,EOFError,AttributeError):return False
    blob=row.get('blob');compressed=row.get('packed')
    if blob is None and compressed is None:return None
    if blob is not None and not isinstance(blob,str) or compressed is not None and (not isinstance(compressed,str) or blob is not None):return False
    try:
        packed=None
        # Transport compression is retained byte-for-byte in the
        # durable SQLite slot; avoid compressing 65MB of physical state
        # twice. Validate decoded shape/content digest independently.
        if compressed is not None:
            packed=base64.b64decode(compressed,validate=True)
            if len(packed)>LIMIT:return False
            with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:raw=stream.read(LIMIT+1)
        else:raw=blob.encode('utf-8')
        size=len(raw)
        if size>LIMIT:return False
        parsed=json.loads(raw)
        if not isinstance(parsed,dict) or parsed.get('format')!=FORMAT or not isinstance(parsed.get('pattern'),dict) or parsed['pattern'].get('format')!='wardrobe-physical/1' or not isinstance(parsed.get('native'),dict):return False
        digest=_sha(raw)
        if digest!=row['sha256']:return False
        del parsed
        if packed is None:packed=gzip.compress(raw,compresslevel=1,mtime=0)
        return (row,digest,size,packed)
    except (TypeError,ValueError,KeyError,OverflowError,OSError,binascii.Error,EOFError):return False

_WIDTH={'Float32Array':4,'Float64Array':8,'Int32Array':4,'Int16Array':2,'Int8Array':1,'Uint32Array':4,'Uint16Array':2,'Uint8Array':1,'Uint8ClampedArray':1}

def binary_parts(raw):
    raw=memoryview(raw)
    if len(raw)<12 or bytes(raw[:4])!=b'BRP1':raise ValueError('Invalid binary checkpoint')
    m,n=struct.unpack_from('<II',raw,4);start=12+4*n
    if start+m>len(raw):raise ValueError('Invalid binary metadata')
    meta=json.loads(raw[start:start+m].tobytes());offset=start+m;parts=[]
    for i in range(n):
        size=struct.unpack_from('<I',raw,12+4*i)[0]
        if offset+size>len(raw):raise ValueError('Invalid binary array span')
        parts.append(raw[offset:offset+size]);offset+=size
    if offset!=len(raw):raise ValueError('Unexpected binary bytes')
    def check(x):
        if isinstance(x,list):
            for v in x:check(v)
        elif isinstance(x,dict):
            if x.get('$room') in _WIDTH:
                k=x.get('part');count=x.get('length')
                if type(k) is not int or not 0<=k<len(parts) or type(count) is not int or count<0 or len(parts[k])!=count*_WIDTH[x['$room']]:
                    raise ValueError('Invalid binary array descriptor')
            else:
                for v in x.values():check(v)
    check(meta)
    return meta,parts

def binary_materialize(raw):
    meta,parts=binary_parts(raw)
    def expand(x):
        if isinstance(x,list):return [expand(v) for v in x]
        if isinstance(x,dict):
            if x.get('$room') in _WIDTH:return {**{k:v for k,v in x.items() if k!='part'},'data':base64.b64encode(parts[x['part']]).decode()}
            return {k:expand(v) for k,v in x.items()}
        return x
    return expand(meta)

def _db_data(db):
    row=next(r for r in db.execute('PRAGMA database_list') if r[1]=='main')
    return Path(row[2]).parent

def _binary_file(data,digest):
    if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):raise ValueError('Invalid patch digest')
    return Path(data)/'.wardrobe-patches'/(digest+'.bin')

def prepare_binary_request(raw,data):
    # One request and one immutable file: no base64/gzip copy of the dynamic
    # arrays, no second SQLite BLOB write. Exact owner/frame validation is
    # still performed under the existing joint transaction.
    tmp=None
    try:
        m=struct.unpack_from('<I',raw,0)[0]
        if not 0<m<len(raw)-4:raise ValueError('Invalid binary request')
        packet=json.loads(raw[4:m+4]);row=packet['wardrobeState'];part=row['interactive'];payload=memoryview(raw)[m+4:]
        if set(part)-{'anchorDigest','patchDigest','patchEncoding','anchorPacked'} or part.get('patchEncoding')!='binary/1' or row.get('blob') is not None or row.get('packed') is not None:raise ValueError('Invalid binary reference')
        ad,pd=part['anchorDigest'],part['patchDigest']
        dest=_binary_file(data,pd);_binary_file(data,ad)
        digest=_sha((ad+':'+pd).encode())
        if digest!=row['sha256'] or _sha(payload)!=pd:raise ValueError('Changed binary checkpoint')
        meta,_=binary_parts(payload)
        if meta.get('format')!=FORMAT or (meta.get('pattern') or {}).get('format')!='wardrobe-interactive-pattern/1' or not isinstance(meta.get('native'),dict):raise ValueError('Invalid binary wardrobe shape')
        anchor=None
        if 'anchorPacked' in part:
            a=base64.b64decode(part['anchorPacked'],validate=True)
            with gzip.GzipFile(fileobj=io.BytesIO(a)) as f:ar=f.read(LIMIT+1)
            parsed=json.loads(ar)
            if len(ar)>LIMIT or _sha(ar)!=ad or parsed.get('format')!='wardrobe-interactive-anchor/1' or parsed.get('signature')!=meta['pattern'].get('signature'):raise ValueError('Changed binary anchor')
            anchor=(a,len(ar))
        dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True);fd,tmp=tempfile.mkstemp(prefix='.pending-',dir=dest.parent)
        with os.fdopen(fd,'wb') as f:f.write(payload);f.flush();os.fsync(f.fileno())
        return packet,(row,digest,len(payload),b'',ad,pd,anchor,meta['pattern'].get('signature'),tmp)
    except (TypeError,ValueError,KeyError,OverflowError,OSError,binascii.Error,EOFError,AttributeError,struct.error):
        if tmp:Path(tmp).unlink(missing_ok=True)
        return None,None

def discard_prepared(prepared):
    if isinstance(prepared,tuple) and len(prepared)==9:Path(prepared[-1]).unlink(missing_ok=True)

def store(world,row,portrait,*,prepared=_UNPREPARED):
    """Called only after accepted complete renderer scene, under World lock+db.

    Room material sequences must already be the exact durable accepted room
    boundary (normal room/workshop receipts may still carry semantic effects).
    A failed write never replaces the preceding complete physical packet.
    """
    s=world.s;a=s.get('activity') or {}
    if not isinstance(row,dict) or set(row)-{'identity','frame','blob','sha256','packed','interactive'} or not {'identity','frame','blob','sha256'}<=set(row):return False
    ident=row['identity'];frame=row['frame'];blob=row['blob'];compressed=row.get('packed')
    if not isinstance(ident,dict) or not isinstance(frame,dict) or blob is not None and not isinstance(blob,str) or compressed is not None and (not isinstance(compressed,str) or blob is not None):return False
    if ident!=_room_identity(s,portrait,frame) or not portrait or not ident['patternVersion']:return False
    if frame.get('id')!=ident['actionId'] or frame.get('epoch')!=s.get('physicalEpoch'):return False
    clock=frame.get('clock');t=frame.get('elapsed')
    if type(clock) not in (int,float) or not math.isfinite(clock):return False
    moving=bool(a.get('physicalOrigin'))
    if moving:
        if type(t) not in (int,float) or not math.isfinite(t):return False
    elif t is not None:return False
    try:
        pose=_pose(frame.get('pose'))
        if pose is None:return False
        packed=None;compact=None;binary_temp=None
        if blob is None and compressed is None and 'interactive' not in row:
            # Refer only to the currently verified exact same body material;
            # room-only accepted intervals may change quilt/workshop seq,
            # never the wardrobe geometry, pose or physical owner.
            try:old=world.db.execute('SELECT marker FROM wardrobe_physical_checkpoint WHERE id=1').fetchone()
            except sqlite3.OperationalError:return False
            if not old:return False
            old=json.loads(old[0]);same=lambda x:{k:v for k,v in x.items() if k not in ('quiltSeq','shopSeq')}
            if (old['sha256']!=row['sha256'] or (s.get('_wardrobeCheckpoint') or {}).get('sha256')!=old['sha256'] or
                old['physicalEpoch']!=frame['epoch'] or old['frameClock']!=clock or old['frameElapsed']!=t or
                same(old['identity'])!=same(ident) or not _pose_equal(old['pose'],pose)):return False
            digest=old['sha256'];size=old['bytes'];compact=old.get('interactive')
        else:
            verified=prepare(row) if prepared is _UNPREPARED else prepared
            if not verified or verified[0] is not row or verified[1]!=row['sha256']:return False
            _,digest,size,packed=verified[:4]
            if len(verified) in (8,9):
                ad,pd,anchor,signature=verified[4:8]
                if len(verified)==9:binary_temp=verified[8]
                if not isinstance(signature,str):return False
                world.db.execute('CREATE TABLE IF NOT EXISTS wardrobe_interactive_anchor (digest TEXT PRIMARY KEY, bytes INTEGER NOT NULL, payload BLOB NOT NULL)')
                world.db.execute('CREATE TABLE IF NOT EXISTS wardrobe_anchor_identity (digest TEXT PRIMARY KEY, signature TEXT NOT NULL)')
                if anchor is not None:
                    world.db.execute('INSERT OR IGNORE INTO wardrobe_interactive_anchor VALUES(?,?,?)',(ad,anchor[1],anchor[0]))
                    world.db.execute('INSERT OR IGNORE INTO wardrobe_anchor_identity VALUES(?,?)',(ad,signature))
                known=world.db.execute('SELECT a.bytes,i.signature FROM wardrobe_interactive_anchor a LEFT JOIN wardrobe_anchor_identity i ON i.digest=a.digest WHERE a.digest=?',(ad,)).fetchone()
                if not known:return False
                matched=known[1]
                if matched is None:
                    # Legacy retained anchors predate the validated metadata.
                    # Verify their immutable bytes once, then use the small
                    # identity row for each subsequent accepted patch.
                    prior=world.db.execute('SELECT payload FROM wardrobe_interactive_anchor WHERE digest=?',(ad,)).fetchone()
                    if not prior:return False
                    with gzip.GzipFile(fileobj=io.BytesIO(prior[0])) as f:raw=f.read(LIMIT+1)
                    if len(raw)!=known[0] or len(raw)>LIMIT or _sha(raw)!=ad:return False
                    parsed=json.loads(raw)
                    if parsed.get('format')!='wardrobe-interactive-anchor/1' or not isinstance(parsed.get('signature'),str):return False
                    matched=parsed['signature']
                    world.db.execute('INSERT OR IGNORE INTO wardrobe_anchor_identity VALUES(?,?)',(ad,matched))
                if matched!=signature:return False
                compact=dict(anchorDigest=ad,patchDigest=pd,anchorBytes=known[0],**({'patchEncoding':'binary/1'} if binary_temp else {}))
        # Keep the previous verified material+body boundary if anything fails.
        prior=deepcopy(a.get('physicalFrame'))
        if moving and not physical_state.capture(s,a,{'physicalEpoch':frame['epoch'],'physicalFrame':frame}):return False
        marker=dict(identity=ident,physicalEpoch=frame['epoch'],frameClock=clock,frameElapsed=t,pose=pose,sha256=digest,bytes=size)
        if compact:marker['interactive']=compact
        try:
            world.db.execute('CREATE TABLE IF NOT EXISTS wardrobe_physical_checkpoint (id INTEGER PRIMARY KEY CHECK(id=1), marker TEXT NOT NULL, payload BLOB NOT NULL)')
            if packed is None:world.db.execute('UPDATE wardrobe_physical_checkpoint SET marker=? WHERE id=1',(_json(marker),))
            else:
                if compact:
                    init_interactive_patches(world.db)
                    if binary_temp:
                        dest=_binary_file(_db_data(world.db),compact['patchDigest'])
                        os.replace(binary_temp,dest)
                        dfd=os.open(dest.parent,os.O_RDONLY)
                        try:os.fsync(dfd)
                        finally:os.close(dfd)
                    world.db.execute('INSERT OR IGNORE INTO wardrobe_interactive_patch VALUES(?,?,?)',(compact['patchDigest'],size,packed))
                    packed=b'' # Current owner references the same immutable patch used by captures.
                world.db.execute('INSERT OR REPLACE INTO wardrobe_physical_checkpoint VALUES(1,?,?)',(_json(marker),packed))
        except BaseException:
            if moving:
                if prior is None:a.pop('physicalFrame',None)
                else:a['physicalFrame']=prior
            raise
        # Public state has metadata only, never private pose or geometry bytes.
        s['_wardrobeCheckpoint']={k:v for k,v in marker.items() if k not in ('pose','identity')}
        return True
    except (TypeError,ValueError,KeyError,OverflowError,OSError,binascii.Error,EOFError):return False

def init_interactive_patches(db):
    db.execute('CREATE TABLE IF NOT EXISTS wardrobe_interactive_patch (digest TEXT PRIMARY KEY, bytes INTEGER NOT NULL, payload BLOB NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS owner_capture_source_wardrobe (source TEXT PRIMARY KEY, anchor TEXT NOT NULL, patch TEXT NOT NULL)')

def pin_interactive_source(db,source,marker):
    # Current compact data may have been written before reference storage.
    # Transfer legacy slot bytes once, then pin by immutable exact digest.
    part=marker['interactive'];init_interactive_patches(db)
    old=db.execute('SELECT payload FROM wardrobe_physical_checkpoint WHERE id=1').fetchone()
    if old and old[0]:db.execute('INSERT OR IGNORE INTO wardrobe_interactive_patch VALUES(?,?,?)',(part['patchDigest'],marker['bytes'],old[0]))
    if not db.execute('SELECT 1 FROM wardrobe_interactive_patch WHERE digest=?',(part['patchDigest'],)).fetchone():raise ValueError('Missing accepted wardrobe patch')
    db.execute('INSERT OR IGNORE INTO owner_capture_source_wardrobe VALUES(?,?,?)',(source,part['anchorDigest'],part['patchDigest']))
    actual=db.execute('SELECT anchor,patch FROM owner_capture_source_wardrobe WHERE source=?',(source,)).fetchone()
    if tuple(actual)!=(part['anchorDigest'],part['patchDigest']):raise ValueError('Changed accepted wardrobe reference')

def read_interactive_source(db,source,reference):
    row=db.execute('SELECT anchor,patch FROM owner_capture_source_wardrobe WHERE source=?',(source,)).fetchone()
    ad,pd=reference['anchorDigest'],reference['patchDigest']
    if not row or tuple(row)!=(ad,pd) or _sha((ad+':'+pd).encode())!=reference['sha256']:raise ValueError('Changed retained wardrobe identity')
    a=db.execute('SELECT bytes,payload FROM wardrobe_interactive_anchor WHERE digest=?',(ad,)).fetchone()
    b=db.execute('SELECT bytes,payload FROM wardrobe_interactive_patch WHERE digest=?',(pd,)).fetchone()
    if not a or not b:raise ValueError('Missing retained wardrobe state')
    def unpack(item,digest):
        with gzip.GzipFile(fileobj=io.BytesIO(item[1])) as f:raw=f.read(LIMIT+1)
        if len(raw)!=item[0] or len(raw)>LIMIT or _sha(raw)!=digest:raise ValueError('Changed retained wardrobe bytes')
        return json.loads(raw)
    if b[1]:patch=unpack(b,pd)
    else:
        raw=_binary_file(_db_data(db),pd).read_bytes()
        if len(raw)!=b[0] or _sha(raw)!=pd:raise ValueError('Changed retained binary wardrobe bytes')
        patch=binary_materialize(raw)
    return unpack(a,ad),patch

def prune_interactive(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wardrobe_interactive_patch'").fetchone():return
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wardrobe_interactive_anchor'").fetchone():return
    item=db.execute('SELECT marker FROM wardrobe_physical_checkpoint WHERE id=1').fetchone()
    part=(json.loads(item[0]).get('interactive') or {}) if item else {}
    obsolete=db.execute("SELECT digest FROM wardrobe_interactive_patch WHERE digest<>? AND digest NOT IN (SELECT patch FROM owner_capture_source_wardrobe) AND length(payload)=0",(part.get('patchDigest',''),)).fetchall()
    db.execute("DELETE FROM wardrobe_interactive_patch WHERE digest<>? AND digest NOT IN (SELECT patch FROM owner_capture_source_wardrobe)",(part.get('patchDigest',''),))
    db.execute("DELETE FROM wardrobe_interactive_anchor WHERE digest<>? AND digest NOT IN (SELECT anchor FROM owner_capture_source_wardrobe)",(part.get('anchorDigest',''),))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wardrobe_anchor_identity'").fetchone():
        db.execute("DELETE FROM wardrobe_anchor_identity WHERE digest NOT IN (SELECT digest FROM wardrobe_interactive_anchor)")
    return [_binary_file(_db_data(db),r[0]) for r in obsolete]

def current_marker(world,portrait):
    """Read current custody metadata under World lock; no payload decoding."""
    s=world.s;a=s.get('activity') or {}
    try:
        item=world.db.execute('SELECT marker FROM wardrobe_physical_checkpoint WHERE id=1').fetchone()
        if not item:return None
        marker=json.loads(item[0])
        if marker['identity']!=_room_identity(s,portrait,a.get('physicalFrame')):return None
        if (s.get('_wardrobeCheckpoint') or {}).get('sha256')!=marker['sha256']:return None
        if a.get('physicalOrigin'):
            frame=a.get('physicalFrame') or {}
            if frame.get('elapsed')!=marker['frameElapsed'] or frame.get('clock')!=marker['frameClock'] or not _pose_equal(frame.get('pose'),marker['pose']):return None
        elif marker['frameElapsed'] is not None:return None
        return marker
    except (TypeError,ValueError,KeyError,OverflowError,OSError):return None
    except sqlite3.OperationalError as exc:
        if 'no such table' in str(exc):return None
        raise

def load_current(world,portrait):
    marker=current_marker(world,portrait)
    if marker is None:return None
    item=world.db.execute('SELECT payload FROM wardrobe_physical_checkpoint WHERE id=1').fetchone()
    if not item:return None
    if marker.get('interactive'):
        anchor=world.db.execute('SELECT payload FROM wardrobe_interactive_anchor WHERE digest=?',(marker['interactive']['anchorDigest'],)).fetchone()
        if not anchor:return None
        packed=item[0]
        if marker['interactive'].get('patchEncoding')=='binary/1':
            try:packed=_binary_file(_db_data(world.db),marker['interactive']['patchDigest']).read_bytes()
            except FileNotFoundError:return None
        elif not packed:
            row=world.db.execute('SELECT payload FROM wardrobe_interactive_patch WHERE digest=?',(marker['interactive']['patchDigest'],)).fetchone()
            if not row:return None
            packed=row[0]
        return marker,packed,anchor[0]
    return marker,item[0]

def decode_current(item):
    """Decode immutable copied content without holding the World lock."""
    if item is None:return None
    marker,packed=item[:2]
    try:
        binary=(marker.get('interactive') or {}).get('patchEncoding')=='binary/1'
        if binary:raw=packed
        else:
            with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:raw=stream.read(LIMIT+1)
        if marker.get('interactive'):
            part=marker['interactive'];ad,pd=part['anchorDigest'],part['patchDigest']
            if len(raw)!=marker['bytes'] or len(raw)>LIMIT or _sha(raw)!=pd or _sha((ad+':'+pd).encode())!=marker['sha256']:return None
            with gzip.GzipFile(fileobj=io.BytesIO(item[2])) as f:anchor=f.read(LIMIT+1)
            if len(anchor)!=part['anchorBytes'] or len(anchor)>LIMIT or _sha(anchor)!=ad:return None
            return dict(sha256=marker['sha256'],frameClock=marker['frameClock'],frameElapsed=marker['frameElapsed'],pose=marker['pose'],interactive=dict(anchorDigest=ad,patchDigest=pd,anchorBlob=anchor.decode(),**({'patchEncoding':'binary/1','patchBinary':base64.b64encode(raw).decode()} if binary else {'patchBlob':raw.decode()})))
        if len(raw)!=marker['bytes'] or len(raw)>LIMIT or _sha(raw)!=marker['sha256']:return None
        return dict(sha256=marker['sha256'],frameClock=marker['frameClock'],frameElapsed=marker['frameElapsed'],pose=marker['pose'],blob=raw.decode('utf-8'))
    except (TypeError,ValueError,KeyError,OverflowError,OSError,EOFError):return None

def read(world,portrait):
    """Read an exact currently owned boundary when caller already holds World lock."""
    return decode_current(load_current(world,portrait))
