"""Build an entirely synthetic capacity fixture using the actual room connector.
Run from a checkout with both the manual connector and this tool. No running
room, source photograph, Android feed or user database is opened.
"""
from pathlib import Path
from types import SimpleNamespace
import hashlib, io, json, os, sys, tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image
import sensenova_manual as manual
import world as native


def build():
    with tempfile.TemporaryDirectory() as td:
        now=1700000000.
        w=native.World(Path(td)/"synthetic-room.db",now=now,portrait=True,silk=True)
        try:
            b=io.BytesIO();Image.new("RGB",(360,640),"gray").save(b,format="JPEG")
            snap=manual.capture(SimpleNamespace(world=w,eye=b.getvalue(),eye_revision=w.s["roomRevision"],eye_at=now),now=now)
            docs=[]
            def record(payload):
                docs.append(payload)
                answers={}
                for k,row in payload["questions"].items():
                    choice=next(i for i,v in row["criteria"].items() if v.startswith("No applicable"))
                    answers[k]={"choice":choice,"probabilities":{choice:1}}
                return {"answers":answers}
            manual.select(SimpleNamespace(predict=record),snap,"Do not move or manipulate anything. No physical action is requested.")
            doc,=docs
            key,=doc["questions"]
            choices=doc["questions"][key]["criteria"]
            expected=next(i for i,v in choices.items() if v.startswith("No applicable"))
            assert set(doc["state"]["observedViews"])=={"room"} and "android" not in doc["state"] and "conversation" not in doc["state"]
            return {"kind":"synthetic-room-capacity-v1","imageDimensions":[360,640],
                    "objectCount":len(doc["state"]["objects"]),"physicalActionCount":len(choices)-1,
                    "question":key,"expected":expected,"payload":doc}
        finally:w.db.close()


if __name__=="__main__":
    output=Path(sys.argv[1])
    result=build()
    output.write_text(json.dumps(result,ensure_ascii=False,sort_keys=False,separators=(",",":"))+"\n")
    print(json.dumps({k:v for k,v in result.items() if k!="payload"}))
