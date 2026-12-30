import os,sys,json,hashlib,time,signal,tempfile,threading,sqlite3,uuid,struct,urllib.request,urllib.error,urllib.parse,subprocess,re
from pathlib import Path
from types import SimpleNamespace
import argparse
ap=argparse.ArgumentParser(description='Private sequential enrolled host continuation qualification; no live capture or deployment')
ap.add_argument('--provider',type=Path,required=True)
ap.add_argument('--origin',type=Path,required=True)
ap.add_argument('--origin-sha',required=True)
ap.add_argument('--source-sha',required=True)
ap.add_argument('--side',required=True)
ap.add_argument('--model-root',type=Path,required=True)
ap.add_argument('--catalog',type=Path,required=True)
ap.add_argument('--preflight',action='store_true')
args=ap.parse_args()
p=args.provider.resolve();sys.path.insert(0,str(p))
info=dict(provider=str(p),work=str(p),sourceDigest=args.source_sha,side=args.side)
import execution_sources as sources,execution_host as host,execution_director as director
from execution_authority import ExecutionAuthority,Fenced
from execution_gateway import ViewGateway
import execution_source_custody as transfer,wardrobe_checkpoint as wc,capture_refinement,view_capture
from textile_cpu_local import available_memory,PortableCatalog,CATALOG
ORIGIN=args.origin
ORIGIN_SHA=args.origin_sha
def emit(**kw):print(json.dumps(kw,allow_nan=False,separators=(',',':')),flush=True)
def pid(label):
 r=subprocess.run(['/bin/launchctl','list',label],capture_output=True,text=True);m=re.search(r'"PID"\s*=\s*(\d+)',r.stdout);return int(m[1]) if m else None
def live_pids():return [pid(x) for x in ('org.biomerte.room.resident','org.biomerte.room-lan','org.biomerte.room-away','org.biomerte.room.phone.usb')]
def private_chrome():
 return [line.split(None,1)[0] for line in subprocess.check_output(['/bin/ps','-axo','pid=,comm=,args='],text=True).splitlines()
  if 'Google Chrome' in line.split(' --',1)[0] and '/room-local-' in line and '--user-data-dir=' in line and 'python' not in line.split(' --',1)[0].lower()]
def check_resources():
 if available_memory()<1024**3:raise RuntimeError('Private qualification stopped to preserve real live host memory')
 if live_pids()!=initial_pids:raise RuntimeError('Production services changed; private run no longer controlled')
def authority_boundary(a,ch,after):
 head=a.status()
 if head.get('clock',after)<=after:return None
 row=host.unpack(a.restore(ch.host_id,ch.epoch)['snapshot'])
 if (row['sequence']!=head['sequence'] or row['state']['clock']!=head['clock']
  or row['physical']['identity']['clock']!=head['clock']
  or row['source']!=info['sourceDigest'] or row['portrait']!=portrait):
  raise RuntimeError('Advanced authority snapshot has mixed identity')
 custody=row.get('wardrobeCustody')
 if (not custody or custody['marker']['frameClock']!=head['clock']
  or custody['marker']['physicalEpoch']!=row['state']['physicalEpoch']
  or custody['marker']['sha256']!=row['state']['_wardrobeCheckpoint']['sha256']):
  raise RuntimeError('Advanced replica lacks exact accepted BRP1 custody')
 return dict(head=head,row=row,custody=custody)
