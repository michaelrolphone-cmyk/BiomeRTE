"""Isolated SenseNova choice on synthetic, focused native editor observations.

Use --data with an existing ready supervisor, or --endpoint with an existing
loopback server. --export writes the first decision requests for a separate
inference host. --answers reads the corresponding raw responses from stdin.
This process never starts a service or attaches to the phone.
"""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import phone_control as pc
import resident_nova
import sensenova_android as hybrid
from sensenova_provider import LocalDecisionProvider


CASES = {
    "search": ("Search", "Collection: ancient scripts", "",
               "Compose an original concise search query about the displayed collection in the focused box. Leave it unsubmitted.", "fill"),
    "reply": ("Reply", "Ari: See you on Friday?", "",
              "Draft a warm new reply to Ari asking for the time. Leave it in the open reply field.", "fill"),
    "note": ("Notes", "Saturday: fair at 10", "Bring lunch.",
             "Keep my existing note. Append a newly worded reminder about the event shown.", "append"),
    "form": ("Short title", "Subject: dawn over a lake", "Untitled",
             "Replace the placeholder title with an original title for the displayed subject.", "replace"),
}


def fixture(name):
    hint, context, existing, goal, expected = CASES[name]
    package = "lab.editor"
    field = dict(label=existing or hint, hint=hint, x=500, y=500, bounds=[100,400,900,600],
                 editable=True, focused=True, clickable=True, editorId="c"*64,
                 inputType=1, multiline=name in ("note","reply"), maxTextLength=100,
                 editorState="text" if existing else "empty", showingHint=not existing,
                 textUnits=len(existing.encode("utf-16-le"))//2)
    nodes = [dict(label=context,x=500,y=200,editable=False,clickable=False), field]
    # A deterministic test surface. Neither screenshots nor resident data are read.
    surface = Image.new("RGB",(320,400),"white")
    draw = ImageDraw.Draw(surface)
    draw.text((32,72),context,fill="black")
    draw.text((32,136),hint,fill="black")
    draw.rectangle((32,160,288,240),outline="blue",width=2)
    draw.text((40,192),field["label"]+"|",fill="black" if existing else "gray")
    output = BytesIO()
    surface.save(output,format="PNG")
    frame = output.getvalue()
    view = hashlib.sha256(json.dumps(nodes,sort_keys=True).encode()).hexdigest()
    ui = pc.observation(dict(device="play",package=package,view=view,surface="b"*64,
                        canReplace=True,frameSequence=7,capturedAt=12.5,nodes=nodes,
                        focusWindow=dict(kind="resumed-activity",package=package,
                                         resumedPackage=package,windowId=17,windowType=1)))
    meta = dict(view=view,screenSHA256=hashlib.sha256(frame).hexdigest(),screenSize=list(surface.size),
                frameSequence=7,capturedAt=12.5,matched=True,phoneAccess="held")
    return dict(ui=ui,frame=frame,meta=meta,residentGoal=True,_fieldLanguage=True,
                goalEpisode=dict(goal=goal,steps=[])),goal,expected


def decide(name,provider):
    snapshot, goal, expected = fixture(name)
    g = dict(id="field-probe",revision=1,goal=goal,state="active")
    world = SimpleNamespace(lock=threading.RLock(),
        s=dict(roomRevision=1,paused=False,residentMind=dict(novaGoal=g)))
    service = SimpleNamespace(world=world,epoch=1,stop=threading.Event())
    observer = resident_nova._ObservedProvider(service,resident_nova._stamp(service,g),provider)
    started = time.monotonic()
    selected, stages = hybrid.select(observer,snapshot,goal)
    return dict(case=name,seconds=round(time.monotonic()-started,3),
                action=selected.get("action"),target=selected["target"],expected=expected,
                matched=selected.get("action")=="author_field" and selected["target"]==expected,
                receipts=observer.receipts,stages=len(stages))


class FirstChoice(Exception):
    """Only the first action question is moved across hosts."""


def request(name):
    def capture(payload):
        raise FirstChoice(payload)
    try:
        decide(name,SimpleNamespace(predict=capture))
    except FirstChoice as first:
        return first.args[0]
    raise ValueError("No model request")


def replay(name,response):
    calls = iter([response])
    def predict(payload):
        result = next(calls,None)
        if result is None:
            raise FirstChoice()
        return result
    try:
        row = decide(name,SimpleNamespace(predict=predict))
        row["replaySeconds"] = row.pop("seconds")
        return row
    except FirstChoice:
        # A raw gesture or literal action can need another decision head.
        # Never synthesize the missing model answer during a single-call replay.
        return dict(case=name,matched=False,reason="Other action selected; needs more model decisions")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--data",type=Path)
    mode.add_argument("--endpoint")
    mode.add_argument("--export",action="store_true")
    mode.add_argument("--answers",action="store_true")
    parser.add_argument("--case",choices=CASES,action="append")
    args = parser.parse_args()
    cases = args.case or list(CASES)
    if args.export:
        print(json.dumps({name:request(name) for name in cases},separators=(",",":")))
        return
    if args.answers:
        answers = json.load(sys.stdin)
        results = [replay(name,answers[name]) for name in (args.case or answers)]
    else:
        provider = (resident_nova.ready_provider(args.data) if args.data else
                    LocalDecisionProvider(enabled=True,mode="http",endpoint=args.endpoint))
        if provider is None:
            parser.error("No already-ready SenseNova session")
        results = [decide(name,provider) for name in cases]
    print(json.dumps(results,ensure_ascii=False))
    if not results or not all(row["matched"] for row in results):
        raise SystemExit(1)


if __name__=="__main__":
    main()
