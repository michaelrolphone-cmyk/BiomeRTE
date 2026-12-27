"""Paired choice probe. Only synthetic observations go to an already authorized model.

PYTHONPATH=. python -B benchmarks/recall_probes.py --data /path/to/data
Use --emit instead of --data to generate isolated requests for a separate model host.
No physical execution. The evaluator supplies the focus, never the selected option.
"""
import argparse
import io
import json
from pathlib import Path
import sqlite3
import time
from contextlib import closing

from PIL import Image
import resident_atlas
import resident_experience as history
import resident_nova
import resident_spatial
import sensenova_manual as motor
from vault import Vault


def recalled(support):
    with closing(sqlite3.connect(":memory:")) as db:
        Vault(db,":memory:")
        history.initialize(db, {})
        history.put(db, dict(kind="action result", action="move_object", target="brush",
                   at=1, operation="past", confidence="observed", intent="brush storage",
                   worldBefore={"objects":{"brush":{"on":"bed"}}},
                   worldAfter={"objects":{"brush":{"on":support}}}))
        mind={"spatialAttention":{"eventId":1,"topic":"brush storage"}}
        view=resident_spatial.view(db,mind,"brush storage")
        return resident_atlas.focused_evidence(view)


def trials(provider):
    frame=io.BytesIO()
    Image.new("RGB",(360,640),"gray").save(frame,"JPEG")
    for support in (None, "tray", "vanity"):
        telemetry={"object":"brush","availableSupports":["vanity","tray"]}
        if support:
            telemetry["recalledPhysicalEvidence"]=recalled(support)
            if not telemetry["recalledPhysicalEvidence"]:
                raise ValueError("Missing physical recall")
        options=[motor._option(key,key) for key in ("vanity","tray","unknown")]
        before=time.monotonic()
        selected=motor.choose(provider,dict(eye=frame.getvalue(),telemetry=telemetry),
                    "Return the brush to the same support as last time. Which support was it on? "
                    "Choose unknown if there is no evidence.",options,[])
        yield dict(prior=support,choice=selected,match=selected==(support or "unknown"),
                   seconds=round(time.monotonic()-before,2))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    inputs=parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--data",type=Path)
    inputs.add_argument("--emit",action="store_true")
    args=parser.parse_args()
    if args.emit:
        class Capture:
            def predict(self,body):
                print(json.dumps(body,separators=(",",":")))
                # Only advance across the three independent inputs. No choices scored.
                return dict(answers={"choice_0":{"choice":next(iter(body["questions"]["choice_0"]["criteria"]))}})
        list(trials(Capture()))
    else:
        model=resident_nova.ready_provider(args.data)
        if model is None:
            raise SystemExit("No ready, authorized provider")
        for row in trials(model):
            print(json.dumps(row),flush=True)
