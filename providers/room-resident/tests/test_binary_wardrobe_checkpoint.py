import base64,gzip,hashlib,json,sqlite3,struct,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
import wardrobe_checkpoint as wc,material_checkpoint as mc
def sha(b):return hashlib.sha256(b).hexdigest()
def js(x):return json.dumps(x,separators=(',',':')).encode()
def binrow(value):
    m=js(value);return b'BRP1'+struct.pack('<II',len(m),0)+m
class BinaryCustody(unittest.TestCase):
    def test_binary_admission_corruption_and_exact_reopen(self):
        with tempfile.TemporaryDirectory() as t,sqlite3.connect(Path(t)/'room.sqlite') as db:
            s=dict(roomRevision='r',physicalEpoch='e',outfit='a',outfitPatternVersion='p',wardrobeFitScales={},x=0,z=0,yaw=0,posture='standing',quiltSurface={'seq':7})
            w=SimpleNamespace(db=db,s=s);pose=[0.,0.,0.,1.]*17+[0.,.83,0.]
            frame=dict(id='',epoch='e',clock=2.,elapsed=None,pose=pose)
            a=js(dict(format='wardrobe-interactive-anchor/1',signature='s'))
            value=dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1','signature':'s'},native={})
            payload=binrow(value);ad,pd=sha(a),sha(payload);digest=sha((ad+':'+pd).encode())
            row=dict(identity=wc._room_identity(s,'portrait',frame),frame=frame,blob=None,sha256=digest,interactive=dict(anchorDigest=ad,patchDigest=pd,patchEncoding='binary/1',anchorPacked=base64.b64encode(gzip.compress(a)).decode()))
            packet=dict(revision='r',physicalEpoch='e',actionId='',wardrobeState=row);meta=js(packet);envelope=struct.pack('<I',len(meta))+meta+payload
            self.assertEqual(wc.prepare_binary_request(envelope[:-1],t),(None,None))
            admission,prepared=wc.prepare_binary_request(envelope,t);self.assertTrue(prepared)
            with db:self.assertTrue(mc.receive(w,admission,portrait_digest='portrait',prepared_wardrobe=prepared))
            wc.discard_prepared(prepared);self.assertFalse(Path(prepared[-1]).exists())
            self.assertEqual(db.execute('select length(payload) from wardrobe_physical_checkpoint').fetchone()[0],0)
            self.assertEqual(db.execute('select length(payload) from wardrobe_interactive_patch').fetchone()[0],0)
            saved=wc.read(w,'portrait');self.assertEqual(saved['sha256'],digest)
            self.assertEqual(base64.b64decode(saved['interactive']['patchBinary']),payload)
            self.assertEqual(wc.binary_materialize(payload),value)
            wc.pin_interactive_source(db,'1'*32,wc.current_marker(w,'portrait'))
            self.assertEqual(wc.read_interactive_source(db,'1'*32,row['interactive']|{'sha256':digest})[1],value)
            self.assertTrue(wc._binary_file(t,pd).is_file())

    def test_retained_anchor_identity_rejects_mismatched_patch_and_keeps_original_shutter(self):
        for encoding in ('json','binary'):
            with self.subTest(encoding=encoding),tempfile.TemporaryDirectory() as t,sqlite3.connect(Path(t)/'room.sqlite') as db:
                s=dict(roomRevision='r',physicalEpoch='e',outfit='a',outfitPatternVersion='p',wardrobeFitScales={},x=0,z=0,yaw=0,posture='standing',quiltSurface={'seq':7})
                w=SimpleNamespace(db=db,s=s);pose=[0.,0.,0.,1.]*17+[0.,.83,0.]
                a={k:js(dict(format='wardrobe-interactive-anchor/1',signature=k)) for k in ('A','B')}
                def submit(layout,anchor,clock,include=False):
                    f=dict(id='',epoch='e',clock=clock,elapsed=None,pose=pose)
                    value=dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1','signature':layout},native={})
                    payload=binrow(value) if encoding=='binary' else js(value)
                    ad,pd=sha(a[anchor]),sha(payload)
                    part=dict(anchorDigest=ad,patchDigest=pd)
                    if include:part['anchorPacked']=base64.b64encode(gzip.compress(a[anchor])).decode()
                    if encoding=='binary':part['patchEncoding']='binary/1'
                    else:part['patchPacked']=base64.b64encode(gzip.compress(payload)).decode()
                    row=dict(identity=wc._room_identity(s,'portrait',f),frame=f,blob=None,sha256=sha((ad+':'+pd).encode()),interactive=part)
                    packet=dict(revision='r',physicalEpoch='e',actionId='',wardrobeState=row)
                    if encoding=='binary':
                        meta=js(packet);packet,prepared=wc.prepare_binary_request(struct.pack('<I',len(meta))+meta+payload,t)
                    else:prepared=wc.prepare(row)
                    try:
                        with db:accepted=mc.receive(w,packet,portrait_digest='portrait',prepared_wardrobe=prepared)
                    finally:
                        wc.discard_prepared(prepared)
                    return accepted,row
                ok,first=submit('A','A',2.,True);self.assertTrue(ok)
                marker=wc.current_marker(w,'portrait');wc.pin_interactive_source(db,'1'*32,marker)
                # A legacy anchor has no metadata row until its first warm use.
                db.execute('DELETE FROM wardrobe_anchor_identity');db.commit()
                ok,bad=submit('B','A',3.);self.assertFalse(ok)
                self.assertEqual(wc.current_marker(w,'portrait'),marker)
                self.assertEqual(db.execute('SELECT signature FROM wardrobe_anchor_identity').fetchone()[0],'A')
                ok,bad=submit('B','A',3.);self.assertFalse(ok)
                self.assertEqual(wc.current_marker(w,'portrait'),marker)
                ok,second=submit('B','B',3.,True);self.assertTrue(ok)
                self.assertEqual(wc.current_marker(w,'portrait')['sha256'],second['sha256'])
                wc.prune_interactive(db)
                retained=wc.read_interactive_source(db,'1'*32,first['interactive']|{'sha256':first['sha256']})
                self.assertEqual(retained[0]['signature'],'A');self.assertEqual(retained[1]['pattern']['signature'],'A')

    def test_independent_delta_pins_full_base_for_original_shutter(self):
        with tempfile.TemporaryDirectory() as t,sqlite3.connect(Path(t)/'room.sqlite') as db:
            s=dict(roomRevision='r',physicalEpoch='e',outfit='a',outfitPatternVersion='p',wardrobeFitScales={},x=0,z=0,yaw=0,posture='standing',quiltSurface={'seq':7})
            w=SimpleNamespace(db=db,s=s);pose=[0.,0.,0.,1.]*17+[0.,.83,0.]
            anchor=js(dict(format='wardrobe-interactive-anchor/1',signature='s'));ad=sha(anchor)
            def meta(seq):
                return js(dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1','signature':'s','seq':seq},native={'samples':{'$room':'Uint8Array','length':96,'part':0}}))
            def full(values,seq):
                m=meta(seq);return b'BRP1'+struct.pack('<III',len(m),1,len(values))+m+values
            def delta(base,seq,changes):
                m=meta(seq);mask=[0,0,0];values=[]
                for i,v in sorted(changes):mask[i//32]|=1<<(i%32);values.append(v)
                data=struct.pack('<III',*mask)+bytes(values)
                return b'BRD1'+struct.pack('<II',len(m),1)+base.encode()+struct.pack('<III',96,len(data),2)+m+data
            def admit(payload,clock,base=None,include=False,assigned=False):
                pd=sha(payload);part=dict(anchorDigest=ad,patchDigest=pd,patchEncoding='binary/1')
                if base:part['baseDigest']=base
                if include:part['anchorPacked']=base64.b64encode(gzip.compress(anchor)).decode()
                frame=dict(id='',epoch='e',clock=clock,elapsed=None,pose=pose)
                row=dict(identity=wc._room_identity(s,'portrait',frame),frame=frame,blob=None,sha256=sha((ad+':'+pd).encode()),interactive=part)
                if assigned:part['patchEncoding']='binary/2';part['patchDigest']=None;row['sha256']=None
                packet=dict(revision='r',physicalEpoch='e',actionId='',wardrobeState=row);m=js(packet)
                packet,prepared=wc.prepare_binary_request(struct.pack('<I',len(m))+m+payload,t)
                if not prepared:return False,row
                if assigned:
                    row=packet['wardrobeState'];self.assertEqual(row['sha256'],sha((ad+':'+pd).encode()));self.assertEqual(row['interactive']['patchDigest'],pd);self.assertEqual(row['interactive']['patchEncoding'],'binary/1')
                try:
                    with db:accepted=mc.receive(w,packet,portrait_digest='portrait',prepared_wardrobe=prepared)
                finally:wc.discard_prepared(prepared)
                return accepted,row
            original=bytes(range(96));base=full(original,0);base_digest=sha(base)
            ok,_=admit(base,2.,include=True,assigned=True);self.assertTrue(ok)
            d=delta(base_digest,1,[(5,17),(90,123)])
            ok,row=admit(d,3.,base_digest,assigned=True);self.assertTrue(ok)
            marker=wc.current_marker(w,'portrait');self.assertEqual(marker['interactive']['baseDigest'],base_digest)
            saved=wc.read(w,'portrait')['interactive'];self.assertEqual(base64.b64decode(saved['patchBinary']),d);self.assertEqual(base64.b64decode(saved['baseBinary']),base)
            wc.pin_interactive_source(db,'2'*32,marker)
            wanted=bytearray(original);wanted[5]^=17;wanted[90]^=123
            a,p=wc.read_interactive_source(db,'2'*32,row['interactive']|{'sha256':row['sha256']})
            self.assertEqual(base64.b64decode(p['native']['samples']['data']),wanted)
            # Wrong base, truncated delta, and a delta of a delta are rejected.
            self.assertFalse(admit(d,4.,'0'*64)[0])
            self.assertFalse(admit(d[:-1],4.,base_digest)[0])
            self.assertFalse(admit(delta(sha(d),2,[(1,2)]),4.,sha(d))[0])
            self.assertEqual(wc.current_marker(w,'portrait'),marker)
            new=full(bytes([3])*96,3)
            self.assertTrue(admit(new,4.)[0]);wc.prune_interactive(db)
            self.assertTrue(db.execute('SELECT 1 FROM wardrobe_interactive_patch WHERE digest=?',(base_digest,)).fetchone())
            self.assertEqual(base64.b64decode(wc.read_interactive_source(db,'2'*32,row['interactive']|{'sha256':row['sha256']})[1]['native']['samples']['data']),wanted)
            db.execute("DELETE FROM owner_capture_source_wardrobe WHERE source=?",('2'*32,))
            obsolete=wc.prune_interactive(db)
            self.assertIn(wc._binary_file(t,base_digest).resolve(),[p.resolve() for p in obsolete]);self.assertIn(wc._binary_file(t,sha(d)).resolve(),[p.resolve() for p in obsolete])
            self.assertFalse(db.execute('SELECT 1 FROM wardrobe_interactive_delta').fetchone())

    def test_authenticated_renderer_receipt_assigns_exact_full_content_identity(self):
        import server,threading,http.client
        with tempfile.TemporaryDirectory() as t:
            data=Path(t);(data/'models').mkdir();portrait=b'neutral-private-portrait'
            (data/'models/portrait.gz').write_bytes(portrait);(data/'models/portrait.sha256').write_text(sha(portrait))
            resident=server.Resident(data);w=resident.world;local=server.Server(resident,0)
            thread=threading.Thread(target=local.serve_forever,daemon=True);thread.start()
            try:
                with w.lock:
                    w.s.update(roomRevision='r',physicalEpoch='e',outfit='a',outfitPatternVersion='p',wardrobeFitScales={},x=0,z=0,yaw=0,posture='standing',activity=None)
                    frame=dict(id='',epoch='e',clock=2.,elapsed=None,pose=[0.,0.,0.,1.]*17+[0.,.83,0.])
                    anchor=js(dict(format='wardrobe-interactive-anchor/1',signature='s'));ad=sha(anchor)
                    value=dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1','signature':'s'},native={})
                    payload=binrow(value);pd=sha(payload);expected=sha((ad+':'+pd).encode())
                    row=dict(identity=wc._room_identity(w.s,resident.portrait,frame),frame=frame,blob=None,sha256=None,interactive=dict(anchorDigest=ad,patchDigest=None,patchEncoding='binary/2',anchorPacked=base64.b64encode(gzip.compress(anchor)).decode()))
                    packet=dict(revision='r',physicalEpoch='e',actionId='',wardrobeState=row);m=js(packet);envelope=struct.pack('<I',len(m))+m+payload
                conn=http.client.HTTPConnection(*local.server_address,timeout=8)
                try:
                    conn.request('PUT','/api/wardrobe-checkpoint',body=envelope,headers={'Authorization':'Bearer '+resident.keys['renderer'],'Content-Type':'application/vnd.biomerte.wardrobe-binary'})
                    result=conn.getresponse();reply=json.loads(result.read())
                    self.assertEqual(result.status,200);self.assertTrue(reply['accepted']);self.assertEqual(reply['sha256'],expected);self.assertEqual(reply['patchDigest'],pd)
                    conn.request('GET','/api/wardrobe-checkpoint',headers={'Authorization':'Bearer '+resident.keys['renderer']})
                    result=conn.getresponse();reply=json.loads(result.read())
                    self.assertTrue(reply['available']);self.assertEqual(reply['checkpoint']['sha256'],expected)
                    self.assertEqual(base64.b64decode(reply['checkpoint']['interactive']['patchBinary']),payload)
                finally:conn.close()
            finally:local.shutdown();local.server_close();thread.join(timeout=2);w.db.close()
