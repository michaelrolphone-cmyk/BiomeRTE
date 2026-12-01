"""Compare the two envelope verification paths using identical OpenSSL signatures."""
import argparse
import json
import math
import pathlib
import ssl
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

import cryptography
from biomerte import identity


def measure(fn, args):
    samples = []
    for _ in range(100):
        start = time.monotonic()
        fn(*args)
        samples.append((time.monotonic()-start)*1000)
    with ThreadPoolExecutor(max_workers=16) as pool:
        start = time.monotonic()
        list(pool.map(lambda _: fn(*args), range(100)))
        wall = (time.monotonic()-start)*1000
    samples.sort()
    return dict(count=len(samples), serial_p50_ms=round(samples[49],4),
                serial_p95_ms=round(samples[94],4), concurrent_100_wall_ms=round(wall,4))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=pathlib.Path,required=True)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        key=tmp+'/actor.key'
        pem=identity.generate(key)
        body=dict(site='load',realm='site',operation='cap.status', arguments={'operation':'a'}, id='x')
        inputs=pem,identity.sign(key,body),body
        identity.verify(*inputs)
        report=dict(format='managed-signature-verification/1',cryptography=cryptography.__version__,
                    python_ssl=ssl.OPENSSL_VERSION, cli=measure(identity._verify_cli, inputs),
                    in_process=measure(identity.verify, inputs))
    args.out.write_text(json.dumps(report,indent=2)+'\n')
