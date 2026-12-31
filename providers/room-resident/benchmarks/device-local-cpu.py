"""Exercise the actual trusted Mac CPU catalog, service factory and renderer
HTTP payload/endpoint path in an isolated provider copy."""
import argparse,http.server,json,os,pathlib,shutil,subprocess,tempfile,threading
from textile_session_service import TextileSessions
from textile_cpu_local import CATALOG
from server import Handler as RoomHandler
ROOT=pathlib.Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(description=__doc__);p.add_argument("--catalog",type=pathlib.Path,required=True);p.add_argument("--enrolled",action="store_true");p.add_argument("--room-cross",action="store_true");p.add_argument("--horizon",action="store_true");a=p.parse_args()
expected=dict(roomRevision="neutral-room",physicalEpoch="neutral-epoch",actionId="actual-neutral-step")
if a.enrolled or a.horizon:
    saved=json.loads(pathlib.Path(os.environ["STATE_PATH"]).read_text());expected={k:saved[k] for k in ("roomRevision","physicalEpoch","actionId","physicalElapsed") if k in saved and saved[k] is not None}
with tempfile.TemporaryDirectory() as td:
    data=pathlib.Path(td);shutil.copytree(a.catalog,data/CATALOG)
    manager=TextileSessions(data,ROOT);service=manager.physical;histories=[]
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.headers.get("Authorization")=="Bearer neutral-local-fixture"
            self.body=lambda n:RoomHandler.body(self,n)
            q=RoomHandler.data(self,service.payload_limit(),renderer_gzip=True)
            result=service.call(q,lambda v:all(v["owner"].get(k)==value for k,value in expected.items()))
            receipt=result.get("receipt") or {}
            histories.append(dict(kind=q["kind"],mode=result.get("mode"),accepted=result.get("accepted"),reason=result.get("reason"),acceptedSeconds=receipt.get("acceptedSeconds"),numerical=receipt.get("localNumerical"),session=q.get("session"),asset=q.get("asset") is not None,domain=q.get("domain"),timing=(service.latest or {}).get("timing")))
            raw=json.dumps(result,separators=(",",":")).encode()
            self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=http.server.ThreadingHTTPServer(("127.0.0.1",0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        env=dict(os.environ,LOCAL_PHYSICAL_FIXTURE=f"http://127.0.0.1:{server.server_port}/")
        script="benchmarks/device-local-horizon.mjs" if a.horizon else "benchmarks/device-local-cpu-loaded.mjs" if a.enrolled else "benchmarks/device-local-room.mjs" if a.room_cross else "benchmarks/device-local-browser.mjs"
        r=subprocess.run(["node",script],cwd=ROOT,env=env,capture_output=True,text=True,timeout=3600 if a.horizon else 1800 if a.enrolled else 180)
        if r.returncode:raise RuntimeError(r.stderr+"\n"+json.dumps(histories))
        result=[json.loads(l) for l in r.stdout.splitlines()] if a.enrolled or a.horizon else json.loads(r.stdout)
        assert sum(x["accepted"] is True for x in histories)>0
        if not a.enrolled and not a.room_cross and not a.horizon:assert sum(x["accepted"] is False for x in histories)==1
        accepted=[x for x in histories if x["kind"]=="local-physical-propose" and x["mode"]=="local-physical-candidate"]
        assert all(x["numerical"]["device"]=="portable" and (x["numerical"]["portableIntervals"]==1 or x["numerical"]["nativeCrossClockCandidates"]==1) and x["numerical"]["fallbacks"]==x["numerical"]["faults"]==0 for x in accepted)
    finally:
        manager.close();server.shutdown();server.server_close()
    print(json.dumps(dict(result=result,service=histories,retired=all(c.session is None for c in manager.physical.domains.values())),indent=2))
