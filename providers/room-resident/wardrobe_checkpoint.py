"""Durable exact renderer-owned wardrobe, in the existing Room SQLite transaction.

A snapshot is a private opaque physical checkpoint; never include its arrays
in World state, model prompts, owner-facing state or media. Its identity is the
coherent accepted body/material boundary, not a current wall-clock target.
"""
import gzip,hashlib,json,math,sqlite3,base64,io,binascii,struct,os,tempfile,mmap,time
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

def _full_parts(raw,metadata=True):
    raw=memoryview(raw)
    if len(raw)<12 or bytes(raw[:4])!=b'BRP1':raise ValueError('Invalid binary checkpoint')
    m,n=struct.unpack_from('<II',raw,4);start=12+4*n
    if start+m>len(raw):raise ValueError('Invalid binary metadata')
    meta=json.loads(raw[start:start+m].tobytes()) if metadata else None
    offset=start+m;parts=[]
    for i in range(n):
        size=struct.unpack_from('<I',raw,12+4*i)[0]
        if offset+size>len(raw):raise ValueError('Invalid binary array span')
        parts.append(raw[offset:offset+size]);offset+=size
    if offset!=len(raw):raise ValueError('Unexpected binary bytes')
    return meta,parts

def delta_identity(raw):
    if bytes(raw[:4])!=b'BRD1':return None
    if len(raw)<76:raise ValueError('Invalid binary delta')
    digest=bytes(raw[12:76]).decode('ascii')
    if len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):raise ValueError('Invalid binary delta base')
    return digest

def binary_parts(raw,base=None,*,validate_only=False,base_lengths=None):
    raw=memoryview(raw);base_digest=delta_identity(raw)
    if base_digest is None:
        meta,parts=_full_parts(raw)
        lengths=[len(p) for p in parts]
    else:
        if base_lengths is not None and validate_only:
            prior=None
        else:
            if base is None:raise ValueError('Missing exact binary base')
            _,prior=_full_parts(base,False)
            base_lengths=[len(p) for p in prior]
        m,n=struct.unpack_from('<II',raw,4);start=76+12*n
        if start+m>len(raw):raise ValueError('Invalid binary delta metadata')
        meta=json.loads(raw[start:start+m].tobytes());offset=start+m;parts=[];lengths=[]
        for i in range(n):
            length,size,mode=struct.unpack_from('<III',raw,76+12*i)
            if offset+size>len(raw):raise ValueError('Invalid binary delta span')
            lengths.append(length)
            if mode==1:
                if size!=length:raise ValueError('Invalid raw delta span')
                if not validate_only:parts.append(raw[offset:offset+size])
            else:
                if i>=len(base_lengths) or base_lengths[i]!=length:raise ValueError('Changed binary base part shape')
                if mode==0:
                    if size:raise ValueError('Invalid unchanged delta span')
                    if not validate_only:parts.append(prior[i])
                else:
                    count=(length+31)//32;mask_bytes=4*count
                    if mode!=2 or size<mask_bytes or size>=length:raise ValueError('Invalid sparse delta span')
                    masks=raw[offset:offset+mask_bytes]
                    if count and length%32 and struct.unpack_from('<I',masks,mask_bytes-4)[0]>>(length%32):raise ValueError('Invalid sparse delta index')
                    if int.from_bytes(masks,'little').bit_count()!=size-mask_bytes:raise ValueError('Invalid sparse delta length')
                    if not validate_only:
                        out=bytearray(prior[i])
                        try:import numpy as np
                        except ImportError:np=None
                        if np is not None:
                            # Exact byte XOR, never floating-point conversion.
                            mask=np.unpackbits(np.frombuffer(masks,dtype=np.uint8),bitorder='little')[:length].view(np.bool_)
                            dst=np.frombuffer(out,dtype=np.uint8)
                            dst[mask]^=np.frombuffer(raw[offset+mask_bytes:offset+size],dtype=np.uint8)
                        else:
                            cursor=offset+mask_bytes
                            for k,(bits,) in enumerate(struct.iter_unpack('<I',masks)):
                                while bits:
                                    bit=bits&-bits;j=bit.bit_length()-1
                                    out[32*k+j]^=raw[cursor];cursor+=1;bits^=bit
                        parts.append(memoryview(out))
            offset+=size
        if offset!=len(raw):raise ValueError('Unexpected binary delta bytes')
        if sum(lengths)+12+4*n+m>LIMIT:raise ValueError('Expanded binary checkpoint exceeds inherited resource envelope')
    def check(x):
        if isinstance(x,list):
            for v in x:check(v)
        elif isinstance(x,dict):
            if x.get('$room') in _WIDTH:
                k=x.get('part');count=x.get('length')
                if type(k) is not int or not 0<=k<len(lengths) or type(count) is not int or count<0 or lengths[k]!=count*_WIDTH[x['$room']]:
                    raise ValueError('Invalid binary array descriptor')
            else:
                for v in x.values():check(v)
    check(meta)
    return meta,None if validate_only else parts

