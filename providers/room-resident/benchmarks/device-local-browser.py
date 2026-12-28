"""Actual local data plane + renderer-side async validation on Apple M2.
All fixtures are neutral, no resident data or catalog mutation."""
import argparse,contextlib,http.server,json,os,pathlib,subprocess,tempfile,threading
from textile_local_service import LocalPhysicalSessions
from textile_session import Coordinator,Channel
import metal_shell_source
ROOT=pathlib.Path(__file__).resolve().parents[1];os.chdir(ROOT)
p=argparse.ArgumentParser(description=__doc__);p.add_argument("--enrolled",action="store_true");p.add_argument("--occupancy",action="store_true");p.add_argument("--room",action="store_true");a=p.parse_args()
expected=dict(roomRevision="neutral-room",physicalEpoch="neutral-epoch",actionId="actual-neutral-step")
if a.enrolled:
    saved=json.loads(pathlib.Path(os.environ["STATE_PATH"]).read_text());expected={k:saved[k] for k in ("roomRevision","physicalEpoch","actionId","physicalElapsed") if k in saved and saved[k] is not None}
with tempfile.TemporaryDirectory() as td:
 d=pathlib.Path(td);binary=d/'worker'
 (d/'metal_shell_source_blob.hpp').write_text('static constexpr const char* biomeMetalSource=R"METAL('+metal_shell_source.source()+')METAL";\n')
 subprocess.run(['c++','-O2','-std=c++17','-ffp-contract=off','-fobjc-arc','-framework','Foundation','-framework','Metal','-I',str(d),'native/textile_gpu/solver_metal.mm','-o',str(binary)],check=True)
 histories=[];helpers=[]
 class Local(Channel):
     def __init__(self):
         self.worker=subprocess.Popen([binary],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
         helpers.append(self.worker);fds=(self.worker.stdout.fileno(),self.worker.stdin.fileno())
         env=dict(TEXTILE_PHYSICAL_LOCAL='1',TEXTILE_GPU_DEVICE='metal',TEXTILE_GPU_POLICY='benchmark',TEXTILE_GPU_PROTOCOL='variational-v2',TEXTILE_GPU_READ_FD=str(fds[0]),TEXTILE_GPU_WRITE_FD=str(fds[1]))
         super().__init__(['node',str(ROOT/'textile_session_worker.mjs')],memory_bytes=512<<20,timeout=None if a.enrolled else 120,pass_fds=fds,device_env=env)
         self.worker.stdin.close();self.worker.stdout.close()
     def close(self):
         super().close()
         if self.worker.poll() is None:self.worker.kill()
         self.worker.wait()
 def opener(asset,frame):
     return Coordinator(asset,'neutral-local-callback',lambda epoch:Local(),body_frame=frame,checkpoint_frames=1)
 service=LocalPhysicalSessions(opener,memory_bytes=512<<20)
 class Handler(http.server.BaseHTTPRequestHandler):
     def do_POST(self):
         assert self.headers.get('Authorization')=='Bearer neutral-local-fixture'
         from server import Handler as RoomHandler
         self.body=lambda n:RoomHandler.body(self,n)
         q=RoomHandler.data(self,service.payload_limit(),renderer_gzip=True)
         result=service.call(q,lambda v:all(v['owner'].get(k)==value for k,value in expected.items()))
         histories.append(dict(kind=q['kind'],mode=result.get('mode'),accepted=result.get('accepted'),reason=result.get('reason'),bytes=int(self.headers['Content-Length'])))
         b=json.dumps(result,separators=(',',':')).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
     def log_message(self,*args):pass
 server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
 t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
 try:
     env=dict(os.environ,LOCAL_PHYSICAL_FIXTURE=f'http://127.0.0.1:{server.server_port}/')
     r=subprocess.run(['node','benchmarks/device-local-enrolled.mjs' if a.enrolled else 'benchmarks/device-local-occupancy.mjs' if a.occupancy else 'benchmarks/device-local-room.mjs' if a.room else 'benchmarks/device-local-browser.mjs'],env=env,capture_output=True,text=True,timeout=1800 if a.enrolled else 180)
     if r.returncode:raise RuntimeError(r.stderr+json.dumps(histories))
     result=[json.loads(l) for l in r.stdout.splitlines()] if a.enrolled else json.loads(r.stdout)
     assert sum(x['accepted'] is True for x in histories)>0
     if not a.enrolled and not a.room:assert sum(x['accepted'] is False for x in histories)==1
 finally:
     service.close();server.shutdown();server.server_close()
 print(json.dumps({'result':result,'service':histories,'helpersRetired':all(w.poll() is not None for w in helpers)},indent=2))
