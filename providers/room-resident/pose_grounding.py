"""Continuous model-directed, registered native joint-axis selection.

No named poses or evenly sampled angle menu is substituted. The supported
provider bbox center selects a real angle on the enrolled joint's signed
domain. The original resident eye is embedded with the current measured
skeleton (not a generated view). Each unedited axis preserves its current
control value. A transaction can address every actual native DoF.
"""
from dataclasses import dataclass
import math
import performance
import sensenova_spatial as spatial

LINKS=(("Pelvis","Spine"),("Spine","Chest"),("Chest","Neck"),("Neck","Head"),
       *[(a+s,b+s) for s in "LR" for a,b in (
          ("UpperArm","Forearm"),("Forearm","Hand"),("Thigh","Shin"),("Shin","Foot"),
          ("Hand","Thumb"),("Hand","Index"),("Hand","Middle"),("Hand","Ring"),("Hand","Little"))],
        *[("Chest","UpperArm"+s) for s in "LR"],*[("Pelvis","Thigh"+s) for s in "LR"])

def _reading(snapshot):
    read=(snapshot.get("facts",{}).get("appearance") or {}).get("articulation") or {}
    if read.get("status")=="last measured operation":read=(read.get("receipt") or {}).get("measurement") or {}
    return read

def _diagram(draw,positions,selected,region,axes,title):
    l,t,r,b=region;draw.rectangle(region,fill="#17232a",outline="#60727c")
    draw.text((l+8,t+6),title,fill="white",font=spatial._font(13))
    if not positions:
        draw.text((l+10,t+44),"Actual rig observation unavailable",fill="#ffce64",font=spatial._font(12));return
    ai,bi=axes;xs=[v[ai] for v in positions.values()];ys=[v[bi] for v in positions.values()]
    if not xs:return
    extent=max(max(xs)-min(xs),max(ys)-min(ys),.04)
    cx=(min(xs)+max(xs))/2;cy=(min(ys)+max(ys))/2
    k=min(r-l-24,b-t-34)/extent
    def pixel(v):return ((l+r)/2+(v[ai]-cx)*k,(t+b+18)/2-(v[bi]-cy)*k)
    for u,v in LINKS:
        if u in positions and v in positions:draw.line([pixel(positions[u]),pixel(positions[v])],fill="#8da9b5",width=2)
    for name,v in positions.items():
        x,y=pixel(v);color="#ffce64" if name==selected else "#92d1dc"
        radius=4 if name==selected else 2
        draw.ellipse((x-radius,y-radius,x+radius,y+radius),fill=color)
        if name==selected:draw.text((x+5,y-8),name,fill=color,font=spatial._font(12))

@dataclass(frozen=True)
class AxisRegistration:
    joint:str
    axis:int
    name:str
    lo:float
    hi:float
    width:int
    height:int
    plot:tuple
    def point(self,box):
        u,v=spatial.box_center(box)
        l,t,r,b=self.plot;x,y=u*self.width,v*self.height
        if not l<=x<=r or not t<=y<=b:raise ValueError("Grounded center lies outside the registered angle bar")
        # Preserve arbitrary native angle precision; no snapping or buckets.
        return self.lo+(x-l)/(r-l)*(self.hi-self.lo)
    def metadata(self):
        return dict(kind="native joint angle",joint=self.joint,axis=self.axis,axisName=self.name,
                    limitsDegrees=[self.lo,self.hi],imagePixels=[self.width,self.height],
                    plotPixels=list(self.plot),axes="Left = minimum signed angle; right = maximum signed angle; degrees",
                    boxCenter="Continuous normalized bbox center; no rounding/snapping.")

def make_axis(snapshot,joint,axis,values):
    name,lo,hi=performance.AXES[joint][axis]
    image,draw=spatial._picture(snapshot["eye"],"Direct native joint control: "+joint+" / "+name)
    read=_reading(snapshot);positions=read.get("positions") or {}
    # Actual room-space skeleton views, with no invented points and no
    # detached generic figure. Model sees its present first-person eye too.
    _diagram(draw,positions,joint,(18,68,307,390),(0,1),"Measured skeleton X / height")
    _diagram(draw,positions,joint,(320,68,609,390),(2,1),"Measured skeleton Z / height")
    plot=(48,438,586,518);l,t,r,b=plot
    draw.rectangle(plot,fill="#253c44",outline="white",width=2)
    draw.line((l,t+(b-t)/2,r,t+(b-t)/2),fill="#b7dce8",width=2)
    def px(value):return l+(value-lo)*(r-l)/(hi-lo)
    for v in (lo,0,hi):
        if not lo<=v<=hi:continue
        x=px(v);draw.line((x,t,x,b),fill="#8ba8ad",width=1)
        draw.text((max(l,min(r-36,x-14)),b+5),f"{v:g} deg",fill="white",font=spatial._font(13))
    current=values[joint][axis];x=px(current)
    draw.line((x,t,x,b),fill="#ffce64",width=4)
    draw.text((25,405),f"Current control {current:.2f} degrees. Select new angle inside bar.",fill="#ffce64",font=spatial._font(15))
    draw.text((25,568),"Room X/Z/height are measured metres. Angle is local signed offset.",fill="white",font=spatial._font(13))
    draw.text((25,590),"Other axes remain unchanged; physical contact may constrain a requested motion.",fill="white",font=spatial._font(12))
    reg=AxisRegistration(joint,axis,name,lo,hi,*image.size,plot)
    metadata=reg.metadata();metadata.update(currentDegrees=current,observationStatus=read.get("status", "unavailable"),
        roomRevision=snapshot.get("geometryState",{}).get("roomRevision"))
    return spatial._encode(image),reg,metadata

def select(snapshot,goal,choose,ground):
    current=snapshot.get("geometryState",{}).get("jointOffsets") or {}
    values={k:list(current.get(k,[0]*len(axes))) for k,axes in performance.AXES.items()}
    candidates={(key,i):(key,i,name,lo,hi) for key,axes in performance.AXES.items()
                for i,(name,lo,hi) in enumerate(axes)}
    edited={}
    # Finite only by native physical degrees of freedom. No arbitrary joint
    # or task count maximum; all axes can be edited in the same operation.
    while candidates:
        options=[]
        for joint,i,name,lo,hi in candidates.values():
            options.append(({"joint":joint,"axis":i},
                f"{joint} / {name}; signed {lo:g}..{hi:g} deg, current {values[joint][i]:.2f} deg"))
        options.append(({"done":True},"Apply the selected continuous joint adjustments" if edited else "No direct joint adjustment needed"))
        chosen=choose(goal+"; choose the next native joint axis to adjust, or finish. Do not choose an unrelated axis.",options)
        if chosen.get("done"):break
        key=(chosen.get("joint"),chosen.get("axis"))
        if key not in candidates:raise ValueError("Selected joint axis is not an offered native control")
        joint,axis,name,lo,hi=candidates.pop(key)
        image,registration,metadata=make_axis(snapshot,joint,axis,values)
        box=ground(goal+f"; choose the desired {joint} {name} signed angle. Yellow is the current control. Ground the position in the angle bar; do not ground the body, actual eye, or text.",image,metadata)
        value=registration.point(box)
        values[joint][axis]=value
        edited[joint]=list(values[joint])
        # The following choice sees the proposed edits, not a fabricated
        # observed pose. Actual geometry is measured only after dispatch.
        snapshot["telemetry"]["directPoseProposal"]=edited.copy()
    return [{"joint":k,"angles":v} for k,v in edited.items()]
