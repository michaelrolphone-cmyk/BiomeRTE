"""Actual local Server HTTP renderer route and native binary with advancing wall time."""
import argparse,contextlib,json,os,pathlib,shutil,subprocess,tempfile,threading,time
from types import SimpleNamespace
import physical_state
from server import Server
from textile_session_service import TextileSessions
from textile_cpu_local import CATALOG
ROOT=pathlib.Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser();p.add_argument('--catalog',type=pathlib.Path,required=True);args=p.parse_args()
class World:
    lock=threading.RLock()
    def __init__(self):
        self.s=dict(activity=dict(id='actual-neutral-step',duration=60.,start=time.time()-1.,physicalOrigin={'x':0},physicalFrame={'elapsed':.05}))
    def snapshot(self,now):
        return dict(roomRevision='neutral-room',physicalEpoch='neutral-epoch',actionId=self.s['activity']['id'],physicalElapsed=physical_state.elapsed(self.s['activity'],now))
with tempfile.TemporaryDirectory() as td:
    data=pathlib.Path(td);shutil.copytree(args.catalog,data/CATALOG)
    manager=TextileSessions(data,ROOT);w=World();elapsed=.1;receipts=[]
    physical=manager.physical;original=physical.call
    def call(q,valid):
        before=w.snapshot(time.time())['physicalElapsed']
        result=original(q,valid)
        receipts.append(dict(kind=q['kind'],requested=q.get('owner',{}).get('physicalElapsed'),currentBefore=before,
          currentAfter=w.snapshot(time.time())['physicalElapsed'],mode=result['mode'],accepted=result.get('accepted'),numerical=(result.get('receipt') or {}).get('localNumerical'),timing=(physical.latest or {}).get('timing')))
        return result
    physical.call=call
    # Real exact native proposal first; force owner replacement before
    # its provisional response can be returned to the renderer.
    context=physical.domains['wardrobe'];real_opener=context.opener;retired=[]
    def opener(a,f):
        session=real_opener(a,f)
        if not retired:
            ch=session.channel;retired.append(ch);orig=ch.call
            def candidate(q):
                result=orig(q)
                if q.get('kind')=='propose':
                    with w.lock:w.s['activity']['id']='actual-next-step'
                    deadline=time.monotonic()+5
                    while ch.proc.poll() is None and time.monotonic()<deadline:time.sleep(.015)
                return result
            ch.call=candidate
        return session
    context.opener=opener
    svc=SimpleNamespace(data=data,world=w,keys={'renderer':'neutral-local-fixture','owner':'neutral-owner','coach':'neutral-coach'},textile_sessions=manager,renderer_progress=SimpleNamespace(request=contextlib.nullcontext))
    try:
        with Server(svc,0) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                env=dict(os.environ,LOCAL_PHYSICAL_FIXTURE=f'http://127.0.0.1:{server.server_port}/api/textile-local-physical',LOCAL_PHYSICAL_ELAPSED=str(elapsed))
                r=subprocess.run(['node','benchmarks/device-local-browser-superseded.mjs'],cwd=ROOT,env=env,capture_output=True,text=True,timeout=180)
                if r.returncode:raise RuntimeError(r.stderr+'\n'+json.dumps(receipts))
                result=json.loads(r.stdout)
            finally:server.shutdown();thread.join()
    finally:manager.close()
    assert len(retired)==1 and retired[0].proc.poll() is not None and retired[0].device.poll() is not None
    proposed=[x for x in receipts if x['kind']=='local-physical-propose']
    finished=[x for x in receipts if x['kind']=='local-physical-finish']
    assert [x['mode'] for x in proposed]==['superseded','local-physical-candidate'],receipts
    assert len(finished)==1 and finished[0]['accepted'],receipts
    assert result['geometryError']==result['historyError']==result['previousError']==0
    print(json.dumps(dict(result=result,receipts=receipts,retiredNativeAndNode=True),indent=2))
