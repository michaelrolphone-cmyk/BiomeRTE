"""Reproducible source-only catalog benchmark; no Room DB, GPU or media access."""
import argparse
import base64
import json
import sqlite3
import struct
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from motor_catalog import Catalog


def bench(count):
    # 96 distinct payloads cover narrow/wide body (71 outputs), face (12),
    # and fingers (20). Shared priors mimic aliases. Do not extrapolate file
    # size at this deduplication rate to unique learned policies.
    models=[]
    for i in range(96):
        width,size=((12,71),(24,71),(48,71),(24,12),(24,20),(48,20))[i%6]
        cells=(width+8)*size
        payload=struct.pack('<f',i*.002+.1)*cells
        models.append(dict(width=width,size=size,weights=base64.b64encode(payload).decode()))
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/"numeric.sqlite"
        db=sqlite3.connect(p)
        try:
            c=Catalog(db)
            start=time.perf_counter()
            with db:
                for i in range(count):
                    net=models[i%len(models)]
                    c.write(f"model-{i:08}",dict(version=1,runs=0,nets={"body":net},
                              anchor={"body":net},observed=dict(kind="move",views=1,seconds=6,
                              sources=[f"source-{i}"],labels=[f"movement-{i}"])),expected=0)
            insert=time.perf_counter()-start
        finally:db.close()
        db=sqlite3.connect(p)
        try:
            c=Catalog(db)
            sql=[];db.set_trace_callback(sql.append)
            t1=time.perf_counter();page=list(c.summaries(kind="move",after=f"model-{count//2:08}",limit=50));page_ms=(time.perf_counter()-t1)*1e3
            page_reads=sum("motion_tensor" in q for q in sql)
            before=len(sql)
            t1=time.perf_counter();model=c.read(page[0][0]);load_ms=(time.perf_counter()-t1)*1e3
            load_reads=sum("SELECT payload" in q for q in sql[before:])
            payloads,raw_bytes=db.execute("SELECT count(*),sum(length(payload)) FROM motion_tensor").fetchone()
            n=db.execute("SELECT count(*) FROM motion_head").fetchone()[0]
            print(json.dumps(dict(count=n,secondsWrite=insert,diskBytes=p.stat().st_size,
                        distinctWeightPayloads=payloads,deduplicatedRawWeightBytes=raw_bytes,
                        indexedPage50Ms=page_ms,pageWeightReads=page_reads,loadOneMs=load_ms,
                        loadOneWeightReads=load_reads,pageCount=len(page),
                        exampleWeightBytes=[len(base64.b64decode(x["weights"])) for x in models[:6]]),sort_keys=True))
            assert n==count and len(page)==50 and page_reads==0 and load_reads==1 and model["nets"]["body"]["weights"]
        finally:db.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--count",type=int,default=20000)
    bench(parser.parse_args().count)
