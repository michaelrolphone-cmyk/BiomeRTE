"""Owner-created 3D view captures. RGB, metric depth and pose come from one evaluated camera."""
from pathlib import Path
import base64,io,json,math,re,time,struct,os,tempfile
import numpy as np
from PIL import Image
import camera_roll as roll
import capture_refinement
import capture_control as control

def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS owner_view_captures(id TEXT PRIMARY KEY, created REAL NOT NULL, request TEXT NOT NULL, status TEXT NOT NULL, error TEXT DEFAULT '')")
    capture_refinement.init_retained(db)

def valid_id(value):
    if not isinstance(value,str) or not re.fullmatch("[a-f0-9]{32}",value):raise ValueError("Invalid capture identity")
    return value

def status(db,key):
    row=db.execute("SELECT status,error,created,request FROM owner_view_captures WHERE id=?",(valid_id(key),)).fetchone()
    if not row:return None
    item=roll.items(db,key) if row[0]=='ready' else None
    request=json.loads(row[3])
    receipt=dict(id=key,status=row[0],error=row[1],admittedAt=row[2])
    if request.get('sourceId'):
        receipt.update({k:request[k] for k in ('sourceId','sourceClock','lens','width','height','view','requestedAt') if k in request})
        source=capture_refinement.retained(db,request['sourceId'])
        if source and source['clock']==request['sourceClock']:
            receipt.update(sourceDigest=source['digest'],sourceCapturedAt=source['capturedAt'])
    if row[0]=='ready':
        receipt['renderQueued']=bool(item and not item.get('rawOnly') and item['status'] in ('queued','rendering','ready'))
    return receipt


def _check_matrix(view,width,height):
    matrix=view.get('matrix')
    values=[*matrix,view.get('fov'),view.get('near'),view.get('far'),view.get('aspect')] if isinstance(matrix,list) else []
    if (len(values)!=20 or not all(map(capture_refinement._number,values)) or
            not (0<view['fov']<180 and 0<view['near']<view['far']) or
            not math.isclose(view['aspect'],width/height,rel_tol=1e-12)):
        raise ValueError('Invalid camera matrix')


def displayed_camera(display,lens):
    """Validate the renderer camera paired with this exact JPEG, before echoing it."""
    if not isinstance(display,dict) or display.get('lens')!=lens:
        raise ValueError('Displayed lens differs from observer')
    w,h,view=display.get('width'),display.get('height'),display.get('view')
    if (any(type(x)!=int or x<1 for x in (w,h)) or not isinstance(view,dict)
            or set(view)!={'matrix','near','far','fov','focus','aspect'}
            or not capture_refinement._number(view.get('focus')) or view['focus']<=0):
        raise ValueError('Invalid displayed camera')
    _check_matrix(view,w,h)
    return dict(width=w,height=h,lens=lens,view=view)


