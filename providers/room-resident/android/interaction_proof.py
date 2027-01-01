"""Local Android gesture evidence, shared by resident and native bridge.

A display mapping is not its full accessibility list. A coordinate is valid
only in the same authenticated focused surface and against the observed local
target/corridor. A uniquely bound actionable control is identified by its actual
accessibility state and geometry, not the animation painted behind it. No screenshot, text, or inferred completion is retained.
"""
import hashlib
import io
import json
import re

TOUCH = ('tap','hold','swipe')
FLAGS = ('label','x','y','bounds','editable','focused','clickable','selected','checked','editorState','textUnits','showingHint','hint')

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def focus_identity(focus):
    # Task resumption behind a stable system overlay does not move its targets.
    return {k:focus.get(k) for k in ('kind','package','windowId','windowType','protection','rotation')}

def public_mapping(ui, size):
    if not ui or ui.get('sensitive') or ui.get('blocked'):
        return None
    # Both authenticated native observation domains use the same measured
    # focus/surface/size and local recheck contract. The old emulator-only
    # predicate made every paired physical-handset gesture lack a proof.
    device=ui.get('device');physical=ui.get('physical')
    if not ((device=='play' and physical is False) or (device=='physical' and physical is True)):
        return None
    focus=ui.get('focusWindow')
    if not isinstance(focus,dict) or focus.get('protection') or focus.get('package')!=ui.get('package'):
        return None
    if not ui.get('surface') or not size or len(size)!=2 or any(type(v) is not int or not 0<v<=16384 for v in size):
        return None
    if ui.get('width') is not None and [ui.get('width'),ui.get('height')]!=list(size):
        return None
    return dict(device=device,package=ui.get('package'),surface=ui['surface'],
                focusWindow=focus_identity(focus),
                screenSize=list(size))

def _image(frame):
    # Pillow is already used by the resident and installed on the Mac Play
    # bridge. Legacy sidecars never generate a relaxed visual proof.
    if not frame:return None
    try:
        from PIL import Image
        with Image.open(io.BytesIO(frame)) as im:
            return im.convert('RGB')
    except (ImportError,OSError,ValueError):
        return None

def _coords(target, data):
    keys=('x','y','x2','y2') if target=='swipe' else ('x','y')
    if not isinstance(data,dict) or any(type(data.get(k)) is not int or not 0<=data[k]<=1000 for k in keys):
        raise ValueError('Invalid Android visual coordinates')
    return {k:data[k] for k in keys}

def _pixels(point,size):
    return tuple(round(n*(d-1)/1000) for n,d in zip(point,size))

def _region(target, data, size, boxes=(), control=None):
    # A gesture samples its actual swept corridor, not an enclosing rectangle
    # full of unrelated changing controls. The radius is a physical touch
    # contact margin, scaled by display resolution (about 12px at 720px).
    from PIL import Image,ImageDraw
    w,h=size;radius=max(2,round(min(size)/60))
    start=_pixels((data['x'],data['y']),size)
    end=_pixels((data['x2'],data['y2']),size) if target=='swipe' else start
    mask=Image.new('1',size,0);draw=ImageDraw.Draw(mask)
    if target=='swipe':
        draw.line([start,end],fill=1,width=radius*2+1)
    for x,y in (start,end):
        draw.ellipse((x-radius,y-radius,x+radius,y+radius),fill=1)
    if target!='swipe':
        rectangles=[]
        if control and isinstance(control.get('bounds'),list):rectangles.append(control['bounds'])
        for box in boxes:
            if isinstance(box,dict) and all(isinstance(box.get(k),(int,float)) and 0<=box[k]<=1 for k in ('x1','y1','x2','y2')):
                rectangles.append([round(box[k]*1000) for k in ('x1','y1','x2','y2')])
        for left,top,right,bottom in rectangles:
            if left<=data['x']<=right and top<=data['y']<=bottom:
                a=_pixels((left,top),size);b=_pixels((right,bottom),size)
                draw.rectangle((a[0]-radius,a[1]-radius,b[0]+radius,b[1]+radius),fill=1)
    return mask