def binary_materialize(raw,base=None):
    meta,parts=binary_parts(raw,base)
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

_validated_base=None

def validated_base_lengths(path,digest):
    # One currently used immutable full source. Its actual file identity
    # fences reuse; a changed inode, size or write time requires new byte
    # verification. Recovery always verifies retained bytes independently.
    global _validated_base
    with path.open('rb') as f:
        st=os.fstat(f.fileno())
        key=(str(path),digest,st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
        if _validated_base and _validated_base[0]==key:return _validated_base[1]
        malformed=False
        with mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as base:
            try:
                if _sha(base)!=digest:raise ValueError('Changed binary base bytes')
                _,parts=_full_parts(base,False);lengths=tuple(len(p) for p in parts);del parts
            except (TypeError,ValueError,KeyError,OverflowError,struct.error):
                malformed=True
        if malformed:raise ValueError('Invalid binary base')
        _validated_base=(key,lengths)
        return lengths

def _validated_binary_spool(packet,payload,actual,data):
    # The private spool already has the exact incremental content hash.
    # Keep every existing binary/anchor/array and assigned digest check.
    try:
        row=packet['wardrobeState'];part=row['interactive']
        transport=part.get('patchEncoding')
        if set(part)-{'anchorDigest','patchDigest','patchEncoding','anchorPacked','baseDigest'} or transport not in ('binary/1','binary/2') or row.get('blob') is not None or row.get('packed') is not None:raise ValueError('Invalid binary reference')
        ad,pd=part['anchorDigest'],part['patchDigest'];base_digest=delta_identity(payload)
        if transport=='binary/2':
            # The authenticated renderer transfers an immutable binary Blob.
            # One actual content hash here supplies its accepted identity,
            # rather than forcing a second contiguous copy in the renderer.
            if pd is not None or row.get('sha256') is not None:raise ValueError('Invalid assigned binary identity')
            pd=actual;part['patchDigest']=pd;part['patchEncoding']='binary/1';row['sha256']=_sha((ad+':'+pd).encode())
        _binary_file(data,pd);_binary_file(data,ad)
        digest=_sha((ad+':'+pd).encode())
        if digest!=row['sha256'] or actual!=pd:raise ValueError('Changed binary checkpoint')
        if base_digest!=part.get('baseDigest'):raise ValueError('Changed binary delta base identity')
        if base_digest:
            base_path=_binary_file(data,base_digest)
            lengths=validated_base_lengths(base_path,base_digest)
            meta,_=binary_parts(payload,validate_only=True,base_lengths=lengths)
        else:meta,_=binary_parts(payload,validate_only=True)
        if meta.get('format')!=FORMAT or (meta.get('pattern') or {}).get('format')!='wardrobe-interactive-pattern/1' or not isinstance(meta.get('native'),dict):raise ValueError('Invalid binary wardrobe shape')
        anchor=None
        if 'anchorPacked' in part:
            a=base64.b64decode(part['anchorPacked'],validate=True)
            with gzip.GzipFile(fileobj=io.BytesIO(a)) as f:ar=f.read(LIMIT+1)
            parsed=json.loads(ar)
            if len(ar)>LIMIT or _sha(ar)!=ad or parsed.get('format')!='wardrobe-interactive-anchor/1' or parsed.get('signature')!=meta['pattern'].get('signature'):raise ValueError('Changed binary anchor')
            anchor=(a,len(ar))
        return (row,digest,len(payload),b'',ad,pd,anchor,meta['pattern'].get('signature'))
    except (TypeError,ValueError,KeyError,OverflowError,OSError,binascii.Error,EOFError,AttributeError,struct.error):
        # Catch before the mmap closes: invalid descriptor exceptions can
        # retain temporary memoryviews in their traceback.
        return None


def prepare_binary_stream(reader,length,data,*,timing=None):
    """Consume the existing exact HTTP binary envelope into one private file.

    Read the small JSON envelope separately; incrementally hash the binary
    payload while writing it. Validate the same bytes using a read-only mmap,
    then hand the existing atomic custody transaction its ordinary temp file.
    No full Python request buffer or second full-payload hash is needed.
    """
    tmp=None;accepted=False
    try:
        if type(length) is not int or not 4<length<=LIMIT:raise ValueError('Invalid binary request length')
        header=reader.read(4)
        if len(header)!=4:raise ValueError('Incomplete binary request header')
        m=struct.unpack('<I',header)[0]
        if not 0<m<length-4:raise ValueError('Invalid binary request')
        raw=reader.read(m)
        if len(raw)!=m:raise ValueError('Incomplete binary request metadata')
        packet=json.loads(raw);del raw
        remaining=length-4-m
        directory=Path(data)/'.wardrobe-patches'
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix='.pending-',dir=directory)
        content=hashlib.sha256()
        with os.fdopen(fd,'w+b') as f:
            # Buffer size is an I/O chunk, never a permitted packet limit.
            buffer=bytearray(min(1024*1024,remaining));view=memoryview(buffer)
            while remaining:
                wanted=min(len(buffer),remaining)
                count=reader.readinto(view[:wanted])
                if type(count) is not int or not 0<count<=wanted:raise ValueError('Incomplete binary request payload')
                content.update(view[:count]);f.write(view[:count]);remaining-=count
            if timing is not None:timing['receivedAt']=time.monotonic()
            f.flush()
            with mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as payload:
                prepared=_validated_binary_spool(packet,payload,content.hexdigest(),data)
            if prepared is None:raise ValueError('Invalid binary wardrobe payload')
            os.fsync(f.fileno())
        accepted=True
        return packet,(*prepared,tmp)
    except (TypeError,ValueError,KeyError,OverflowError,OSError,binascii.Error,EOFError,AttributeError,struct.error):
        return None,None
    finally:
        if tmp and not accepted:Path(tmp).unlink(missing_ok=True)