def request(db,spec,*,retained_required=False):
    key=valid_id(spec.get("id"));lens=spec.get("lens")
    if lens not in ("room","follow","eyes","phone"):raise ValueError("Invalid camera")
    width,height=spec.get("width"),spec.get("height")
    if any(type(x)!=int or x<1 for x in (width,height)):raise ValueError("Invalid capture dimensions")
    view=spec.get("view")
    if not isinstance(view,dict):raise ValueError("Camera framing is missing")
    matrix=view.get("matrix")
    if matrix is not None:
        _check_matrix(view,width,height)
    else:
        for k in ("yaw","pitch","zoom","aspect","panX","panY"):
            v=view.get(k,0)
            if type(v) not in (int,float) or not math.isfinite(v):raise ValueError("Invalid camera framing")
        if view.get("zoom",0)<=0 or view.get("aspect",0)<=0:raise ValueError("Invalid camera framing")
    obj=dict(id=key,lens=lens,width=width,height=height,view=view)
    if 'requestedAt' in spec:
        if not capture_refinement._number(spec['requestedAt']):raise ValueError('Invalid shutter time')
        obj['requestedAt']=spec['requestedAt']
    source=None
    if retained_required or 'sourceId' in spec:
        obj['sourceId']=spec.get('sourceId');obj['sourceClock']=spec.get('sourceClock')
        source=capture_refinement.retained(db,obj['sourceId'])
        if source and (not capture_refinement._number(obj['sourceClock']) or source['clock']!=obj['sourceClock'] or not isinstance(matrix,list)
                       or type(view.get('focus')) not in (int,float) or not math.isfinite(view['focus']) or view['focus']<=0):
            source=None
    encoded=json.dumps(obj,separators=(",",":"),allow_nan=False)
    old=db.execute("SELECT request FROM owner_view_captures WHERE id=?",(key,)).fetchone()
    if old:
        if old[0]!=encoded:raise ValueError("Capture receipt conflict")
        return status(db,key)
    unavailable=(retained_required or 'sourceId' in spec) and source is None
    state='failed' if unavailable else 'queued'
    error='Accepted source unavailable at this shutter. Retake the requested view when its source is available.' if unavailable else ''
    db.execute("INSERT INTO owner_view_captures(id,created,request,status,error) VALUES(?,?,?,?,?)",(key,time.time(),encoded,state,error))
    if source:db.execute('INSERT INTO owner_capture_source_refs VALUES(?,?)',(key,source['id']))
    return status(db,key)

def pending(db):
    row=db.execute("SELECT request FROM owner_view_captures WHERE status='queued' AND json_extract(request,'$.sourceId') IS NULL ORDER BY created,rowid LIMIT 1").fetchone()
    return json.loads(row[0]) if row else None

def packet_path(data,key):
    return roll.gallery(data)/".view-scenes"/(valid_id(key)+".bin")

def save_packet(world,data,key,blob):
    key=valid_id(key)
    if len(blob)<5:raise ValueError("Incomplete scene packet")
    size=struct.unpack_from("<I",blob)[0]
    if size<=0 or size+4>len(blob):raise ValueError("Incomplete scene header")
    meta=json.loads(blob[4:4+size]);cam=meta.get("camera",{})
    if meta.get("index")!=0 or not meta.get("meshes") or not meta.get("pose") or len(cam.get("matrix",[]))!=16:raise ValueError("Missing exact scene geometry")
    with world.lock:
        row=world.db.execute("SELECT request,status FROM owner_view_captures WHERE id=?",(key,)).fetchone()
        if not row or row["status"]!="queued":raise ValueError("Capture request is not pending")
        if cam.get("lens")!=json.loads(row["request"])["lens"]:raise ValueError("Capture camera differs from request")
    path=packet_path(data,key);path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as out:out.write(blob)
        os.replace(tmp,path)
    finally:Path(tmp).unlink(missing_ok=True)
    return {"id":key,"bytes":len(blob)}

