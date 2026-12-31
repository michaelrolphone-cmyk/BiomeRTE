"""Registered native continuous face controls for SenseNova."""
from dataclasses import dataclass
import math
import room_style
import sensenova_spatial as spatial

def controls(snapshot):
    state=snapshot["geometryState"]
    schema=room_style.appearance_schema(state.get("lipRig",False))
    read=(snapshot.get('facts',{}).get('appearance',{}).get('articulation') or {})
    if read.get('status')=='last measured operation':read=(read.get('receipt') or {}).get('measurement') or {}
    current=read.get('face',{})
    if not current:current=state.get("faceChannels",{})
    return schema["faceChannels"]["properties"],current

@dataclass(frozen=True)
class Scalar:
    channel:str
    lo:float
    hi:float
    size:tuple
    plot:tuple
    def value(self,box):
        u,v=spatial.box_center(box);x,y=u*self.size[0],v*self.size[1];l,t,r,b=self.plot
        if not l<=x<=r or not t<=y<=b:raise ValueError("Grounded center outside actual face-channel control")
        return self.lo+(x-l)/(r-l)*(self.hi-self.lo)

def make(snapshot,name,current,lo,hi):
    image,draw=spatial._picture(snapshot["eye"],"Direct native face channel: "+name)
    read=(snapshot.get("facts",{}).get("appearance",{}).get("articulation") or {})
    if read.get('status')=='last measured operation':read=(read.get('receipt') or {}).get('measurement') or {}
    points=read.get("faceLandmarks") or {}
    # Actual face vertices projected in the head's measured local frame.
    if points:
        values=list(points.values());extent=max(max(x[i] for x in values)-min(x[i] for x in values) for i in (0,1))
        cx=(max(x[0] for x in values)+min(x[0] for x in values))/2;cy=(max(x[1] for x in values)+min(x[1] for x in values))/2
        scale=285/max(extent,1e-4)
        draw.rectangle((24,63,600,385),fill="#17232a",outline="#60727c")
        draw.text((32,68),"Actual evaluated facial landmarks (head-local X/Y)",fill="white",font=spatial._font(13))
        for x,y,z in values:
            px=312+(x-cx)*scale;py=230-(y-cy)*scale
            if 24<px<599 and 82<py<385:draw.ellipse((px-1,py-1,px+1,py+1),fill="#92d1dc")
    else:
        draw.text((32,75),"No current measured face landmarks",fill="#ffce64",font=spatial._font(13))
    plot=(48,438,586,518);l,t,r,b=plot
    draw.rectangle(plot,fill="#253c44",outline="white",width=2)
    draw.line((l,(t+b)/2,r,(t+b)/2),fill="#b7dce8",width=2)
    def px(value):return l+(value-lo)*(r-l)/(hi-lo)
    for v in dict.fromkeys((lo,0,hi)):
        if lo<=v<=hi:
            x=px(v);draw.line((x,t,x,b),fill="white",width=1);draw.text((max(l,min(r-36,x-12)),b+5),f"{v:g}",fill="white",font=spatial._font(13))
    x=px(max(lo,min(hi,current)));draw.line((x,t,x,b),fill="#ffce64",width=4)
    draw.text((26,406),f"Measured native channel {current:.3f}. Select any new value.",fill="#ffce64",font=spatial._font(15))
    draw.text((25,570),"Left = minimum; right = maximum. Remaining channels unchanged.",fill="white",font=spatial._font(13))
    reg=Scalar(name,lo,hi,image.size,plot)
    meta=dict(kind="native face channel",channel=name,range=[lo,hi],current=current,imagePixels=list(image.size),plotPixels=list(plot),
              boxCenter="Continuous normalized center, no snapping",roomRevision=snapshot["geometryState"].get("roomRevision"))
    return spatial._encode(image),reg,meta

def select(snapshot,goal,choose,ground):
    ranges,current=controls(snapshot);pending=dict(ranges);values=[]
    while pending:
        options=[({"channel":k},f"{k}: measured {current.get(k,0):.3f}, native range {v['minimum']}..{v['maximum']}") for k,v in pending.items()]
        options.append(({"done":True},"Apply the selected face edits" if values else "No custom facial edit needed"))
        picked=choose(goal+"; select the next face/eye/lip/tongue channel to change, or finish.",options)
        if picked.get("done"):break
        k=picked.get("channel")
        if k not in pending:raise ValueError("Unknown native face control")
        v=pending.pop(k);image,reg,meta=make(snapshot,k,current.get(k,0),v["minimum"],v["maximum"])
        value=reg.value(ground(goal+"; select the precise "+k+" value in the registered bar.",image,meta))
        values.append({"channel":k,"value":value})
        snapshot["telemetry"]["faceControlProposal"]=list(values)
    return values
