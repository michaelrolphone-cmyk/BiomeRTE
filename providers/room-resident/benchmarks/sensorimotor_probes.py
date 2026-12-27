"""Isolated decisions using existing authorized compute, never a live goal or Android bridge.

From the resident source tree with PIL and a currently ready provider:
PYTHONPATH=.:tests python -B benchmarks/sensorimotor_probes.py --data /path/to/data
Only synthetic scenes are sent. The provider records its usual inference receipts.
The finite observation set is benchmark scope only. No resident retry policy.
"""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import time

from PIL import Image, ImageDraw
import resident_nova
import sensenova_android as android
import sensenova_manual as motor
from test_visual_mapping import fixture, calibration
from world import World


def emit(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def scene(title, labels):
    # Draw the exact same clickable regions that the simulated UI measures.
    page = fixture((720,1280), (660,700))
    im = Image.new("RGB", (720,1280), "#edf2fa")
    draw = ImageDraw.Draw(im)
    def label(text,y):
        bitmap = Image.new("L",(320,24),0)
        ImageDraw.Draw(bitmap).text((0,1),text,fill=255)
        im.paste("#10243e",(40,y,680,y+48),bitmap.resize((640,48)))
    label(title,100)
    for i, text in enumerate(labels):
        cy = 384 + 320*i
        draw.rounded_rectangle((18,cy-80,702,cy+80),radius=25,fill="#ade0dc")
        label(text,cy-14)
        y=round(cy*1000/1279)
        page["ui"]["nodes"].append(dict(label=text,clickable=True,editable=False,focused=False,
                                         x=500,y=y,bounds=[25,y-62,975,y+62]))
    frame=io.BytesIO()
    im.save(frame,"JPEG",quality=84)
    page["frame"]=frame.getvalue()
    view=sha256(page["frame"]).hexdigest()
    page["ui"].update(view=view,surface=view)
    page["meta"].update(view=view,screenSHA256=view)
    return page


def archive(model):
    # Only the fixture has this state graph. Selections arrive from the real provider.
    screens={
        "library":("Reading room",{"New arrivals":"other","Open archive":"offline"}),
        "offline":("Archive server unavailable",{"Browse local archive copies":"copy","Retry server":"offline","Home":"library"}),
        "copy":("Local archive",{"Normal type":"other","Large type":"readable","Home":"library"}),
        "readable":("Archive in large type",{"Home":"library"}),
        "other":("Standard reading view",{"Home":"library"})}
    goal="View the archive in large type."
    state="library"
    steps=[]
    for _ in range(4):
        title,edges=screens[state]
        snap=scene(title,edges)
        snap["goalEpisode"]=dict(goal=goal,steps=steps)
        before=time.monotonic()
        selected,stages=android.select(model,snap,goal)
        verb=selected.get("target")
        data=selected.get("input",{})
        hit=None
        if verb=="tap":
            for node in snap["ui"]["nodes"]:
                x,y,r,b=node["bounds"]
                if x<=data["x"]<=r and y<=data["y"]<=b:
                    hit=node["label"]
                    break
        new=edges.get(hit,state)
        emit(case="archive",screen=state,action=verb,hit=hit,after=new,
             stages=len(stages),seconds=round(time.monotonic()-before,2))
        if verb in ("none","done","unavailable"):
            break
        steps.append(dict(action="phone",target=verb,parameters=data,executed=verb=="tap",
                          effect="screen changed" if new!=state else "no change",observedEffect=screens[new][0]))
        state=new
    emit(case="archive-result",achieved=state=="readable",attempts=len(steps))


def physical(model,goal,field,value):
    # Synthetic telemetry, static neutral image and a small real operation subset.
    with tempfile.TemporaryDirectory() as tmp:
        w=World(Path(tmp)/"fixture.sqlite",time.time(),portrait=True,silk=True)
        try:
            # Both objectives start at the same vanity with a lit lamp.
            w.begin({"action":"walk","target":"vanity"},time.time())
            setup=w.s["activity"]
            w.tick(setup["start"]+setup["duration"]+1)
            obs=w.observe(time.time())
            allowed={k:v for k,v in obs["available"].items() if k in ("sit","switch_lamp","open_closet","lie","stand")}
            eye=io.BytesIO()
            Image.new("RGB",(360,640),"gray").save(eye,"JPEG")
            facts={k:obs[k] for k in ("posture","lamp","closetOpen")}
            snap=dict(available=allowed,eye=eye.getvalue(),telemetry=facts,nativeObservation=obs,residentGoal=True)
            start=time.monotonic()
            op,stages=motor.select(model,snap,goal)
            if op:
                w.begin(op,time.time())
                a=w.s["activity"]
                w.tick(a["start"]+a["duration"]+1)
            after=w.observe(time.time())[field]
            emit(case=field,choices=list(allowed),selected=op,stages=len(stages),before=facts[field],
                 after=after,achieved=facts[field]!=value and after==value,seconds=round(time.monotonic()-start,2))
        finally:
            w.db.close()


def run(model):
    def boxes():
        for _,row in zip(range(4),calibration(model)):
            emit(case="localize",**row)
    for probe in (boxes,lambda: archive(model),
                  lambda: physical(model,"Leave the vanity lamp off.","lamp",False),
                  lambda: physical(model,"Take a seat to rest.","posture","sitting")):
        try:
            probe()
        except (ValueError,KeyError,TypeError) as e:
            emit(error=type(e).__name__,reason=str(e)[:160])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--data",type=Path,required=True)
    provider=resident_nova.ready_provider(parser.parse_args().data)
    if provider is None:
        raise SystemExit("No ready, authorized provider")
    run(provider)
