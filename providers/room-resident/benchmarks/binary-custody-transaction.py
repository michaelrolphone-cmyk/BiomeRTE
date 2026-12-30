from pathlib import Path
import sys,sqlite3,gzip,json,tempfile,os,subprocess,hashlib,base64,struct,time,copy
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import wardrobe_checkpoint as wc,material_checkpoint as mc
data=Path(sys.argv[1]);dbpath=data/'room.sqlite'
with sqlite3.connect('file:'+str(dbpath)+'?mode=ro',uri=True) as db:
    db.execute('BEGIN')
    mr,b=db.execute('select marker,payload from wardrobe_physical_checkpoint where id=1').fetchone();marker=json.loads(mr);part=marker['interactive']
    if not b:b=db.execute('select payload from wardrobe_interactive_patch where digest=?',(part['patchDigest'],)).fetchone()[0]
    a=db.execute('select payload from wardrobe_interactive_anchor where digest=?',(part['anchorDigest'],)).fetchone()[0]
raw=gzip.decompress(b);original=json.loads(raw)
with tempfile.TemporaryDirectory() as t:
    root=Path(t);ref=root/'input.json';out=root/'physical.bin';ref.write_bytes(raw);os.chmod(ref,0o600)
    r=subprocess.run(['/opt/homebrew/bin/node','--max-old-space-size=3072',str(Path(__file__).with_name('binary-custody.mjs')),str(ref),str(out)],capture_output=True,text=True,timeout=60)
    assert r.returncode==0,r.stderr[-1000:];measurement=json.loads(r.stdout)
    payload=out.read_bytes();pd=hashlib.sha256(payload).hexdigest();ad=part['anchorDigest'];digest=hashlib.sha256((ad+':'+pd).encode()).hexdigest()
    ident=marker['identity'];s=dict(roomRevision=ident['revision'],physicalEpoch=marker['physicalEpoch'],outfit=ident['outfit'],outfitPatternVersion=ident['patternVersion'],wardrobeFitScales=ident['fit'],x=ident['root'][0],z=ident['root'][1],yaw=ident['root'][2],posture=ident['root'][3],quiltSurface={'seq':ident['quiltSeq']})
    if ident['shopSeq'] is not None:s['textiles']={'seq':ident['shopSeq']}
    assert not ident['actionId'] and marker['frameElapsed'] is None
    frame=dict(id='',epoch=marker['physicalEpoch'],clock=marker['frameClock'],elapsed=None,pose=marker['pose'])
    def pack(payload,clock,first):
        pd=hashlib.sha256(payload).hexdigest();d=hashlib.sha256((ad+':'+pd).encode()).hexdigest()
        row=dict(identity=ident,frame={**frame,'clock':clock},blob=None,sha256=d,
          interactive=dict(anchorDigest=ad,patchDigest=pd,patchEncoding='binary/1',**({'anchorPacked':base64.b64encode(a).decode()} if first else {})))
        packet=dict(revision=s['roomRevision'],physicalEpoch=s['physicalEpoch'],actionId='',wardrobeState=row)
        meta=json.dumps(packet,separators=(',',':')).encode()
        return struct.pack('<I',len(meta))+meta+payload
    with sqlite3.connect(root/'room.sqlite') as db:
        w=SimpleNamespace(db=db,s=s)
        begin=time.monotonic();packet,prepared=wc.prepare_binary_request(pack(payload,frame['clock'],True),root)
        staged=time.monotonic();assert packet and prepared
        with db:assert mc.receive(w,packet,portrait_digest=ident['portraitDigest'],prepared_wardrobe=prepared)
        committed=time.monotonic();wc.discard_prepared(prepared)
        result=wc.read(w,ident['portraitDigest']);assert result['sha256']==digest and base64.b64decode(result['interactive']['patchBinary'])==payload
        assert wc.binary_materialize(payload)==original
        assert db.execute('select length(payload) from wardrobe_physical_checkpoint').fetchone()[0]==0
        assert db.execute('select length(payload) from wardrobe_interactive_patch').fetchone()[0]==0
        wc.pin_interactive_source(db,'1'*32,wc.current_marker(w,ident['portraitDigest']))
        # New exact dynamic binary packet: alter one scalar via metadata,
        # retain all physical arrays and original pinned source.
        meta,parts=wc.binary_parts(payload);meta['pattern']['version']+=1
        metadata=json.dumps(meta,separators=(',',':')).encode();other=b'BRP1'+struct.pack('<II',len(metadata),len(parts))+b''.join(struct.pack('<I',len(x)) for x in parts)+metadata+b''.join(parts)
        warmStart=time.monotonic();packet2,prep2=wc.prepare_binary_request(pack(other,frame['clock']+.01,False),root);warmStaged=time.monotonic()
        assert prep2
        with db:assert mc.receive(w,packet2,portrait_digest=ident['portraitDigest'],prepared_wardrobe=prep2)
        warmCommitted=time.monotonic();wc.discard_prepared(prep2)
        assert wc.read_interactive_source(db,'1'*32,dict(sha256=digest,anchorDigest=ad,patchDigest=pd))[1]==original
        assert wc.prune_interactive(db)==[]
        assert wc._binary_file(root,pd).is_file()
        db.execute('delete from owner_capture_source_wardrobe where source=?',('1'*32,))
        obsolete=wc.prune_interactive(db);db.commit();assert [x.resolve() for x in obsolete]==[wc._binary_file(root,pd).resolve()], [x.name for x in obsolete]
        for x in obsolete:x.unlink()
        assert not wc._binary_file(root,pd).exists() and wc.read(w,ident['portraitDigest'])
        print(json.dumps(dict(marker=marker['sha256'][:12],**measurement,serverStageMs=1000*(staged-begin),jointCommitMs=1000*(committed-staged),warmStageMs=1000*(warmStaged-warmStart),warmCommitMs=1000*(warmCommitted-warmStaged),sourcePinExact=True,recoverExact=True,noDuplicateBlob=True,originalRetained=True)))