def prepare_binary_request(raw,data):
    # Compatible in-memory callers and legacy binary/1/2 use the very same
    # authenticated spool validator as the production streaming HTTP route.
    try:return prepare_binary_stream(io.BytesIO(raw),len(raw),data)
    except (TypeError,ValueError):return None,None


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
                base_digest=row['interactive'].get('baseDigest')
                if base_digest:
                    if not binary_temp or base_digest==pd:return False
                    init_interactive_patches(world.db)
                    owner=world.db.execute('SELECT length(payload) FROM wardrobe_interactive_patch WHERE digest=?',(base_digest,)).fetchone()
                    if not owner or owner[0]!=0 or world.db.execute('SELECT 1 FROM wardrobe_interactive_delta WHERE digest=?',(base_digest,)).fetchone():return False
                compact=dict(anchorDigest=ad,patchDigest=pd,anchorBytes=known[0],**({'patchEncoding':'binary/1'} if binary_temp else {}),**({'baseDigest':base_digest} if base_digest else {}))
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
                    if compact.get('baseDigest'):
                        world.db.execute('INSERT OR IGNORE INTO wardrobe_interactive_delta VALUES(?,?)',(compact['patchDigest'],compact['baseDigest']))
                        actual=world.db.execute('SELECT base FROM wardrobe_interactive_delta WHERE digest=?',(compact['patchDigest'],)).fetchone()
                        if not actual or actual[0]!=compact['baseDigest']:raise ValueError('Changed immutable binary base')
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
    db.execute('CREATE TABLE IF NOT EXISTS wardrobe_interactive_delta (digest TEXT PRIMARY KEY, base TEXT NOT NULL)')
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

def read_delta_base(db,raw,digest):
    base_digest=delta_identity(raw)
    if not base_digest:return None
    row=db.execute('SELECT base FROM wardrobe_interactive_delta WHERE digest=?',(digest,)).fetchone()
    if not row or row[0]!=base_digest:raise ValueError('Missing retained binary base identity')
    base=_binary_file(_db_data(db),base_digest).read_bytes()
    if _sha(base)!=base_digest or base[:4]!=b'BRP1':raise ValueError('Changed retained binary base')
    return base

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
        patch=binary_materialize(raw,read_delta_base(db,raw,pd))
    return unpack(a,ad),patch

