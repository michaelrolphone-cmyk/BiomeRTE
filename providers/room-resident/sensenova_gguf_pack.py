"""Package pinned SenseNova split GGUF for its unmodified resident worker.

Language and projector tensor data, layout, precision and padding are copied
verbatim. Only the header and the projector's relative base offset change.
The upstream embedded format is documented in README.sensenova-worker.md.
No inference, model conversion, or third-party source patches are involved.
"""
import argparse
import hashlib
import json
import math
import os
import struct
import tempfile
from pathlib import Path


Q8_SHA = "6754818fbe8901f0bb68eb763a49b8c33a8dfdb0a3d13584ab1fc28f9eab2559"
PROJECTOR_SHA = "8f2f44450bbca8f9e5bbc14536eb5da2447fea761cd2e236be4d4d0512a96d34"
PREFIX = "qwen35.decision.mmproj."
FLAG = "qwen35.decision.embedded_mmproj"
SUBMETA = {"general.architecture", "general.type", "general.name",
           "general.size_label", "general.file_type", "general.quantization_version"}
# GGUF v3 key-value types; tensor types are the pinned Q8/F16 artifact's types.
FIXED = {0:1, 1:1, 2:2, 3:2, 4:4, 5:4, 6:4, 7:1, 10:8, 11:8, 12:8}
TENSOR_BLOCK = {0:(1,4), 1:(1,2), 8:(32,34), 30:(1,2)}
BUF = 1 << 20


def sbytes(b):
    return struct.pack("<Q", len(b)) + b


def sval(s):
    return struct.pack("<I", 8) + sbytes(s.encode())


def header(f):
    """Read exact serialized KV values; leave tensors unmapped and unallocated."""
    def read(n):
        x = f.read(n)
        if len(x) != n:
            raise ValueError("truncated GGUF")
        return x

    def integer(fmt):
        return struct.unpack("<"+fmt, read(struct.calcsize("<"+fmt)))[0]

    def text():
        return read(integer("Q")).decode("utf-8")

    def skipval(t):
        if t in FIXED:
            f.seek(FIXED[t], 1)
        elif t == 8:
            f.seek(integer("Q"), 1)
        elif t == 9:
            et, n = integer("I"), integer("Q")
            if et in FIXED:
                f.seek(n*FIXED[et], 1)
            elif et == 8:
                for _ in range(n):
                    f.seek(integer("Q"), 1)
            else:
                raise ValueError("invalid GGUF array type")
        else:
            raise ValueError("invalid GGUF metadata type")

    f.seek(0)
    if read(4) != b"GGUF" or integer("I") != 3:
        raise ValueError("expected little-endian GGUF v3")
    nt, nk = integer("Q"), integer("Q")
    kv, tensors = {}, {}
    for _ in range(nk):
        k = text()
        if k in kv:
            raise ValueError("duplicate GGUF key")
        start = f.tell()
        skipval(integer("I"))
        end = f.tell()
        f.seek(start)
        kv[k] = read(end-start)
    for _ in range(nt):
        name = text()
        if name in tensors:
            raise ValueError("duplicate tensor name")
        nd = integer("I")
        if not 1 <= nd <= 4:
            raise ValueError("invalid tensor rank")
        dims = tuple(integer("Q") for _ in range(nd))
        tensors[name] = (dims, integer("I"), integer("Q"))
    align = kv.get("general.alignment", struct.pack("<II", 4, 32))
    if len(align) != 8 or align[:4] != struct.pack("<I", 4):
        raise ValueError("invalid alignment type")
    align = struct.unpack("<I", align[4:])[0]
    if align == 0 or align & (align-1):
        raise ValueError("alignment must be a power of two")
    return kv, tensors, f.tell()+(-f.tell())%align, align


def tensor_size(dims, typ):
    if typ not in TENSOR_BLOCK or not all(dims):
        raise ValueError("unexpected tensor type or shape for pinned artifacts")
    block, width = TENSOR_BLOCK[typ]
    if dims[0] % block:
        raise ValueError("incomplete quantization block")
    return math.prod(dims)//block*width