def _local_nodes(ui, mask, *, actionable=False, bound_bounds=None):
    w,h=mask.size;rows=[]
    for n in ui.get('nodes',[]):
        if not isinstance(n,dict) or type(n.get('x')) is not int or type(n.get('y')) is not int:continue
        point=_pixels((n['x'],n['y']),(w,h))
        b=n.get('bounds')
        if isinstance(b,list) and len(b)==4 and all(type(v) is int and 0<=v<=1000 for v in b):
            a=_pixels(b[:2],(w,h));z=_pixels(b[2:],(w,h))
            hit=mask.crop((a[0],a[1],z[0]+1,z[1]+1)).getbbox() is not None
        else:hit=bool(mask.getpixel(point))
        if hit and (not actionable or n.get('clickable') or n.get('editable')):
            # Hash the local semantic identity, including controls that might
            # newly cover the gesture. A label is never retained in the proof.
            row={k:n[k] for k in FLAGS if k in n}
            # A previously observed enclosing layout whose center is
            # outside the actual native child is not a second hit recipient.
            # Retain its measured geometry and all flags, not its changing
            # media label; a new overlapping control still changes the hash.
            if (bound_bounds and n.get('clickable') and not n.get('editable') and isinstance(b,list) and len(b)==4
                    and b!=bound_bounds and b[0]<=bound_bounds[0] and b[1]<=bound_bounds[1]
                    and b[2]>=bound_bounds[2] and b[3]>=bound_bounds[3]
                    and not (bound_bounds[0]<=n['x']<=bound_bounds[2] and bound_bounds[1]<=n['y']<=bound_bounds[3])):
                row.pop('label',None)
            rows.append(row)
    return digest(sorted(digest(n) for n in rows))

def _local_pixels(image,mask):
    from PIL import Image
    # Exact decoded pixels within the actual selected contact/target region.
    # Outside animation and JPEG container differences do not enter the hash.
    selected=Image.new('RGB',image.size);selected.paste(image,mask=mask)
    bbox=mask.getbbox()
    return hashlib.sha256(selected.crop(bbox).tobytes()).hexdigest()

def _bound_target(ui,target,data,control=None,expected=None,semantic=False):
    """Exact positive identity at the selected point, not an inferred control.

    Older/raw coordinate selections do not have this authority. A measured
    control must be uniquely actionable at the selected point and match the
    binding made by the chooser. Semantic keys remain hashed in receipts.
    """
    if target not in ('tap','hold') or not (control or expected):return None
    x,y=data['x'],data['y']
    matches=[]
    for n in ui.get('nodes',[]):
        if not isinstance(n,dict):continue
        b=n.get('bounds')
        if not (isinstance(b,list) and len(b)==4 and all(type(v) is int for v in b)
                and b[0]<=x<=b[2] and b[1]<=y<=b[3]):continue
        if not (n.get('clickable') or n.get('editable')) or (not n.get('label') and not semantic):continue
        # All state, including selected/checked/editor state, participates.
        identity=digest({k:n[k] for k in FLAGS if k in n})
        if control is not None:
            if control.get('package',ui.get('package'))!=ui.get('package'):continue
            if any(n.get(k)!=v for k,v in control.items() if k!='package'):continue
        if expected is not None and identity!=expected:continue
        matches.append(identity)
    return matches[0] if len(matches)==1 else None

def _semantic_anchor(ui, bound, selected=None, expected=None):
    if not bound:return None
    parents=[n for n in ui.get('nodes',[]) if digest({k:n[k] for k in FLAGS if k in n})==bound]
    if len(parents)!=1:return None
    parent=parents[0];b=parent.get('bounds')
    if not b or not parent.get('clickable') or parent.get('editable'):return None
    found=[]
    for n in ui.get('nodes',[]):
        if not n.get('label') or n.get('editable'):continue
        c=n.get('bounds')
        if not c or not (b[0]<=c[0]<=c[2]<=b[2] and b[1]<=c[1]<=c[3]<=b[3]):continue
        value=digest({k:n[k] for k in FLAGS if k in n})
        if selected is not None and n!=selected:continue
        if expected is not None and value!=expected:continue
        found.append(value)
    return found[0] if len(found)==1 else None


def _semantic_target(ui,target,coords,selected=None,expected=None):
    # A native accessibility action label can be measured even when its
    # clickable bit is absent. Bind the exact semantic node and native hit
    # center instead of depending on animation under that label.
    if target not in ('tap','hold') or not (selected is not None or expected):return None
    matches=[]
    for n in ui.get('nodes',[]):
        if not n.get('label') or n.get('editable'):continue
        if n.get('x')!=coords['x'] or n.get('y')!=coords['y']:continue
        b=n.get('bounds')
        if not (isinstance(b,list) and len(b)==4 and b[0]<=coords['x']<=b[2] and b[1]<=coords['y']<=b[3]):continue
        value=digest({k:n[k] for k in FLAGS if k in n})
        if selected is not None and n!=selected:continue
        if expected is not None and value!=expected:continue
        matches.append(value)
    return matches[0] if len(matches)==1 else None


