"""Measured native scroll containers and optional deterministic finger gestures.

Native directional action names describe content motion; a physical swipe is
opposite. If a platform exposes scrollability but not axis directions, choices
are clearly labeled finger gestures in the observed region, not promised app
effects. Retain exact source/bounds/action identity through fresh validation.
"""
import hashlib
import json
import re

DIRECTIONS = ("up", "down", "left", "right")
ACTIONS = DIRECTIONS + ("forward", "backward")
OPPOSITE = dict(up="down", down="up", left="right", right="left")


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":")).encode()).hexdigest()


def _bounds(value):
    return (isinstance(value,list) and len(value)==4
            and all(type(v) is int and 0<=v<=1000 for v in value)
            and value[0]<value[2] and value[1]<value[3])


def from_hierarchy(root, width, height, package):
    rows={}
    for node in root.iter("node"):
        a=node.attrib
        if (a.get("package")!=package or a.get("enabled")!="true" or a.get("visible-to-user")!="true"
                or a.get("password")=="true" or a.get("editable")=="true"):
            continue
        actions=[name for name in ACTIONS if name in a.get("scroll-actions","").split(",")]
        scrollable=a.get("scrollable")=="true"
        if not scrollable and not actions:continue
        box=re.fullmatch(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]",a.get("bounds",""))
        if not box:continue
        l,t,r,b=map(int,box.groups())
        l,t,r,b=max(0,l),max(0,t),min(width,r),min(height,b)
        if r<=l or b<=t:continue
        bounds=[round(1000*l/width),round(1000*t/height),round(1000*r/width),round(1000*b/height)]
        if not _bounds(bounds):continue
        # Resource/class come from the measured native container; never infer
        # a label or a scroll axis from the application name or a screenshot.
        cls=a.get("class","")
        resource=a.get("resource-id","")
        label=a.get("content-desc","").strip() or cls.rsplit(".",1)[-1] or resource.rsplit("/",1)[-1] or "scrollable region"
        ident=_digest([package,cls,resource,bounds,actions,scrollable])
        rows[ident]=dict(id=ident,label=label,bounds=bounds,nativeActions=actions,scrollable=scrollable)
    return sorted(rows.values(),key=lambda r:(r["bounds"],r["id"]))


def normalize(raw):
    if not isinstance(raw,list):return []
    rows={}
    for row in raw:
        if not isinstance(row,dict):continue
        ident=row.get("id");label=row.get("label");bounds=row.get("bounds");actions=row.get("nativeActions")
        if (not isinstance(ident,str) or not re.fullmatch("[0-9a-f]{64}",ident)
                or not isinstance(label,str) or not label or not _bounds(bounds)
                or not isinstance(actions,list) or not all(a in ACTIONS for a in actions)
                or type(row.get("scrollable")) is not bool or not (row["scrollable"] or actions)):
            continue
        value=dict(id=ident,label=label,bounds=list(bounds),nativeActions=[a for a in ACTIONS if a in actions],
                   scrollable=row["scrollable"])
        # A conflicting identity is not a measured region.
        if ident in rows and rows[ident]!=value:rows[ident]=None
        else:rows.setdefault(ident,value)
    return [v for v in rows.values() if v]


def finger_directions(region):
    native=[direction for direction in DIRECTIONS if direction in region["nativeActions"]]
    # If only forward/backward or isScrollable is exposed, the axis is not
    # known. Offer actual in-region finger directions without claiming a
    # native semantic direction or guaranteed scroll.
    return [(OPPOSITE[d],d) for d in native] if native else [(d,None) for d in DIRECTIONS]


def gesture(region, finger):
    l,t,r,b=region["bounds"]
    # Use the central half of the observed rectangle. End points are derived
    # from the native geometry, not fixed screen pixels or guessed boxes.
    x=(l+r)//2;y=(t+b)//2
    lx=(3*l+r)//4;rx=(l+3*r)//4;ty=(3*t+b)//4;by=(t+3*b)//4
    endpoints={"up":(x,by,x,ty),"down":(x,ty,x,by),
               "left":(rx,y,lx,y),"right":(lx,y,rx,y)}
    if finger not in endpoints:return None
    x1,y1,x2,y2=endpoints[finger]
    if not (l<x1<r and l<x2<r and t<y1<b and t<y2<b and (x1,y1)!=(x2,y2)):return None
    return dict(x=x1,y=y1,x2=x2,y2=y2)


def region_digest(region):
    return _digest([region["id"],region["bounds"],region["nativeActions"],region["scrollable"]])


def resolve(ui, binding):
    if (not ui or ui.get("sensitive") or ui.get("blocked") or not isinstance(binding,dict)
            or set(binding) not in ({"regionId","regionDigest","fingerDirection"},{"regionId","regionDigest","fingerDirection","gesture"})):return None
    matches=[row for row in normalize(ui.get("scrollRegions"))
             if row["id"]==binding["regionId"]]
    if len(matches)!=1:return None
    region=matches[0];finger=binding["fingerDirection"]
    if region_digest(region)!=binding["regionDigest"] or finger not in [d for d,_ in finger_directions(region)]:return None
    value=binding.get("gesture") if "gesture" in binding else gesture(region,finger)
    if not isinstance(value,dict) or set(value)!={"x","y","x2","y2"} or any(type(v) is not int for v in value.values()):return None
    l,t,r,b=region["bounds"];x,y,x2,y2=(value[k] for k in ("x","y","x2","y2"))
    if not (l<x<r and l<x2<r and t<y<b and t<y2<b):return None
    movement=("up" if x==x2 and y2<y else "down" if x==x2 and y2>y else "left" if y==y2 and x2<x else "right" if y==y2 and x2>x else None)
    if movement!=finger:return None
    return region,value


def options(ui):
    if not ui or ui.get("sensitive") or ui.get("blocked") or ui.get("stale"):return []
    out=[]
    for region in normalize(ui.get("scrollRegions")):
        for finger,content in finger_directions(region):
            binding=dict(regionId=region["id"],regionDigest=region_digest(region),fingerDirection=finger)
            if not resolve(ui,binding):continue
            coords=", ".join(str(v) for v in region["bounds"])
            label=(f"Scroll content {content} (finger swipe {finger})" if content else
                   f"Swipe {finger} inside native scrollable region (axis not specified)")
            out.append((binding,f"{label}: {region['label']}; measured bounds [{coords}]. App result is to be observed."))
    return out