def camera(url,key,ch,viewer):
 addr=urllib.parse.urlsplit(url)
 endpoint=f'http://127.0.0.1:{addr.port}/api/observer'
 q=dict(viewer=viewer,lens='room',yaw=0.,pitch=0.,zoom=1.,aspect=.8,waitForFrame=True,frameEnvelope=True,exactPose=True,executionEpoch=ch.epoch,inputSequence=1)
 request=urllib.request.Request(endpoint,data=json.dumps(q).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
 with urllib.request.urlopen(request,timeout=8) as response:raw=response.read()
 length,n=struct.unpack('!II',raw[:8])
 if length+4!=len(raw) or not 2<=n<=length-4:raise RuntimeError('Owner frame envelope mismatch')
 meta=json.loads(raw[8:8+n]);pixels=raw[8+n:]
 if meta.get('waiting'):return None
 if not pixels.startswith(b'\xff\xd8') or not pixels.endswith(b'\xff\xd9') or not meta.get('captureSource'):raise RuntimeError('Owner pixels lack actual retained source')
 return meta,pixels
initial_pids=live_pids()
raw=ORIGIN.read_bytes();assert host.digest(raw)==ORIGIN_SHA
original=host.unpack(raw);portrait=original['portrait'];start=original['state']['clock']
assert original.get('retainedFixture') is True and original['physical']['format']=='room-physical/1'
assert info['side']==subprocess.check_output(['git','-C',info['work'],'rev-parse','HEAD'],text=True).strip()
assert not private_chrome()
model=next(f for f in args.model_root.rglob('portrait.gz') if host.digest(f.read_bytes())==portrait)
emit(preflight=True,livePIDs=initial_pids,availableBytes=available_memory(),originDigest=ORIGIN_SHA,
 sourceSide=info['side'],sourceDigest=info['sourceDigest'],originClock=start,quiltSequence=original['state']['quiltSurface']['seq'],
 originalPhysicalSource='private retained accepted native archive',productionOrigin=False)
if args.preflight:
 with sources.stage() as (root,files,source):
  assert source==info['sourceDigest'];PortableCatalog(p,args.catalog)
  emit(preflightSourceMatched=True,stagedFiles=len(files),portableCatalogMatched=True,privateChrome=private_chrome())
 sys.exit(0)
assert available_memory()>=4*1024**3
def alarm(signum,frame):raise TimeoutError('Bounded private end-to-end qualification deadline')
signal.signal(signal.SIGALRM,alarm);signal.alarm(300)
try:
 with tempfile.TemporaryDirectory(prefix='room-host-end-to-end-private-') as tmp,sources.stage() as (root,files,source):
  assert source==info['sourceDigest']
  bound=host.pack(dict(original,source=source));assert host.unpack(bound)['physical']==original['physical']
  emit(boundOriginDigest=host.digest(bound),physicalPayloadUnchanged=True,stagedFiles=len(files))
  cat=args.catalog;PortableCatalog(p,cat)
  with ExecutionAuthority(Path(tmp)/'authority.sqlite') as a:
   a.seed(bound,clock=start)
   d=director.Director(a,source,model=model,settings=None,files=files,root=root)
   began=time.monotonic()
   with d.run(retained_fixture=True,local_physical_catalog=cat,timeout=95,ttl=90) as ch:
    emit(firstRestoreReady=True,loaded=ch.loaded,elapsed=time.monotonic()-began)
    gateway=ViewGateway(a);gateway.bind(ch)
    viewer=uuid.uuid4().hex;owner=None;eye=None;advanced=None
    deadline=time.monotonic()+105;after=0;not_before=time.time()
    with gateway.listen() as url:
     while time.monotonic()<deadline:
      check_resources()
      if not owner:
       owner=camera(url,gateway.key,ch,viewer)
       if owner:
        meta,pixels=owner;shown=meta['captureSource'];pin=a.source(shown['id'])
        if not pin or pin['receipt']['digest']!=shown.get('sourceDigest'):raise RuntimeError('Actual owner frame source pin absent')
        emit(ownerFrame=True,source=shown['id'],sourceClock=shown['clock'],jpegBytes=len(pixels),
          sha256=host.digest(pixels),pinned=True,frameSequence=meta['frameSequence'],advanced=shown['clock']>start)
        if shown['clock']<=start:owner=None
      if not eye:
       try:eye=ch.eye(after=after,not_before=not_before,max_age=20)
       except Fenced:eye=None
       if eye:
        meta,pixels=eye;material=meta['material']
        # Emit exact fields before drawing a conclusion. A correctly source-
        # bound initial-clock eye is expected at the first restore boundary;
        # it is not an advancing observation and not an eye runtime failure.
        emit(eyeObservation=True,source=material.get('sourceId'),sourceDigest=material.get('sourceDigest'),
          bodyClock=meta.get('bodyClock'),sourceAge=time.time()-meta['capturedAt'],jpegBytes=len(pixels),
          sha256=host.digest(pixels),sequence=meta['sequence'],pending=meta['pending'],
          advanced=meta.get('bodyClock',start)>start)
        if not material.get('sourceId') or not material.get('sourceDigest'):
         raise RuntimeError('Actual eye lacks immutable source provenance')
        if meta['bodyClock']<=start:
         after=meta['sequence'];eye=None
      if not advanced:
       advanced=authority_boundary(a,ch,start)
       if advanced:
        m=advanced['custody']['marker'];emit(advancedReplica=True,sequence=advanced['head']['sequence'],
          clock=advanced['head']['clock'],wardrobeDigest=m['sha256'],patchEncoding=m.get('interactive',{}).get('patchEncoding'))
      if advanced:
       boundary=advanced['head']['clock']
       if owner and owner[0]['captureSource']['clock']<boundary:owner=None
       if eye and eye[0]['bodyClock']<boundary:after=eye[0]['sequence'];eye=None
      if owner and eye and advanced:break
      time.sleep(.25)
     if not (owner and eye and advanced):raise RuntimeError(f'Qualification missing: owner={bool(owner)} eye={bool(eye)} advancedReplica={bool(advanced)}')
     meta,_=owner;shown=meta['captureSource'];pin=a.source(shown['id']);rec=pin['receipt']
     package=ch.call('source',dict(id=rec['id'],digest=rec['digest'],clock=rec['clock']),timeout=60)
     archive=Path(tmp)/'archive';archive.mkdir(mode=0o700)
     db=sqlite3.connect(archive/'room.sqlite');db.row_factory=sqlite3.Row
     dest=SimpleNamespace(db=db,lock=threading.RLock())
     try:
      with db:view_capture.init(db);capture_refinement.init_retained(db)
      adopted=transfer.adopt_source(dest,archive,package,authorized=lambda value:value==rec and a.source(rec['id'])==pin,viewer=viewer)
      assert adopted==rec
      display=shown['display'];request=dict(id=uuid.uuid4().hex,lens=display['lens'],width=display['width'],height=display['height'],
          requestedAt=time.time(),view=display['view'],sourceId=rec['id'],sourceClock=rec['clock'])
      with db:
       shutter=view_capture.request(db,request,retained_required=True);same=view_capture.request(db,request,retained_required=True)
      assert shutter==same and shutter['status']=='queued'
      assert db.execute('SELECT source FROM owner_capture_source_refs WHERE request=?',(request['id'],)).fetchone()[0]==rec['id']
      emit(privateShutterCustody=True,source=rec['id'],sourceDigest=rec['digest'],sourceClock=rec['clock'],
           request=request['id'],queued=True,idempotent=True,privateOnly=True)
     finally:db.close()
    check_resources()
    drained=ch.drain(timeout=45)
    final=authority_boundary(a,ch,start)
    if not final or final['head']['sequence']!=drained['sequence'] or not drained['parked']:raise RuntimeError('Drain did not preserve latest exact checkpoint')
    final_head=final['head']
    emit(gracefulDrain=True,sequence=final_head['sequence'],clock=final_head['clock'],sha256=final_head['sha256'],
         marker=final['custody']['marker']['sha256'])
   if private_chrome():raise RuntimeError('First private renderer still active; do not start second')
   check_resources()
   if a.status()['active']:raise RuntimeError('First host authority not released')
   with d.run(retained_fixture=False,local_physical_catalog=cat,timeout=75,ttl=90) as second:
    if second.loaded['sha256']!=final_head['sha256'] or second.loaded['clock']!=final_head['clock']:
     raise RuntimeError('Second host loaded different original authority boundary')
    status=second.call('status')
    if not status['ready']:raise RuntimeError('Second host restore not verified')
    emit(secondHostExactRestore=True,loaded=second.loaded,epoch=second.epoch,ready=True)
    # The requested second host readback is verified; retire promptly rather
    # than execute unsolicited further material steps.
    second.done.set()
finally:
 signal.alarm(0)
 emit(cleanupPrivateChrome=private_chrome(),livePIDs=live_pids(),livePIDsUnchanged=live_pids()==initial_pids)
