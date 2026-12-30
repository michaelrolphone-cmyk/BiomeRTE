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
