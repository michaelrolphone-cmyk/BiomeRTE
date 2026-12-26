"""Persistent sizing of actual wardrobe articles, independent of body scale."""
import math
import struct
import performance

def current(outfit,stored=None):
    stored=stored or {}
    items=performance.outfit_items(outfit)
    if items:
        top,bottom=items
        t=stored.get("top",{}).get(top,1.) if top!="none" else None
        b=stored.get("bottom",{}).get(bottom,1.) if bottom!="none" else None
        whole=t if t is not None and (b is None or b==t) else b if t is None else None
        return dict(outfit=outfit,top=t,bottom=b,whole=whole,onePiece=False)
    return dict(outfit=outfit,top=None,bottom=None,whole=stored.get("whole",{}).get(outfit,1.),onePiece=True)

def change(outfit,stored,scope,value):
    if type(value) not in (int,float):raise ValueError("Fit scale must be positive and finite")
    try:value=float(value)
    except OverflowError:raise ValueError("Fit scale must be positive and finite")
    if not math.isfinite(value) or value<=0:raise ValueError("Fit scale must be positive and finite")
    # Native positions and constraint lengths are float32. Reject only
    # numeric values that cannot be represented by that processing format.
    try:
        encoded=struct.unpack("f",struct.pack("f",value))[0]
        # Native rest coordinates use millimetre-like units. Verify that
        # scaled coordinates remain representable even beyond room dimensions.
        scaled=struct.unpack("f",struct.pack("f",value*1e4))[0]
    except (OverflowError,struct.error):raise ValueError("Fit scale exceeds native numeric representation")
    if not encoded or not math.isfinite(encoded) or not math.isfinite(scaled):raise ValueError("Fit scale exceeds native numeric representation")
    if scope not in ("top","bottom","outfit"):raise ValueError("Choose garment or outfit scale")
    updated={slot:dict((stored or {}).get(slot,{}) or {}) for slot in ("top","bottom","whole")}
    items=performance.outfit_items(outfit)
    if items:
        targets=[(slot,item) for slot,item in zip(("top","bottom"),items) if item!="none" and scope in (slot,"outfit")]
        if not targets:raise ValueError("There is no selected garment in that layer")
    else:
        if outfit not in performance.WARDROBE or scope!="outfit":raise ValueError("This is a whole outfit")
        targets=[("whole",outfit)]
    for slot,key in targets:
        if value==1:updated[slot].pop(key,None)
        else:updated[slot][key]=float(value)
    return {slot:values for slot,values in updated.items() if values}
