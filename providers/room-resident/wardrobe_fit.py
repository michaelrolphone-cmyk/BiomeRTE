"""Independent local material dimensions for articles and complete looks."""
import math
import struct
import copy
import performance

AXES=("width","length","depth")
DIMENSIONS=("uniform",*AXES)

def look_key(outfit):
    items=performance.outfit_items(outfit)
    return performance.custom_outfit(*items) if items else outfit

def article_values(stored,slot,key):
    saved=stored.get("defaults",{}).get(slot,{}).get(key,{})
    axes=stored.get(slot+"Axes",{}).get(key,{})
    return {"uniform":stored.get(slot,{}).get(key,saved.get("uniform",1.)),
            **{axis:axes.get(axis,saved.get(axis,1.)) for axis in AXES}}

def effective(a,w):
    return {axis:a["uniform"]*a[axis]*w["uniform"]*w[axis] for axis in AXES}

def current(outfit,stored=None):
    stored=stored or {}
    items=performance.outfit_items(outfit)
    key=look_key(outfit)
    whole=article_values(stored,"whole",key)
    if items:
        top,bottom=items
        t=article_values(stored,"top",top) if top!="none" else None
        b=article_values(stored,"bottom",bottom) if bottom!="none" else None
        return dict(outfit=outfit,top=t["uniform"] if t else None,bottom=b["uniform"] if b else None,whole=whole["uniform"],onePiece=False,
                    effectiveTop=t["uniform"]*whole["uniform"] if t else None,effectiveBottom=b["uniform"]*whole["uniform"] if b else None,
                    dimensions={"top":t,"bottom":b,"outfit":whole},
                    effectiveDimensions={"top":effective(t,whole) if t else None,"bottom":effective(b,whole) if b else None},
                    savedDefaults={"top":stored.get("defaults",{}).get("top",{}).get(top),
                                   "bottom":stored.get("defaults",{}).get("bottom",{}).get(bottom)})
    return dict(outfit=outfit,top=None,bottom=None,whole=whole["uniform"],onePiece=True,effectiveTop=None,effectiveBottom=None,
                dimensions={"top":None,"bottom":None,"outfit":whole},effectiveDimensions={"outfit":effective(whole,dict.fromkeys(DIMENSIONS,1.))},
                savedDefaults={"outfit":stored.get("defaults",{}).get("whole",{}).get(key)})

def numeric(value):
    if type(value) not in (int,float):raise ValueError("Fit scale must be positive and finite")
    try:value=float(value)
    except OverflowError:raise ValueError("Fit scale must be positive and finite")
    if not math.isfinite(value) or value<=0:raise ValueError("Fit scale must be positive and finite")
    try:
        encoded=struct.unpack("f",struct.pack("f",value))[0]
        scaled=struct.unpack("f",struct.pack("f",value*1e4))[0]
    except (OverflowError,struct.error):raise ValueError("Fit scale exceeds native numeric representation")
    if not encoded or not math.isfinite(encoded) or not math.isfinite(scaled):raise ValueError("Fit scale exceeds native numeric representation")
    return value

def target(outfit,scope,article_only=False):
    if scope not in ("top","bottom","outfit"):raise ValueError("Choose garment or outfit scale")
    items=performance.outfit_items(outfit)
    if items is None and outfit not in performance.WARDROBE:raise ValueError("Choose a valid outfit")
    if scope=="outfit":
        if items and article_only:raise ValueError("Choose an individual garment to save a default")
        return "whole",look_key(outfit)
    if not items:raise ValueError("This is a whole outfit")
    item=items[0 if scope=="top" else 1]
    if item=="none":raise ValueError("There is no selected garment in that layer")
    return scope,item

def validate(stored,outfit):
    keys=set(stored.get("whole",{}))|set(stored.get("wholeAxes",{}))|{look_key(outfit)}
    for key in keys:
        fit=current(key,stored)
        for dims in fit["effectiveDimensions"].values():
            if dims:
                for value in dims.values():numeric(value)
    return stored

def clean(stored):
    for slot in ("top","bottom","whole"):
        for key,axes in list(stored.get(slot+"Axes",{}).items()):
            if not axes:stored[slot+"Axes"].pop(key)
        if not stored.get(slot):stored.pop(slot,None)
        if not stored.get(slot+"Axes"):stored.pop(slot+"Axes",None)
    return stored

def change(outfit,stored,scope,value,axis="uniform"):
    value=numeric(value)
    if axis not in DIMENSIONS:raise ValueError("Choose uniform, width, length or depth")
    updated=copy.deepcopy(stored or {})
    slot,key=target(outfit,scope)
    saved=updated.get("defaults",{}).get(slot,{}).get(key,{})
    values=updated.setdefault(slot,{}) if axis=="uniform" else updated.setdefault(slot+"Axes",{}).setdefault(key,{})
    name=key if axis=="uniform" else axis
    # 1.0 explicitly means factory size, even if the saved default differs.
    if value==saved.get(axis,1.):values.pop(name,None)
    else:values[name]=value
    return validate(clean(updated),outfit)

def default(outfit,stored,scope,operation):
    updated=copy.deepcopy(stored or {})
    slot,key=target(outfit,scope,article_only=True)
    if operation=="save":
        values=article_values(updated,slot,key)
        updated.setdefault("defaults",{}).setdefault(slot,{})[key]=values
    elif operation!="restore":raise ValueError("Choose save or restore")
    updated.get(slot,{}).pop(key,None)
    updated.get(slot+"Axes",{}).pop(key,None)
    return validate(clean(updated),outfit)

def select_state(state,outfit):
    """Newly donned articles start at explicitly saved defaults.

    A retained article keeps its current fit through a mixed outfit change.
    Earlier scalar settings with no saved default remain persistent.
    """
    stored=state.get("wardrobeFitScales")
    if not stored or not stored.get("defaults"):return
    def articles(key):
        items=performance.outfit_items(key)
        return {(slot,item) for slot,item in zip(("top","bottom"),items) if item!="none"} if items else {("whole",look_key(key))}
    entering=articles(outfit)-articles(state.get("outfit"))
    new=copy.deepcopy(stored)
    for slot,key in entering:
        if key not in new.get("defaults",{}).get(slot,{}):continue
        new.get(slot,{}).pop(key,None)
        new.get(slot+"Axes",{}).pop(key,None)
    state["wardrobeFitScales"]=clean(new)
