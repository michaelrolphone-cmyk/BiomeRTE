import hashlib
import io
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import sensenova_gguf_pack as gp


def fixture(path,kv,tensors,alignment=32,tail=True):
    kv = dict(kv)
    kv["general.alignment"] = struct.pack("<II",4,alignment)
    buf = bytearray(struct.pack("<4sIQQ",b"GGUF",3,len(tensors),len(kv)))
    for k,v in kv.items():
        buf += gp.sbytes(k.encode())+v
    data=bytearray()
    for name,(dims,kind,blob) in tensors.items():
        data.extend(bytes((-len(data))%alignment))
        buf += gp.sbytes(name.encode())+struct.pack("<I",len(dims))
        buf += struct.pack("<"+"Q"*len(dims),*dims)+struct.pack("<IQ",kind,len(data))
        data += blob
    buf += bytes((-len(buf))%alignment)
    if tail:
        data += bytes((-len(data))%alignment)
    path.write_bytes(buf+data)
    return hashlib.sha256(buf+data).hexdigest()


class Packing(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir=Path(self.temp.name)
        self.l,self.p,self.o = [self.dir/n for n in ("l.gguf","p.gguf","o.gguf")]
        self.lk={"general.architecture":gp.sval("qwen35"), "general.file_type":struct.pack("<II",4,7),
                 "tokenizer.ggml.tokens":struct.pack("<IIQ",9,8,2)+gp.sbytes(b"a")+gp.sbytes("é".encode())}
        self.pk={k:gp.sval("clip" if k=="general.architecture" else "neutral") for k in gp.SUBMETA}
        self.pk["general.file_type"]=struct.pack("<II",4,1)
        self.pk["clip.vision.patch_size"]=struct.pack("<II",4,16)
        self.lt={"layer.q8":((32,1,1,1),8,bytes(range(34))), "decision.x":((3,),30,b"abcdef")}
        self.pt={"v.patch":((3,),1,b"012345"), "mm.bias":((1,),0,b"abcd")}
        self.prepare()

    def prepare(self,la=32,pa=32):
        self.pins=(fixture(self.l,self.lk,self.lt,la,False),fixture(self.p,self.pk,self.pt,pa))

    def check_bytes(self,path,expected):
        with path.open("rb") as f:
            kv,ts,start,align=gp.header(f)
            self.assertEqual(expected.keys(),ts.keys())
            for k,(dims,typ,data) in expected.items():
                self.assertEqual((dims,typ),ts[k][:2])
                self.assertEqual(ts[k][2]%align,0)
                f.seek(start+ts[k][2])
                self.assertEqual(f.read(len(data)),data)
        return kv

    def test_lossless_deterministic_and_atomic(self):
        self.prepare(64,64)
        receipt=gp.pack(self.l,self.p,self.o,self.pins)
        kv=self.check_bytes(self.o,self.lt|self.pt)
        self.assertEqual(kv["general.file_type"],self.lk["general.file_type"])
        self.assertEqual(kv["tokenizer.ggml.tokens"],self.lk["tokenizer.ggml.tokens"])
        self.assertEqual(kv[gp.FLAG],struct.pack("<I?",7,True))
        self.assertEqual(kv["clip.vision.patch_size"],self.pk["clip.vision.patch_size"])
        self.assertEqual(kv[gp.PREFIX+"general.architecture"],gp.sval("clip"))
        self.assertEqual(receipt["sha256"],hashlib.sha256(self.o.read_bytes()).hexdigest())
        self.assertEqual(receipt["tensors"],4)
        self.assertEqual(gp.pack(self.l,self.p,self.dir/"second",self.pins),receipt)
        self.assertEqual(gp.pack(self.l,self.p,self.o,self.pins),receipt)
        self.assertEqual(list(self.dir.glob(".o.gguf.*")),[])

    def test_existing_output_and_sources_preserved(self):
        self.o.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            gp.pack(self.l,self.p,self.o,self.pins)
        self.assertEqual(self.o.read_bytes(),b"existing")
        with self.assertRaises(ValueError):
            gp.pack(self.l,self.p,self.l,self.pins)

    def test_checksum_is_mandatory(self):
        with self.assertRaisesRegex(ValueError,"SHA256"):
            gp.pack(self.l,self.p,self.o)
        self.assertFalse(self.o.exists())

    def test_no_silent_tensor_collision(self):
        self.pt["layer.q8"]=self.lt["layer.q8"]
        self.prepare()
        with self.assertRaisesRegex(ValueError,"collision"):
            gp.pack(self.l,self.p,self.o,self.pins)

    def test_no_silent_metadata_conflict_or_alignment_change(self):
        self.lk["clip.vision.patch_size"]=struct.pack("<II",4,8)
        self.prepare()
        with self.assertRaisesRegex(ValueError,"conflicting"):
            gp.pack(self.l,self.p,self.o,self.pins)
        self.prepare(64,32)
        with self.assertRaisesRegex(ValueError,"alignment"):
            gp.pack(self.l,self.p,self.o,self.pins)

    def test_reject_truncated_data_with_self_consistent_stub_hash(self):
        self.l.write_bytes(self.l.read_bytes()[:-4])
        pins=(hashlib.sha256(self.l.read_bytes()).hexdigest(),self.pins[1])
        with self.assertRaisesRegex(ValueError,"truncated"):
            gp.pack(self.l,self.p,self.o,pins)


if __name__=="__main__":
    unittest.main()