def media_hold_binding(ui,coords=None,diagnostic=None):
    """Measured native media canvas; only for its deliberate hold gesture.

    A moving image is the target, not a changing button. Use the real
    stacked media action rail, creator/sound identity, actual geometry and
    current app focus. Unrelated taps keep their original proof contract.
    """
    if diagnostic is not None:diagnostic.update(reason='no authenticated native surface')
    if not ui or ui.get('blocked') or ui.get('sensitive'):return None
    nodes=ui.get('nodes',())
    if diagnostic is not None:diagnostic.update(reason='measuring media canvas',
        editableNodes=sum(bool(n.get('editable')) for n in nodes),
        focusedEditors=sum(bool(n.get('editable') and n.get('focused')) for n in nodes))
    def label(n):return ' '.join(str(n.get('label','')).casefold().split())
    def role(n):
        value=label(n)
        m=re.match(r'((?:un)?like(?: video)?|read or add comments?|comments?|share(?: this)? video|share|(?:un)?save video|add to favorites|remove from favorites|favorites?)(?:$|[ ,:.])',value)
        return m[1] if m else None
    # Do not infer an open modal from an unrelated label. The real player
    # can expose its inline composer and passive controls while its canvas
    # remains available. Current window mapping and actual geometrically
    # overlapping native controls establish the hold target instead.
    def author(n):return label(n).endswith(' profile') or bool(re.fullmatch(r'@[\w.]+',label(n)))
    anchors=[n for n in nodes if author(n) or label(n).startswith(('sound','original sound'))]
    if diagnostic is not None:
        diagnostic.update(nativeRailRoles=sorted({role(n) for n in nodes if role(n)}),
                          authorAnchor=any(author(n) for n in anchors),soundAnchor=any(label(n).startswith(('sound','original sound')) for n in anchors))
    if not any(author(n) for n in anchors):
        if diagnostic is not None:diagnostic['reason']='no actual native media author anchor'
        return None
    rails=[]
    for right in (True,False):
        rail=[n for n in nodes if role(n) and isinstance(n.get('bounds'),list)
              and len(n['bounds'])==4 and (n['x']>500 if right else n['x']<500)]
        if len({role(n) for n in rail})<2:continue
        if len({n['y'] for n in rail})<2:continue
        if diagnostic is not None:diagnostic.update(railCount=len(rail),railClickable=sum(bool(n.get('clickable')) for n in rail))
        left=min(n['bounds'][0] for n in rail);edge=max(n['bounds'][2] for n in rail)
        top=min(n['bounds'][1] for n in rail);bottom=max(n['bounds'][3] for n in rail)
        if not top<bottom:continue
        bounds=[0,top,left,bottom] if right else [edge,top,1000,bottom]
        if bounds[0]>=bounds[2]:continue
        y=(top+bottom)//2
        def blocker(n):
            bb=n.get('bounds')
            if not (n.get('clickable') or n.get('editable')) or not bb:return False
            if n.get('editable'):return True
            if not n.get('editable') and re.fullmatch(r'(?:video|video player|media player|play video|pause video|video content|playback)',label(n)):
                return False
            if not n.get('editable') and not label(n) and bb[1]<=top and bb[3]>=bottom and (bb[0]<=bounds[0] or bb[2]>=bounds[2]):return False
            if not n.get('editable') and bb[0]<=bounds[0] and bb[1]<=top and bb[2]>=bounds[2] and bb[3]>=bottom:return False
            return True
        intervals=sorted((max(bounds[0],n['bounds'][0]),min(bounds[2],n['bounds'][2])) for n in nodes
                         if blocker(n) and n['bounds'][1]<=y<=n['bounds'][3] and n['bounds'][0]<bounds[2] and n['bounds'][2]>bounds[0])
        gaps=[];edge=bounds[0]
        for left,end in intervals:
            if left>edge:gaps.append((edge,left))
            edge=max(edge,end)
        if edge<bounds[2]:gaps.append((edge,bounds[2]))
        if not gaps:continue
        left,end=max(gaps,key=lambda b:b[1]-b[0])
        point=dict(x=(left+end)//2,y=y)
        chosen=coords or point
        if not(bounds[0]<chosen['x']<bounds[2] and top<chosen['y']<bottom):continue
        # A measured passive semantic media label is valid even if its
        # parent owns the gesture. Any unrelated actual actionable overlay
        # at the selected coordinate invalidates the original target.
        for n in nodes:
            bb=n.get('bounds')
            if blocker(n) and bb[0]<=chosen['x']<=bb[2] and bb[1]<=chosen['y']<=bb[3]:break
        else:
            rails.append((point,dict(bounds=bounds,
                rail=digest(sorted((role(n),n['bounds'],bool(n.get('selected')),bool(n.get('checked'))) for n in rail)),
                identity=digest(sorted((label(n),n.get('bounds')) for n in anchors)))))
    if diagnostic is not None:diagnostic.update(candidateCount=len(rails),reason='measured native media canvas' if len(rails)==1 else 'no unique unobstructed media canvas')
    return rails[0] if len(rails)==1 else None


def _proof(ui,frame,target,data,boxes,control,scroll=None,semantic=None,media=False):
    image=_image(frame)
    if image is None:return None
    mapping=public_mapping(ui,list(image.size))
    if not mapping:return None
    coords=_coords(target,data)
    if scroll is not None:
        try: from . import scroll_regions
        except ImportError: import scroll_regions
        measured=scroll_regions.resolve(ui,scroll)
        if target!='swipe' or not measured or measured[1]!=coords:return None
    semantic_target=_semantic_target(ui,target,coords,selected=semantic) if semantic is not None else None
    geometry_control=control or ({'bounds':semantic['bounds']} if semantic_target else None)
    mask=_region(target,coords,image.size,boxes,geometry_control)
    result=dict(version=2,mapping=mapping,target=target,coordinates=coords,
                boxes=list(boxes),controlBounds=control.get('bounds') if control else None,
                observedView=ui.get('view'),screenSHA256=hashlib.sha256(frame).hexdigest(),
                localControls=_local_nodes(ui,mask),localPixels=_local_pixels(image,mask),
                boundTarget=_bound_target(ui,target,coords,control=control,semantic=semantic is not None))
    if result['boundTarget']:
        result['version']=3
        result['actionableControls']=_local_nodes(ui,mask,actionable=True)
        if semantic is not None:
            anchor=_semantic_anchor(ui,result['boundTarget'],selected=semantic)
            if not anchor:return None
            result['version']=4
            result['semanticAnchor']=anchor
            result['actionableControls']=_local_nodes(ui,mask,actionable=True,bound_bounds=result['controlBounds'])
    elif semantic_target:
        result['version']=5
        result['semanticTarget']=semantic_target
        result['controlBounds']=semantic['bounds']
        mask=_region(target,coords,image.size,boxes,{'bounds':semantic['bounds']})
        result['actionableControls']=_local_nodes(ui,mask,actionable=True,bound_bounds=result['controlBounds'])
    if media:
        binding=media_hold_binding(ui,coords) if target=='hold' else None
        if not binding:return None
        result['version']=7
        result['mediaSurface']=binding[1]
        local=_region(target,coords,image.size)
        result['actionableControls']=_local_nodes(ui,local,actionable=True,bound_bounds=result['mediaSurface']['bounds'])
    if scroll is not None:
        result['scrollRegion']=dict(scroll)
        if 'gesture' in scroll:
            result['version']=6
            result['scrollBounds']=measured[0]['bounds']
            result['actionableControls']=_local_nodes(ui,mask,actionable=True,bound_bounds=result['scrollBounds'])
    return result


def _modal_anchor(ui,selected=None,expected=None):
    matches=[]
    for n in ui.get('nodes',()):
        if not n.get('label') or n.get('editable') or not n.get('bounds'):continue
        value=digest({k:n[k] for k in FLAGS if k in n})
        if selected is not None and n!=selected:continue
        if expected is not None and value!=expected:continue
        matches.append(value)
    return matches[0] if len(matches)==1 else None


def _modal_back_proof(ui,frame,boxes,semantic=None,expected=None):
    """A native Back is bound to the actual observed modal, not backdrop pixels."""
    image=_image(frame)
    if image is None:return None
    mapping=public_mapping(ui,list(image.size))
    if not mapping or not boxes:return None
    from PIL import Image,ImageDraw
    mask=Image.new('1',image.size,0);draw=ImageDraw.Draw(mask)
    for box in boxes:
        if not isinstance(box,dict) or not all(isinstance(box.get(k),(int,float)) and 0<=box[k]<=1 for k in ('x1','y1','x2','y2')):return None
        if box['x1']>=box['x2'] or box['y1']>=box['y2']:return None
        a=_pixels((round(box['x1']*1000),round(box['y1']*1000)),image.size)
        z=_pixels((round(box['x2']*1000),round(box['y2']*1000)),image.size)
        draw.rectangle((a[0],a[1],z[0],z[1]),fill=1)
    anchor=_modal_anchor(ui,selected=semantic,expected=expected) if semantic is not None or expected else None
    if (semantic is not None or expected) and not anchor:return None
    return dict(version=8,mapping=mapping,target='back',coordinates={},boxes=list(boxes),
                observedView=ui.get('view'),screenSHA256=hashlib.sha256(frame).hexdigest(),
                localControls=_local_nodes(ui,mask,actionable=True),localPixels=_local_pixels(image,mask),modalAnchor=anchor)


def create(ui,frame,target,data,boxes=(),control=None,scroll=None,semantic=None,media=False):
    if target=='back' and data=={}:return _modal_back_proof(ui,frame,boxes,semantic)
    if target not in TOUCH:return None
    return _proof(ui,frame,target,data,boxes,control,scroll,semantic,media)


def verify(proof,ui,frame,target,data):
    """Return non-disclosing before/current evidence, never authority to replay."""
    result=dict(status='rejected',selectedView=(proof or {}).get('observedView'),
                currentView=(ui or {}).get('view'),mapping=(proof or {}).get('mapping'))
    if isinstance(proof,dict) and proof.get('version')==8 and target=='back' and data=={} and proof.get('target')=='back':
        current=_modal_back_proof(ui,frame,proof.get('boxes',()),expected=proof.get('modalAnchor'))
        if not current:return dict(result,reason='Observed native modal no longer available')
        result.update(currentMapping=current['mapping'],selectedScreenSHA256=proof.get('screenSHA256'),
                      currentScreenSHA256=current['screenSHA256'],selectedTargetSHA256=proof.get('localPixels'),
                      currentTargetSHA256=current['localPixels'],selectedControlsSHA256=proof.get('localControls'),
                      currentControlsSHA256=current['localControls'])
        if current['mapping']!=proof.get('mapping'):return dict(result,reason='Android focused modal mapping changed')
        if current['localControls']!=proof.get('localControls'):return dict(result,reason='Android modal controls changed')
        if not proof.get('modalAnchor') and current['localPixels']!=proof.get('localPixels'):
            return dict(result,reason='Android observed modal label changed')
        return dict(result,status='verified',reason='Same actual focused modal and measured Back target')
    if not isinstance(proof,dict) or proof.get('version') not in (1,2,3,4,5,6,7) or target not in TOUCH or proof.get('target')!=target:
        return dict(result,reason='No valid local Android interaction proof')
    try:
        if proof.get('coordinates')!=_coords(target,data):
            return dict(result,reason='Android gesture coordinates changed')
        scroll=proof.get('scrollRegion')
        if scroll is not None:
            try: from . import scroll_regions
            except ImportError: import scroll_regions
            measured=scroll_regions.resolve(ui,scroll)
            if target!='swipe' or not measured or measured[1]!=proof['coordinates']:
                return dict(result,reason='Android measured scroll region or direction changed')
        current=_proof(ui,frame,target,data,proof.get('boxes',()),
                       {'bounds':proof['controlBounds']} if proof.get('controlBounds') else None,scroll,media=proof.get('version')==7)
    except (TypeError,ValueError,KeyError,OSError):
        current=None
    if current is None:
        return dict(result,reason='Current authenticated Android target image unavailable')
    result.update(currentMapping=current['mapping'],selectedScreenSHA256=proof.get('screenSHA256'),
                  currentScreenSHA256=current['screenSHA256'],selectedTargetSHA256=proof.get('localPixels'),
                  currentTargetSHA256=current['localPixels'],selectedControlsSHA256=proof.get('localControls'),
                  currentControlsSHA256=current['localControls'])
    if current['mapping']!=proof['mapping']:
        return dict(result,reason='Android focused surface or coordinate mapping changed')
    if proof.get('version')==7:
        if target!='hold' or current.get('mediaSurface')!=proof.get('mediaSurface') or current.get('actionableControls')!=proof.get('actionableControls'):
            return dict(result,reason='Android measured media surface or local actionable controls changed')
        return dict(result,status='verified',reason='Same focused native media canvas and deliberate hold target')
    if (proof.get('version') in (3,4) and proof.get('boundTarget')) or (proof.get('version')==5 and proof.get('semanticTarget')):
        # Moving text and other nonactionable media labels are not competing
        # native gesture recipients. Preserve the exact native target plus
        # all actionable overlaps on the same authenticated surface.
        image=_image(frame)
        mask=_region(target,proof['coordinates'],image.size,proof.get('boxes',()),
                     {'bounds':proof['controlBounds']} if proof.get('controlBounds') else None)
        if _local_nodes(ui,mask,actionable=True,bound_bounds=proof.get('controlBounds') if proof.get('version') in (4,5) else None)!=proof.get('actionableControls'):
            return dict(result,reason='Android gesture target or overlapping actionable controls changed')
    elif proof.get('version')==6 and scroll is not None:
        image=_image(frame)
        mask=_region(target,proof['coordinates'],image.size)
        if _local_nodes(ui,mask,actionable=True,bound_bounds=proof.get('scrollBounds'))!=proof.get('actionableControls'):
            return dict(result,reason='Android measured scroll overlapping actionable controls changed')
    elif current['localControls']!=proof.get('localControls'):
        return dict(result,reason='Android gesture target or overlapping controls changed')
    if proof.get('version')==5:
        if not proof.get('semanticTarget') or _semantic_target(ui,target,proof['coordinates'],expected=proof['semanticTarget'])!=proof['semanticTarget']:
            return dict(result,reason='Android measured native semantic target changed')
        return dict(result,status='verified',reason='Same focused surface and measured native semantic target')
    # A named, measured native control is authoritative for its own target.
    # Its actual state and overlapping controls must still match; changing
    # video pixels/JPEG ringing inside the bounds is not a different control.
    # No authority is manufactured for an unlabeled/canvas coordinate.
    bound=proof.get('boundTarget') if proof.get('version') in (2,3,4) else None
    if bound:
        current_bound=_bound_target(ui,target,proof['coordinates'],expected=bound,semantic=proof.get('version')==4)
        result.update(selectedBoundTargetSHA256=bound,currentBoundTargetSHA256=current_bound)
        if current_bound!=bound:
            return dict(result,reason='Android measured gesture target changed')
        if proof.get('version')==4 and (not proof.get('semanticAnchor') or _semantic_anchor(ui,bound,expected=proof['semanticAnchor'])!=proof['semanticAnchor']):
            return dict(result,reason='Android native target semantic child changed')
        return dict(result,status='verified',reason='Same focused surface and measured actionable target')
    # A bound native scroll region, direction and geometry were resolved
    # again above, and the focused mapping and overlapping local controls
    # still match. Animation within that region is not a changed gesture
    # target. Keep the pixel digests as observation evidence, and retain
    # exact pixel proof for all unbound coordinates/gestures.
    if scroll is not None and proof.get('version') in (2,6):
        result['scrollRegion']=dict(scroll)
        return dict(result,status='verified',reason='Same focused surface and measured scroll region')
    if current['localPixels']!=proof.get('localPixels'):
        return dict(result,reason='Android gesture target pixels changed; reobserve')
    return dict(result,status='verified',reason='Same focused surface and local gesture evidence')

def audit(proof):
    if not proof:return None
    result={k:proof.get(k) for k in ('observedView','screenSHA256','mapping','target','coordinates','localControls','localPixels','boundTarget')}
    if proof.get('scrollRegion'):result['scrollRegion']=proof['scrollRegion']
    return result


def summary(value):
    """Compact decision context; keep full digests in the durable receipt."""
    if not isinstance(value,dict):return None
    if "dispatch" in value or "native" in value:
        return {k:summary(v) for k,v in value.items() if k in ("dispatch","native") and v}
    return dict(status=value.get("status"),reason=value.get("reason"),
                viewChanged=bool(value.get("selectedView") and value.get("currentView") and value["selectedView"]!=value["currentView"]),
                mappingChanged=bool(value.get("mapping") and value.get("currentMapping") and value["mapping"]!=value["currentMapping"]))
