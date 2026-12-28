import contextlib,copy,gzip,hashlib,base64,json,os,pathlib,sqlite3,tempfile,threading,time,urllib.request
from types import SimpleNamespace
from unittest.mock import patch
from server import Server
s=json.loads(pathlib.Path(os.environ['STATE_PATH']).read_text())[-1]
saved=json.loads(pathlib.Path(os.environ['ACTUAL_STATE_PATH']).read_text());portrait=os.environ['FIXTURE_PORTRAIT']
raw=pathlib.Path(os.environ['CHECKPOINT_PATH']).read_bytes();digest=hashlib.sha256(raw).hexdigest();compressed=gzip.compress(raw,compresslevel=1,mtime=0)
frame=dict(id=s['actionId'],epoch=s['physicalEpoch'],clock=s['clock'],elapsed=s['physicalElapsed'],pose=s['physicalRecoveryPose'])
ident=dict(revision=s['roomRevision'],actionId=s['actionId'],portraitDigest=portrait,outfit=s['outfit'],patternVersion=s['outfitPatternVersion'],fit=s.get('wardrobeFitScales'),root=[s[k] for k in ('x','z','yaw','posture')],quiltSeq=(s.get('quiltSurface') or {}).get('seq'),shopSeq=(s.get('textiles') or {}).get('seq'))
row=dict(identity=ident,frame=frame,blob=None,packed=base64.b64encode(compressed).decode(),sha256=digest)
packet=dict(revision=s['roomRevision'],physicalEpoch=s['physicalEpoch'],actionId=s['actionId'],wardrobeState=row)
class Lock:
    def __init__(self):self._lock=threading.RLock();self.rows=[]
    def __enter__(self):
        t=time.monotonic();self._lock.acquire();self.rows.append([t,time.monotonic(),None]);return self
    def __exit__(self,*exc):self.rows[-1][2]=time.monotonic();self._lock.release()
class W:
    def __init__(self,path):
        self.lock=Lock();self.db=sqlite3.connect(path,check_same_thread=False);self.db.execute('create table state(id int primary key,data text)')
        self.s=copy.deepcopy(saved);self.s['physicalEpoch']=s['physicalEpoch'];self.s['roomRevision']=s['roomRevision'];self.s['activity']['physicalFrame']={k:v for k,v in frame.items() if k!='epoch'};self.persist()
    def persist(self):self.db.execute('insert or replace into state values(1,?)',(json.dumps(self.s),))
with tempfile.TemporaryDirectory() as td:
    root=pathlib.Path(td);w=W(root/'checkpoint.sqlite')
    service=SimpleNamespace(data=root,world=w,portrait=portrait,keys={'renderer':'neutral-local-fixture','owner':'neutral-owner','coach':'neutral-coach'},renderer_progress=SimpleNamespace(request=contextlib.nullcontext))
    with patch('world.sample',side_effect=lambda ss,at:s):
      with Server(service,0) as server:
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        def put(payload):
            body=json.dumps(payload).encode();start=time.monotonic()
            req=urllib.request.Request(f'http://127.0.0.1:{server.server_port}/api/wardrobe-checkpoint',data=body,method='PUT',headers={'Authorization':'Bearer neutral-local-fixture','Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=120) as r:response=json.load(r)
            wait,locked,end=w.lock.rows[-1]
            return dict(response=response,roundTripMs=1000*(time.monotonic()-start),actualLockWaitMs=1000*(locked-wait),actualLockHoldMs=1000*(end-locked))
        try:
            first=put(packet);assert first['response']['accepted']
            stored=w.db.execute('select length(payload),marker from wardrobe_physical_checkpoint').fetchone();ref=copy.deepcopy(packet);ref['wardrobeState'].pop('packed')
            reference=put(ref);assert reference['response']['accepted'];after=w.db.execute('select length(payload),marker from wardrobe_physical_checkpoint').fetchone();assert stored==after
            print(json.dumps(dict(full=first,reference=reference,rawBytes=len(raw),packedBytes=len(compressed),identicalReference=stored==after)))
        finally:server.shutdown();t.join()
    w.db.close()
