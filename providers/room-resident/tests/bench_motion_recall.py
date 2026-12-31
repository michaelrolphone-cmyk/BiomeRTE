"""Indexed recall on unique synthetic tensors. No enrolled resident or media."""
import argparse
import base64
import json
import sqlite3
import statistics
import struct
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from motor_catalog import attach, state_for_storage


def latency(fn, repetitions=40):
    elapsed=[]
    for i in range(repetitions):
        start=time.perf_counter()
        result=fn(i)
        elapsed.append((time.perf_counter()-start)*1e3)
        assert result
    return dict(medianMs=statistics.median(elapsed),p95Ms=sorted(elapsed)[int(.95*len(elapsed))-1])


def bench(count):
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)/"synthetic.db"
        state={"silk":True}
        with closing(sqlite3.connect(path)) as db, db:
            book=attach(db,state,defer_empty=False)
            start=time.perf_counter()
            for i in range(count):
                # One distinct 71-output, 12-basis + 8-feedback tensor per
                # entry. Within each record the anchor and policy are equal.
                raw=struct.pack("<f",(i+1)/count)*(71*(12+8))
                net=dict(width=12,size=71,weights=base64.b64encode(raw).decode())
                book[f"dance observed_{i}"]=dict(version=1,nets={"body":net},anchor={"body":net},
                    observed=dict(kind="move",views=1+i%20,seconds=3+(i%70)*.1,
                                  sources=[f"sample-{i}"],labels=[f"group{i%200}",f"choice{i}"]))
                if not i%100:book.flush()
            stored=json.dumps(state_for_storage(db,state))
            book.label(f"dance observed_{count-1}","Uncommon alias",author="fixture",source="example",stamp=0)
            writing=time.perf_counter()-start
        with closing(sqlite3.connect(path)) as db, db:
            start=time.perf_counter()
            book=attach(db,json.loads(stored))
            reload_ms=(time.perf_counter()-start)*1e3
            queries=[]
            db.set_trace_callback(queries.append)
            page=book.recall(family="observed")
            assert book.recall("uncommon alias")[0]["skill"]==f"dance observed_{count-1}"
            assert book.recall(f"choice{count-1}")[0]["skill"]==f"dance observed_{count-1}"
            assert len(page)==12 and len(book)==count
            db.set_trace_callback(None)
            reads=sum("motion_tensor" in q or "motion_manifest" in q for q in queries)
            payloads,raw_bytes=db.execute("SELECT count(*),sum(length(payload)) FROM motion_tensor").fetchone()
            assert reads==0 and payloads==count
            print(json.dumps(dict(skills=count,distinctTensors=payloads,rawBytes=raw_bytes,
                diskBytes=path.stat().st_size,stateBytes=len(stored.encode()),secondsWrite=writing,
                reloadMs=reload_ms,metadataWeightReads=reads,
                nextPage12=latency(lambda _:book.catalog.recall(family="observed",after=page[-1]["skill"])),
                exactKeyword=latency(lambda i:book.recall(f"choice{count-i-1}")),
                compound=latency(lambda i:book.recall(f"group{i%200} choice{count-i-1}")),
                commonTerm=latency(lambda _:book.catalog.recall("move")),
                cachedPage12=latency(lambda _:book.recall(family="observed")),
                loadOne=latency(lambda i:book[f"dance observed_{count-i-1}"])),
                sort_keys=True,indent=2))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--count",type=int,default=20000)
    bench(max(50,parser.parse_args().count))
