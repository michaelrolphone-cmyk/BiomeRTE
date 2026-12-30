import sys,sqlite3,json,gzip,tempfile,hashlib,copy,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import capture_refinement as cr,wardrobe_checkpoint as wc
data=Path(sys.argv[1]);begin=time.monotonic()
for attempt in range(20):
    try:
        with sqlite3.connect('file:'+str(data/'room.sqlite')+'?mode=ro',uri=True) as db:
            db.execute('BEGIN')
            mr=db.execute('select marker from wardrobe_physical_checkpoint where id=1').fetchone()[0];marker=json.loads(mr);part=marker['interactive']
            rows=[json.loads(x[0]) for x in db.execute('select receipt from owner_capture_sources')]
            r=next((x for x in reversed(rows) if x['clock']==marker['frameClock']),None)
            if not r:raise FileNotFoundError('No same accepted source yet')
            # Open the actual accepted immutable file before copying large
            # DB payloads. POSIX open custody survives normal source prune.
            with open(data/'Gallery/.physical-scenes'/(r['digest']+'.gz'),'rb') as sourceFile:
                b=db.execute('select payload from wardrobe_physical_checkpoint where id=1').fetchone()[0]
                a=db.execute('select payload from wardrobe_interactive_anchor where digest=?',(part['anchorDigest'],)).fetchone()[0]
                raw=gzip.decompress(sourceFile.read())
        break
    except FileNotFoundError:
        time.sleep(.35)
else:raise RuntimeError('No matched immutable actual source retained during read-only sample')
source=json.loads(raw);patch=json.loads(gzip.decompress(b))
ref=dict(sha256=marker['sha256'],anchorDigest=part['anchorDigest'],patchDigest=part['patchDigest'],patternSignature=patch['pattern']['signature'])
n=source['physical']['payload']['body']['native'];actual=n['native'];controller=patch['controller']
assert all(actual[k]==patch['native'][k] for k in ('buffers','skin','dermis','scalars','layers','contact'))
assert all(n['garments'][k]==v for k,v in controller['garment'].items())
extra={'posed':[dict(ordinal=i,name=v['name'],**({'color':v['color']} if 'color' in v else {})) for i,v in enumerate(actual['posed'])],**({'fastening':actual['fastening']} if 'fastening' in actual else {})}
assert all(v['name']==patch['native']['posed'][i]['name'] and v['position']==patch['native']['posed'][i]['position'] and v['normal']==patch['native']['posed'][i]['normal'] for i,v in enumerate(actual['posed']))
# Copy only small source-owned fields, not duplicated body buffers.
physical=source['physical'];payload=physical['payload'];body=payload['body']
small={**source,'physical':{**physical,'format':'room-physical-reference/1','wardrobeReference':ref,
  'payload':{**payload,'body':{**body,'native':{**{k:v for k,v in n.items() if k not in ('native','garments','tissue','locks')},'native':extra,'garments':{'textilesSignature':ref['patternSignature']}}}}}}
cr._validate(small,allow_reference=True)
smallraw=json.dumps(small,separators=(',',':'),allow_nan=False).encode();packed=gzip.compress(smallraw,compresslevel=1)
with tempfile.TemporaryDirectory() as t:
    dest=Path(t);(dest/'Gallery/.physical-scenes').mkdir(parents=True)
    with sqlite3.connect(dest/'room.sqlite') as db:
        wc.init_interactive_patches(db);cr.init_retained(db)
        db.execute('CREATE TABLE wardrobe_interactive_anchor(digest TEXT PRIMARY KEY, bytes INTEGER NOT NULL,payload BLOB NOT NULL)')
        db.execute('CREATE TABLE wardrobe_physical_checkpoint(id INTEGER PRIMARY KEY,marker TEXT,payload BLOB)')
        db.execute('INSERT INTO wardrobe_interactive_anchor VALUES(?,?,?)',(part['anchorDigest'],part['anchorBytes'],a))
        db.execute('INSERT INTO wardrobe_physical_checkpoint VALUES(1,?,?)',(mr,b))
        wc.pin_interactive_source(db,r['id'],marker)
        # Source identity references exact original; current physical marker may subsequently advance.
        db.execute('UPDATE wardrobe_physical_checkpoint SET marker=?,payload=? WHERE id=1',(json.dumps({'sha256':'later'}),b''))
        wc.prune_interactive(db)
        assert db.execute('select count(*) from wardrobe_interactive_patch').fetchone()[0]==1
    receipt={**r,'digest':hashlib.sha256(smallraw).hexdigest(),'bytes':len(smallraw),'wardrobeReference':ref}
    cr._path(dest,receipt['digest']).write_bytes(packed)
    materialized=cr._source_body(dest,receipt)
    matbody=materialized['physical']['payload']['body'];matn=matbody['native']
    assert matbody['pose']==body['pose'] and matn['native']==actual
    assert matn['tissue']==n['tissue'] and matn['locks']==n['locks']
    assert all(matn['garments'][k]==v for k,v in n['garments'].items() if k!='textiles')
    assert materialized['camera']==source['camera'] and materialized['state']==source['state']
    assert materialized['physical']['payload']['quilt']==payload['quilt'] and materialized['physical']['payload']['textiles']==payload['textiles']
    cr._validate(materialized)
    warm,digest,_=cr.materialized_source(dest,receipt);assert cr.read_snapshot(dest,digest)==warm
    captures=[]
    for i in range(5):
        c=copy.deepcopy(source['camera']);c['matrix'][12]+=i*.025
        binding=dict(source=receipt,requestId=f'{i+1:032x}',camera=c)
        from_doc=cr._bound_document(dest,binding,verified_source=materialized)
        doc=json.loads(from_doc);assert doc['camera']==c and doc['state']['clock']==r['clock'] and doc['physical']==materialized['physical']
        captures.append(hashlib.sha256(from_doc).hexdigest())
    assert len(set(captures))==5
    fullsize=len(raw)
    if '--mount' in sys.argv:
        import threading,gc
        from owner_capture_warm import WarmOwnerRenderer
        (dest/'models').symlink_to(data/'models',target_is_directory=True)
        del materialized,matbody,matn,source,patch,n,actual,controller,small,physical,payload,body,raw,warm,doc,from_doc
        gc.collect()
        with WarmOwnerRenderer(dest,threading.Event()) as renderer:
            renderer.mount(receipt,time.time()+90)
            print('actualStudioMount',True,'seconds',round(renderer.mount_seconds,3),flush=True)
    print(json.dumps(dict(source=r['id'][:12],marker=marker['sha256'][:12],fullRaw=fullsize,referenceRaw=len(smallraw),referencePacked=len(packed),exactNative=True,exactPose=True,exactRoom=True,distinctShutters=len(set(captures)),retainedAfterCurrentChange=True,elapsedS=time.monotonic()-begin)))