def checked(f, expected):
    # Hash on the opened descriptor before interpreting its contents.
    f.seek(0)
    digest = hashlib.sha256()
    for chunk in iter(lambda: f.read(BUF), b""):
        digest.update(chunk)
    if digest.hexdigest() != expected:
        raise ValueError("input SHA256 differs from the pinned upstream artifact")
    kv, ts, data, align = header(f)
    available = os.fstat(f.fileno()).st_size - data
    end = 0
    for dims, typ, offset in sorted(ts.values(), key=lambda x:x[2]):
        if offset < end or offset % align:
            raise ValueError("overlapping or unaligned tensor data")
        end = offset+tensor_size(dims, typ)
    if not ts or end > available:
        raise ValueError("truncated tensor data")
    return kv, ts, data, align, available


def combined(language, projector):
    lk, lt, _, la, ln = language
    pk, pt, _, pa, _ = projector
    if lk.get("general.architecture") != sval("qwen35") or pk.get("general.architecture") != sval("clip"):
        raise ValueError("unexpected language/projector architectures")
    if la != pa:
        raise ValueError("split input alignments differ")
    if lt.keys() & pt.keys() or any(k.startswith(("v.","mm.")) for k in lt) or not all(k.startswith(("v.","mm.")) for k in pt):
        raise ValueError("tensor name collision or unexpected projector namespace")
    if (FLAG in lk or any(k.startswith(PREFIX) for k in lk) or not SUBMETA <= pk.keys()):
        raise ValueError("ambiguous or incomplete projector metadata")
    kv = lk.copy()
    for k,v in pk.items():
        if k.startswith("clip."):
            if k in kv and kv[k] != v:
                raise ValueError("conflicting clip metadata: "+k)
            kv[k] = v
        elif k in SUBMETA:
            kv[PREFIX+k] = v
        elif not k.startswith("general."):
            raise ValueError("unexpected projector metadata: "+k)
    kv[FLAG] = struct.pack("<I?",7,True)
    shift = ln+(-ln)%la
    ts = {**lt, **{n:(d,t,p+shift) for n,(d,t,p) in pt.items()}}
    out = bytearray(struct.pack("<4sIQQ",b"GGUF",3,len(ts),len(kv)))
    for k in sorted(kv):
        out += sbytes(k.encode())+kv[k]
    for k,(dims,typ,off) in ts.items():
        out += sbytes(k.encode())+struct.pack("<I",len(dims))
        out += struct.pack("<"+"Q"*len(dims),*dims)+struct.pack("<IQ",typ,off)
    out += bytes((-len(out))%la)
    return out, shift-ln


def pack(language, projector, dest, expected=(Q8_SHA,PROJECTOR_SHA)):
    dest = Path(dest)
    receipt = {"format":"sensenova-embedded-q8-v1","sourceSHA256":list(expected)}
    # Do not truncate or replace existing inputs or unrelated outputs.
    if any(dest.resolve()==Path(p).resolve() for p in (language,projector)):
        raise ValueError("destination aliases a source")
    with open(language,"rb") as l, open(projector,"rb") as p:
        inputs = [checked(f,h) for f,h in zip((l,p),expected)]
        hdr, gap = combined(*inputs)
        digest = hashlib.sha256()
        body_hashes = []
        with tempfile.NamedTemporaryFile(dir=dest.parent,prefix="."+dest.name+".",delete=False) as tmp:
            stage = Path(tmp.name)
            try:
                def write(b):
                    digest.update(b)
                    tmp.write(b)
                write(hdr)
                for i,(f,info) in enumerate(zip((l,p),inputs)):
                    if i:
                        write(bytes(gap))
                    f.seek(info[2])
                    body_hash = hashlib.sha256()
                    for chunk in iter(lambda: f.read(BUF),b""):
                        write(chunk)
                        body_hash.update(chunk)
                    body_hashes.append(body_hash.hexdigest())
                tmp.flush()
                os.fsync(tmp.fileno())
                receipt.update(sha256=digest.hexdigest(),size=tmp.tell(),
                               tensors=sum(len(x[1]) for x in inputs),bodySHA256=body_hashes)
                try:
                    os.link(stage,dest)
                except FileExistsError:
                    with dest.open("rb") as existing:
                        other = hashlib.sha256()
                        for chunk in iter(lambda: existing.read(BUF),b""):
                            other.update(chunk)
                    if other.digest() != digest.digest():
                        raise FileExistsError("destination already exists with different contents") from None
                fd = os.open(dest.parent,os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            finally:
                stage.unlink(missing_ok=True)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language")
    parser.add_argument("projector")
    parser.add_argument("destination")
    args = parser.parse_args()
    print(json.dumps(pack(args.language,args.projector,args.destination),sort_keys=True))