def prune_interactive(db, pending=()):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wardrobe_interactive_patch'").fetchone():return []
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wardrobe_interactive_anchor'").fetchone():return []
    item=db.execute('SELECT marker FROM wardrobe_physical_checkpoint WHERE id=1').fetchone()
    part=(json.loads(item[0]).get('interactive') or {}) if item else {}
    init_interactive_patches(db)
    # Exact reference graph: current accepted source, every durable capture
    # source, and any actual in-flight archive handoff. Full binary bases
    # are independent (never another delta). An incomplete graph is not a
    # permission to erase anything.
    refs=list(db.execute('SELECT anchor,patch FROM owner_capture_source_wardrobe'))
    if part:refs.append((part['anchorDigest'],part['patchDigest']))
    refs.extend(pending)
    keep_anchors={a for a,_ in refs};keep={p for _,p in refs}
    rows=dict(db.execute('SELECT digest,length(payload) FROM wardrobe_interactive_patch'))
    anchors={a[0] for a in db.execute('SELECT digest FROM wardrobe_interactive_anchor')}
    bases=dict(db.execute('SELECT digest,base FROM wardrobe_interactive_delta'))
    dependencies={bases[p] for p in keep if p in bases}
    if dependencies.intersection(bases) or not (keep|dependencies)<=rows.keys() or not keep_anchors<=anchors:return []
    keep.update(dependencies)
    # Verify the actual retained binary files exist before changing custody.
    data=_db_data(db)
    if any(rows[p]==0 and not _binary_file(data,p).is_file() for p in keep):return []
    obsolete=[p for p in rows if p not in keep]
    db.executemany('DELETE FROM wardrobe_interactive_patch WHERE digest=?',((p,) for p in obsolete))
    db.execute("DELETE FROM wardrobe_interactive_delta WHERE digest NOT IN (SELECT digest FROM wardrobe_interactive_patch)")
    db.executemany('DELETE FROM wardrobe_interactive_anchor WHERE digest=?',((a,) for a in anchors if a not in keep_anchors))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wardrobe_anchor_identity'").fetchone():
        db.execute("DELETE FROM wardrobe_anchor_identity WHERE digest NOT IN (SELECT digest FROM wardrobe_interactive_anchor)")
    return [_binary_file(data,p) for p in obsolete if rows[p]==0]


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
            try:
                packed=_binary_file(_db_data(world.db),marker['interactive']['patchDigest']).read_bytes()
                base=read_delta_base(world.db,packed,marker['interactive']['patchDigest'])
                if delta_identity(packed)!=marker['interactive'].get('baseDigest'):return None
            except (FileNotFoundError,ValueError):return None
        elif not packed:
            row=world.db.execute('SELECT payload FROM wardrobe_interactive_patch WHERE digest=?',(marker['interactive']['patchDigest'],)).fetchone()
            if not row:return None
            packed=row[0]
        return (marker,packed,anchor[0],base) if marker['interactive'].get('baseDigest') else (marker,packed,anchor[0])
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
            extra={}
            if binary and part.get('baseDigest'):
                base=item[3]
                if _sha(base)!=part['baseDigest'] or delta_identity(raw)!=part['baseDigest']:return None
                binary_parts(raw,base,validate_only=True)
                extra=dict(baseDigest=part['baseDigest'],baseBinary=base64.b64encode(base).decode())
            return dict(sha256=marker['sha256'],frameClock=marker['frameClock'],frameElapsed=marker['frameElapsed'],pose=marker['pose'],interactive=dict(anchorDigest=ad,patchDigest=pd,anchorBlob=anchor.decode(),**({'patchEncoding':'binary/1','patchBinary':base64.b64encode(raw).decode(),**extra} if binary else {'patchBlob':raw.decode()})))
        if len(raw)!=marker['bytes'] or len(raw)>LIMIT or _sha(raw)!=marker['sha256']:return None
        return dict(sha256=marker['sha256'],frameClock=marker['frameClock'],frameElapsed=marker['frameElapsed'],pose=marker['pose'],blob=raw.decode('utf-8'))
    except (TypeError,ValueError,KeyError,OverflowError,OSError,EOFError):return None

def read(world,portrait):
    """Read an exact currently owned boundary when caller already holds World lock."""
    return decode_current(load_current(world,portrait))
