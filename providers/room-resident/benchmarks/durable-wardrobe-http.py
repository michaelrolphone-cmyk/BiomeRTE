import contextlib,json,os,pathlib,shutil,subprocess,tempfile,threading,time,sqlite3,copy
from types import SimpleNamespace
from server import Server
from textile_session_service import TextileSessions
from textile_cpu_local import CATALOG
from unittest.mock import patch
import world
ROOT=pathlib.Path(__file__).resolve().parents[1]
states=json.loads(pathlib.Path(os.environ['STATE_PATH']).read_text());s=states[-1]
# Actual sampled root/pose from enrolled fixture; no live state writes.
saved=json.loads(pathlib.Path(os.environ['ACTUAL_STATE_PATH']).read_text())
class World:
    lock=threading.RLock()
    def __init__(self,db):
        self.db=sqlite3.connect(db,check_same_thread=False);self.db.execute('create table state(id int primary key,data text)')
        self.s=copy.deepcopy(saved);a=self.s['activity'];self.s['physicalEpoch']=s['physicalEpoch'];self.s['roomRevision']=s['roomRevision']
        a['physicalFrame']=dict(id=s['actionId'],clock=s['clock'],elapsed=s['physicalElapsed'],pose=s['physicalRecoveryPose'])
        self.persist()
    def persist(self):
        self.db.execute('insert or replace into state values(1,?)',(json.dumps(self.s),))
    def snapshot(self,now):
        return dict(roomRevision=s['roomRevision'],physicalEpoch=s['physicalEpoch'],actionId=s['actionId'],physicalElapsed=4.226211219516283)
with tempfile.TemporaryDirectory() as td:
    data=pathlib.Path(td);shutil.copytree(os.environ['CATALOG_PATH'],data/CATALOG)
    manager=TextileSessions(data,ROOT);w=World(data/'checkpoint.sqlite')
    service=SimpleNamespace(data=data,world=w,portrait=os.environ['FIXTURE_PORTRAIT'],keys={'renderer':'neutral-local-fixture','owner':'neutral-owner','coach':'neutral-coach'},textile_sessions=manager,renderer_progress=SimpleNamespace(request=contextlib.nullcontext))
    try:
        with patch('world.sample',side_effect=lambda ss,at:s):
            with Server(service,0) as server:
                t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
                try:
                    result=subprocess.run(['node','benchmarks/durable-wardrobe-http.mjs'],cwd=ROOT,env=dict(os.environ,LOCAL_PHYSICAL_FIXTURE=f'http://127.0.0.1:{server.server_port}/api/textile-local-physical'))
                    if result.returncode==0:
                        row=w.db.execute('select marker,length(payload) from wardrobe_physical_checkpoint').fetchone()
                        print(json.dumps({'persistedBytes':row[1],'digest':json.loads(row[0])['sha256'],'dbBytes':(data/'checkpoint.sqlite').stat().st_size}))
                        w.db.commit()
                        from wardrobe_checkpoint import read
                        with sqlite3.connect(data/'checkpoint.sqlite') as reopened:
                            ww=SimpleNamespace(s=copy.deepcopy(w.s),db=reopened);ww.s['physicalEpoch']='fresh-neutral-reopen'
                            restored=read(ww,service.portrait);assert restored and restored['sha256']==json.loads(row[0])['sha256']
                            ww.s['wardrobeFitScales']={'changed':1.1};assert read(ww,service.portrait) is None
                            print('Fresh SQLite connection read exact accepted payload; stale fit refused')
                    print(json.dumps(manager.physical.latest_by_domain));assert result.returncode==0
                finally:server.shutdown();t.join()
    finally:manager.close();w.db.close()