def accept(world,data,spec):
    key=valid_id(spec.get("id"))
    with world.lock:
        row=world.db.execute("SELECT request,status,created FROM owner_view_captures WHERE id=?",(key,)).fetchone()
        if not row:raise ValueError("Unknown capture request")
        if row["status"]!="queued":return status(world.db,key)
        if spec.get("error"):
            with world.db:world.db.execute("UPDATE owner_view_captures SET status='failed',error=? WHERE id=?",(str(spec["error"]),key))
            return status(world.db,key)
        requested=json.loads(row["request"])
    # Decode and validate independently of the live world lock.
    jpeg=base64.b64decode(spec["jpeg"],validate=True);packed=base64.b64decode(spec["depth"],validate=True)
    width,height=requested["width"],requested["height"]
    with Image.open(io.BytesIO(jpeg)) as im:
        if im.format!="JPEG" or im.size!=(width,height):raise ValueError("RGB capture dimensions differ from request")
        im.verify()
    with Image.open(io.BytesIO(packed)) as im:
        if im.size!=(width,height):raise ValueError("Depth capture dimensions differ from RGB")
        rgb=np.asarray(im.convert("RGB"),dtype=np.uint16)
    depth=(rgb[:,:,0]*256+rgb[:,:,1]).astype(np.float32)/1000
    doc=spec["geometry"]
    if not isinstance(doc,dict) or not isinstance(doc.get("pose"),dict) or not doc["pose"]:raise ValueError("Missing actual projected geometry")
    doc=dict(doc,index=0)
    root=roll.gallery(data);root.mkdir(parents=True,exist_ok=True)
    folder=root/".view-capture-work"/key;folder.mkdir(parents=True,exist_ok=True)
    control.write_frame(folder,0,doc,depth,width,height)
    packet=packet_path(data,key);queued=packet.is_file() and not spec.get("renderError")
    physical=None
    if spec.get('physical') and not spec.get('renderError'):
        with world.lock:
            physical=capture_refinement.manifest(world.db,key,row['created'],dict(
                kind='photo',frames=1,lens=requested['lens'],state=doc,captureCamera=doc['camera'],
                portraitDigest=spec.get('portraitDigest')))
        if physical['status']!='queued':raise ValueError(physical['reason'])
        queued=True
    if queued and not physical:
        with packet.open("rb") as f:
            meta=json.loads(f.read(struct.unpack("<I",f.read(4))[0]))
        camera=meta["camera"]
        if any(camera.get(k)!=doc["camera"].get(k) for k in ("matrix","fov","near","far","lens")) or meta["pose"]!=doc["pose"]:raise ValueError("Raw and ray-trace geometry do not match")
    plan=dict(kind="photo",lens=requested["lens"],frames=1,fps=24,width=width,height=height,variant="view-capture",rawOnly=not queued,controlData=control.VERSION,depthSource="actual view depth buffer",captureCamera=doc["camera"])
    if physical:
        plan.update(capturePhysical=physical,portraitDigest=spec.get('portraitDigest'),
                    models=(world.capture_metadata().get('models',[]) if hasattr(world,'capture_metadata') else []),
                    state=dict(spec.get('state',{}),clock=doc['clock']))
    elif queued:plan['ownerViewPacket']=key
    elif spec.get('renderError') and spec.get('physical') is False:
        plan['physicalStatus']='unresolved'
    if queued:plan.update(renderProfile="v2",subjectLightScale=roll.SUBJECT_LIGHT_SCALE,hairOpticsProfile=roll.HAIR_OPTICS_PROFILE,samples=32,state=plan.get("state",spec.get("state",{})),depthSource="Cycles first-hit distance; raw control data retained separately")
    control.bundle(folder,plan,folder/"controls.zip")
    (folder/"master.jpg").write_bytes(jpeg)
    with Image.open(io.BytesIO(jpeg)) as im:
        im.thumbnail((480,854));im.convert("RGB").save(folder/"poster.jpg",quality=90)
    with world.lock,world.db:
        current=status(world.db,key)
        if current["status"]!="queued":return current
        (folder/"controls.zip").replace(root/(key+(".raw.controls.zip" if queued else ".controls.zip")))
        if not queued:(folder/"master.jpg").replace(root/(key+".jpg"))
        (folder/"poster.jpg").replace(root/(key+".poster.jpg"))
        world.db.execute("INSERT INTO photos(id,image,source) VALUES(?,?,?)",(key,jpeg,"owner-view"))
        if queued:roll.enqueue(world.db,key,row["created"],plan)
        else:world.db.execute("INSERT INTO renders(id,created,recipe,status,completed) VALUES(?,?,?,?,?)",(key,row["created"],json.dumps(plan,allow_nan=False),'ready',1))
        world.db.execute("UPDATE owner_view_captures SET status='ready',error=? WHERE id=?",(str(spec.get('renderError') or ''),key))
    import shutil
    shutil.rmtree(folder,ignore_errors=True)
    return status(world.db,key)

