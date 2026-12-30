"""Fit observed model images to SenseNova's actual pinned asset contract.

Runtime 6320962c, sensenova-decision-infer.cpp:308-311, requires both
dimensions <=1568. Never change the original capture or native controls.
"""
import base64,hashlib,io,struct
MAX_ASSET_EDGE=1568

def dimensions(raw):
    if raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw)>=24 and raw[12:16]==b'IHDR':
        w,h=struct.unpack_from('>II',raw,16)
    elif raw.startswith(b"\xff\xd8"):
        i=2;w=h=0
        while i+3<len(raw):
            if raw[i]!=255:break
            while i<len(raw) and raw[i]==255:i+=1
            if i>=len(raw):break
            marker=raw[i];i+=1
            if marker in (0x01,0xD8,0xD9) or 0xD0<=marker<=0xD7:continue
            if marker==0xDA or i+2>len(raw):break
            n=struct.unpack_from('>H',raw,i)[0]
            if n<2 or i+n>len(raw):break
            if marker in (0xC0,0xC1,0xC2,0xC3,0xC5,0xC6,0xC7,0xC9,0xCA,0xCB,0xCD,0xCE,0xCF) and n>=7:
                h,w=struct.unpack_from('>HH',raw,i+3);break
            i+=n
    else:raise ValueError('Expected an observed PNG or JPEG image')
    if min(w,h)<=0:raise ValueError('Expected positive observed image dimensions')
    return w,h

def fit_bytes(raw, fmt=None):
    source=bytes(raw)
    actual='png' if source.startswith(b"\x89PNG\r\n\x1a\n") else 'jpeg' if source.startswith(b"\xff\xd8") else None
    if actual is None or (fmt is not None and ('jpeg' if fmt=='jpg' else fmt)!=actual):
        raise ValueError('Expected matching observed PNG or JPEG bytes')
    size=dimensions(source);model=source
    if max(size)>MAX_ASSET_EDGE:
        # No crop, padding or rotation. Normalized coordinates still address
        # the original full surface; within-limit bytes are untouched.
        from PIL import Image
        with Image.open(io.BytesIO(source)) as im:
            if im.size!=size:raise ValueError('Observed image header does not match decoded dimensions')
            im.thumbnail((MAX_ASSET_EDGE,MAX_ASSET_EDGE),Image.Resampling.LANCZOS)
            out=io.BytesIO()
            if actual=='jpeg':im.convert('RGB').save(out,format='JPEG',quality=95,subsampling=0)
            else:im.save(out,format='PNG')
        model=out.getvalue()
    model_size=dimensions(model) if model!=source else size
    if max(model_size)>MAX_ASSET_EDGE:raise ValueError('Image exceeds native observed asset limit after fitting')
    asset=dict(type='image',format=actual,data_base64=base64.b64encode(model).decode('ascii'))
    geometry=dict(sourceSize=list(size),modelSize=list(model_size),sourceSHA256=hashlib.sha256(source).hexdigest(),
                  modelSHA256=hashlib.sha256(model).hexdigest(),resized=model_size!=size,
                  meaning='Full-frame aspect-preserving model image; normalized x/y address the original observed surface.')
    return asset,geometry

def observed_asset(value):
    if isinstance(value,(bytes,bytearray)):return fit_bytes(value)
    if isinstance(value,str):
        header,sep,data=value.partition(',')
        formats={'data:image/png;base64':'png','data:image/jpeg;base64':'jpeg','data:image/jpg;base64':'jpeg'}
        if sep and header in formats:return fit_bytes(base64.b64decode(data,validate=True),formats[header])
    raise ValueError('Expected observed image bytes or an image data URL')

def attach_geometry(state,name,geometry,source=None):
    # Add metadata only for resized assets. The actual original frame remains
    # paired by existing capture custody; no extra image reference is emitted.
    if not geometry.get('resized'):return
    record=dict(geometry)
    for key in ('capturedAt','observedAt','frameSequence','view','bridgeInstance','sourceId','bodyFrame','stateHash','sequence','bodyClock','revision'):
        if isinstance((source or {}).get(key),(int,float,str)):record[key]=source[key]
    state['observedViewGeometry']={**(state.get('observedViewGeometry') or {}),name:record}

def pair_geometry(payload,name,source):
    state=payload.get('state') or {}
    record=(state.get('observedViewGeometry') or {}).get(name)
    if record:attach_geometry(state,name,record,source)

def attach_pinned_geometry(payload,key,geometry,source=None):
    state=payload.get('state')
    if not isinstance(state,dict):return
    for name,value in (state.get('observedViews') or {}).items():
        if value==key:attach_geometry(state,name,geometry,source)

class ProviderInputRejected(RuntimeError):
    """An authenticated native input-rejection receipt, not a model answer."""
    def __init__(self,request_id=None,shape=None):
        self.request_id=request_id
        sizes=[r.get('dimensions') for r in (shape or {}).get('assets',[]) if isinstance(r,dict)]
        oversized=[s for s in sizes if isinstance(s,list) and len(s)==2 and
                   all(type(v) is int for v in s) and max(s)>MAX_ASSET_EDGE]
        detail=('; image '+', '.join(str(w)+'×'+str(h) for w,h in oversized)+
                ' exceeds native '+str(MAX_ASSET_EDGE)+' px edge limit') if oversized else ''
        super().__init__('SenseNova rejected request input before returning a decision (invalid_input'+detail+'). No action executed.')
