"""Independent size multipliers for wearable articles and complete looks."""
import math
import struct
import performance

def look_key(outfit):
    items=performance.outfit_items(outfit)
    return performance.custom_outfit(*items) if items else outfit

def current(outfit,stored=None):
    stored=stored or {}
    items=performance.outfit_items(outfit)
    whole=stored.get("whole",{}).get(look_key(outfit),1.)
    if items:
        top,bottom=items
        t=stored.get("top",{}).get(top,1.) if top!="none" else None
        b=stored.get("bottom",{}).get(bottom,1.) if bottom!="none" else None
        return dict(outfit=outfit,top=t,bottom=b,whole=whole,onePiece=False,
                    effectiveTop=t*whole if t is not None else None,
                    effectiveBottom=b*whole if b is not None else None)
    return dict(outfit=outfit,top=None,bottom=None,whole=whole,onePiece=True,
                effectiveTop=None,effectiveBottom=None)

def numeric(value):
    if type(value) not in (int,float):raise ValueError("Fit scale must be positive and finite")
    try:value=float(value)
    except OverflowError:raise ValueError("Fit scale must be positive and finite")
    if not math.isfinite(value) or value<=0:raise ValueError("Fit scale must be positive and finite")
    # Native positions and constraint lengths are float32; composite sizing
    # must remain representable in the same format as individual sizing.
    try:
        encoded=struct.unpack("f",struct.pack("f",value))[0]
        scaled=struct.unpack("f",struct.pack("f",value*1e4))[0]
    except (OverflowError,struct.error):raise ValueError("Fit scale exceeds native numeric representation")
    if not encoded or not math.isfinite(encoded) or not math.isfinite(scaled):raise ValueError("Fit scale exceeds native numeric representation")
    return value

def change(outfit,stored,scope,value):
    value=numeric(value)
    if scope not in ("top","bottom","outfit"):raise ValueError("Choose garment or outfit scale")
    updated={slot:dict((stored or {}).get(slot,{}) or {}) for slot in ("top","bottom","whole")}
    items=performance.outfit_items(outfit)
    if items is None and outfit not in performance.WARDROBE:raise ValueError("Choose a valid outfit")
    if scope=="outfit":
        targets=[("whole",look_key(outfit))]
    else:
        if not items:raise ValueError("This is a whole outfit")
        item=items[0 if scope=="top" else 1]
        if item=="none":raise ValueError("There is no selected garment in that layer")
        targets=[(scope,item)]
    for slot,key in targets:
        if value==1:updated[slot].pop(key,None)
        else:updated[slot][key]=value
    # Check the effective factor for any explicitly sized look that reuses
    # the edited article, not only the currently worn combination.
    for key in set(updated['whole'])|{look_key(outfit)}:
        fit=current(key,updated)
        for scaled in (fit['whole'],fit['effectiveTop'],fit['effectiveBottom']):
            if scaled is not None:numeric(scaled)
    return {slot:values for slot,values in updated.items() if values}
