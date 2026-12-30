import base64,copy,gzip,hashlib,json,sqlite3,struct,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
import execution_custody as ec
import wardrobe_checkpoint as wc

def fixture(path):
    db=sqlite3.connect(path)
    pose=[0.,0.,0.,1.]*17+[0.,.83,0.]
    s=dict(clock=10.,roomRevision='r',physicalEpoch='e',outfit='actual',outfitPatternVersion='pattern',
        wardrobeFitScales={},x=0,z=0,yaw=0,posture='standing',quiltSurface={'seq':7},activity=None)
    return SimpleNamespace(db=db,s=s),pose

def compact(w,pose,raw,base=None):
    anchor=json.dumps(dict(format='wardrobe-interactive-anchor/1',signature='s',entries=[])).encode()
    ad,pd=wc._sha(anchor),wc._sha(raw)
    marker=dict(identity=wc._room_identity(w.s,'model'),physicalEpoch='e',frameClock=10.,
        frameElapsed=None,pose=pose,sha256=wc._sha((ad+':'+pd).encode()),bytes=len(raw),
        interactive=dict(anchorDigest=ad,patchDigest=pd,anchorBytes=len(anchor),patchEncoding='binary/1'))
    if base:marker['interactive']['baseDigest']=wc._sha(base)
    b64=lambda x:base64.b64encode(x).decode('ascii')
    return dict(format=ec.FORMAT,marker=marker,payload=b64(raw),anchor=b64(gzip.compress(anchor)),base=b64(base) if base else None)

class TestCustody(unittest.TestCase):
    def test_actual_binary_contract_and_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            a=Path(temp)/'a';b=Path(temp)/'b';a.mkdir();b.mkdir()
            w,pose=fixture(a/'room.sqlite');dest,_=fixture(b/'room.sqlite')
            meta=json.dumps(dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1',
                'signature':'s'},native={'view':{'$room':'Float32Array','part':0,'length':2}})).encode()
            part=struct.pack('<ff',1.,2.)
            full=b'BRP1'+struct.pack('<III',len(meta),1,len(part))+meta+part
            original=compact(w,pose,full)
            ec.adopt_current(w,'model',original);w.db.commit()
            wc.pin_interactive_source(w.db,'a'*32,original['marker']);w.db.commit()
            base=original
            delta=b'BRD1'+struct.pack('<II',len(meta),1)+wc._sha(full).encode()+struct.pack('<III',len(part),0,0)+meta
            packet=compact(w,pose,delta,full);ec.adopt_current(w,'model',packet);w.db.commit()
            exported=ec.export_current(w,'model')
            self.assertEqual(exported,packet)
            ec.adopt_current(dest,'model',exported);dest.db.commit()
            self.assertEqual(ec.export_current(dest,'model'),packet)
            self.assertEqual(wc.read(w,'model'),wc.read(dest,'model'))
            self.assertEqual(w.db.execute('SELECT count(*) FROM owner_capture_source_wardrobe').fetchone()[0],1)
            bad=copy.deepcopy(packet);bad['marker']['frameClock']=11
            with self.assertRaises(ValueError):ec.adopt_current(dest,'model',bad)
            bad=copy.deepcopy(packet);bad['payload']=base64.b64encode(delta+b'z').decode()
            with self.assertRaises(ValueError):ec.adopt_current(dest,'model',bad)
            self.assertEqual(ec.export_current(dest,'model'),packet)
            w.db.close();dest.db.close()
if __name__=='__main__':unittest.main()