def reconcile_unbound(world,data):
    """Old requests without a retained scene cannot become new shutter
    receipts. Preserve identities and any exact already stored source."""
    with world.lock,world.db:
        for row in world.db.execute("SELECT id,request FROM owner_view_captures WHERE status='queued' ORDER BY created,rowid").fetchall():
            key=row['id'];request=json.loads(row['request'])
            if request.get('sourceId'):continue
            if world.db.execute('SELECT 1 FROM capture_boundaries WHERE request=?',(key,)).fetchone():continue
            if world.db.execute('SELECT 1 FROM capture_uploads WHERE request=?',(key,)).fetchone():continue
            if packet_path(data,key).is_file():continue
            world.db.execute("UPDATE owner_view_captures SET status='failed',error=? WHERE id=? AND status='queued'",
                ('Original shutter source was not retained. Request preserved; retake the desired view.',key))


def pending_source(db):
    row=db.execute("""SELECT id FROM owner_view_captures WHERE status='queued'
        AND (json_extract(request,'$.sourceId') IS NOT NULL OR id IN (SELECT request FROM capture_boundaries))
        ORDER BY created,rowid LIMIT 1""").fetchone()
    return row[0] if row else None


def prepare_source(world,data,key,stop):
    """Independent private studio raw replay. The physical worker may be
    stopped, progressing or blocked; no current world pose enters this job."""
    import video_transform
    import shutil
    with world.lock:
        row=world.db.execute('SELECT request,status,created FROM owner_view_captures WHERE id=?',(valid_id(key),)).fetchone()
        if not row or row['status']!='queued':return False
        request=json.loads(row['request'])
        source=capture_refinement.retained(world.db,request.get('sourceId'))
        old=world.db.execute('SELECT receipt FROM capture_boundaries WHERE request=? AND frame=0',(key,)).fetchone()
    try:
        if source:
            receipt=capture_refinement.bind_retained(world,data,request,source)
        elif old:
            receipt=json.loads(old[0])
        else:raise ValueError('Original accepted source unavailable')
        doc=json.loads(capture_refinement.read_snapshot(data,receipt['digest']))
        if doc['requestId']!=key or doc['state']['clock']!=receipt['clock'] or doc['camera']['lens']!=request['lens']:
            raise ValueError('Frozen shutter identity changed')
        plan=dict(kind='photo',variant='view-capture',frames=1,fps=24,
                  lens=request['lens'],width=request['width'],height=request['height'],
                  state=doc['state'],portraitDigest=receipt['portraitDigest'],models=[],
                  captureCamera=doc['camera'])
        with world.lock:
            plan['capturePhysical']=capture_refinement.manifest(world.db,key,row['created'],plan)
        if plan['capturePhysical']['status']!='queued':raise ValueError('Missing frozen source')
        folder=roll.gallery(data)/'.view-source-replay'/key;folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        video_transform.raw_frames(data,plan,folder,0,1,request['width'],request['height'],stop.is_set,
                                   guides=True,preserve_owner_raster=True)
        packet=json.loads((folder/'owner-raster.json').read_bytes())
        camera=packet['geometry']['camera']
        if any(camera.get(k)!=doc['camera'].get(k) for k in ('matrix','fov','near','far','focus','lens')):
            raise ValueError('Offline view camera differs from frozen request')
        if stop.is_set():return False
        packet['geometry']['clock']=receipt['clock']
        out=accept(world,data,dict(id=key,**packet,physical=True,
                    state=doc['state'],portraitDigest=receipt['portraitDigest']))
        shutil.rmtree(folder,ignore_errors=True)
        return out['status']=='ready'
    except Exception as error:
        if stop.is_set():return False
        with world.lock,world.db:
            world.db.execute("UPDATE owner_view_captures SET status='failed',error=? WHERE id=? AND status='queued'",
                ('Private accepted-scene replay failed; original request and source preserved. '+type(error).__name__,key))
        return False
