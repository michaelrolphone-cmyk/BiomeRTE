"""Exact streamed wardrobe envelope qualification; no live state."""
import hashlib,io,json,struct,tempfile,unittest
from pathlib import Path
import wardrobe_checkpoint as wc

def digest(raw):return hashlib.sha256(raw).hexdigest()
def brp(value=b'abc',descriptor=3):
    meta=json.dumps({'format':wc.FORMAT,'pattern':{'format':'wardrobe-interactive-pattern/1','signature':'test'},
        'native':{'array':{'$room':'Uint8Array','part':0,'length':descriptor}}}).encode()
    return b'BRP1'+struct.pack('<III',len(meta),1,len(value))+meta+value

def envelope(payload,assigned=True,anchor='a'*64,base=None):
    pd=None if assigned else digest(payload)
    row={'blob':None,'sha256':None if assigned else digest((anchor+':'+pd).encode()),'interactive':{
        'anchorDigest':anchor,'patchDigest':pd,'patchEncoding':'binary/2' if assigned else 'binary/1'}}
    if base:row['interactive']['baseDigest']=base
    meta=json.dumps({'wardrobeState':row}).encode()
    return struct.pack('<I',len(meta))+meta+payload

class Chopped(io.BytesIO):
    def readinto(self,view):return super().readinto(view[:min(len(view),2)])

class StreamedWardrobe(unittest.TestCase):
    def test_exact_assigned_and_legacy_byte_custody(self):
        with tempfile.TemporaryDirectory() as root:
            payload=brp();raw=envelope(payload)
            packet,p=wc.prepare_binary_stream(Chopped(raw),len(raw),root)
            self.assertEqual(Path(p[-1]).read_bytes(),payload)
            self.assertEqual(packet['wardrobeState']['interactive']['patchDigest'],digest(payload))
            self.assertEqual(packet['wardrobeState']['sha256'],digest(('a'*64+':'+digest(payload)).encode()))
            wc.discard_prepared(p)
            packet,p=wc.prepare_binary_request(envelope(payload,False),root)
            self.assertEqual(Path(p[-1]).read_bytes(),payload)
            wc.discard_prepared(p)
    def test_short_corrupt_and_invalid_descriptor_cleanup(self):
        with tempfile.TemporaryDirectory() as root:
            raw=envelope(brp())
            for binary,length in ((raw[:-1],len(raw)),(envelope(brp(descriptor=5)),len(envelope(brp(descriptor=5)))),(b'garbage',7),(raw+b'x',len(raw)+1)):
                self.assertEqual(wc.prepare_binary_stream(io.BytesIO(binary),length,root),(None,None))
                self.assertFalse(list((Path(root)/'.wardrobe-patches').glob('.pending-*')))
    def test_delta_legacy_still_uses_exact_base(self):
        with tempfile.TemporaryDirectory() as root:
            base=brp();bd=digest(base);path=wc._binary_file(root,bd);path.parent.mkdir();path.write_bytes(base)
            meta=json.dumps({'format':wc.FORMAT,'pattern':{'format':'wardrobe-interactive-pattern/1','signature':'test'},
                'native':{'array':{'$room':'Uint8Array','part':0,'length':3}}}).encode()
            payload=b'BRD1'+struct.pack('<II',len(meta),1)+bd.encode()+struct.pack('<III',3,0,0)+meta
            raw=envelope(payload,False,base=bd)
            packet,p=wc.prepare_binary_stream(io.BytesIO(raw),len(raw),root)
            self.assertEqual(Path(p[-1]).read_bytes(),payload)
            self.assertEqual(wc.binary_materialize(Path(p[-1]).read_bytes(),base),wc.binary_materialize(base))
            wc.discard_prepared(p)

if __name__=='__main__':unittest.main()
