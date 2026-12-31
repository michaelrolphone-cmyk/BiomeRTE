#!/usr/bin/env python3
'''Create a distinct private portrait bundle with a versioned hand-fit profile.
The original model, physical data and private source bytes are retained exactly.
No enrollment or active model selection is changed by this preparation command.
'''
import argparse
import gzip
import hashlib
import json
import math
import struct
from pathlib import Path

def prepare(source:Path,destination:Path,scale:float)->str:
    if not math.isfinite(scale) or scale<=0:
        raise ValueError('Scale must be finite and strictly positive')
    raw=gzip.decompress(source.read_bytes())
    if len(raw)<12:
        raise ValueError('Incomplete portrait header')
    model,physics,script=struct.unpack_from('<III',raw)
    if 12+model+physics+script!=len(raw):
        raise ValueError('Incomplete portrait payload')
    end=12+model+physics
    if b'export const roomHandFitProfile' in raw[end:]:
        raise ValueError('Source already contains a hand fit profile')
    profile={'schema':1,'scale':scale}
    suffix=('\nexport const roomHandFitProfile=Object.freeze('+json.dumps(profile,separators=(',',':'))+');\n').encode()
    candidate=struct.pack('<III',model,physics,script+len(suffix))+raw[12:]+suffix
    archive=gzip.compress(candidate,compresslevel=6,mtime=0)
    if destination.exists() and destination.read_bytes()!=archive:
        raise FileExistsError('Refusing to overwrite a different model bundle')
    destination.write_bytes(archive)
    return hashlib.sha256(archive).hexdigest()

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('source',type=Path);p.add_argument('destination',type=Path)
    p.add_argument('--scale',type=float,default=1.14)
    a=p.parse_args();print(prepare(a.source,a.destination,a.scale))
