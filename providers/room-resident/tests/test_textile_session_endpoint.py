import http.client,json,pathlib,tempfile,threading,unittest
from types import SimpleNamespace
from server import Server
class TextileEndpoint(unittest.TestCase):
    def test_renderer_only_and_exact_physical_fence(self):
        class World:
            lock=threading.RLock()
            def snapshot(self,now):return {"roomRevision":"r","physicalEpoch":"e","actionId":"a"}
        calls=[]
        class Sessions:
            def call(self,q,valid):
                calls.append(q);return dict(mode="accepted-fixture" if valid(q) else "local")
            def close(self):pass
        with tempfile.TemporaryDirectory() as d:
            service=SimpleNamespace(data=pathlib.Path(d),world=World(),keys={"renderer":"renderer-neutral","owner":"owner-neutral","coach":"coach-neutral"},textile_sessions=Sessions(),renderer_progress=SimpleNamespace(request=__import__("contextlib").nullcontext))
            with Server(service,0) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    def req(key,owner):
                        c=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=10)
                        try:
                            c.request("POST","/api/textile-session",json.dumps(dict(kind="step",session="fixture",owner=owner)),{"Authorization":"Bearer "+key})
                            r=c.getresponse();return r.status,json.loads(r.read())
                        finally:c.close()
                    owner=dict(roomRevision="r",physicalEpoch="e",actionId="a")
                    self.assertEqual(req("owner-neutral",owner)[0],403)
                    self.assertEqual(req("bad",owner)[0],401)
                    self.assertEqual(req("renderer-neutral",owner)[1]["mode"],"accepted-fixture")
                    self.assertEqual(req("renderer-neutral",dict(owner,physicalEpoch="stale"))[1]["mode"],"local")
                    self.assertEqual(len(calls),2)
                finally:server.shutdown();thread.join()
    def test_real_advancing_action_clock_accepts_sampled_frame_but_not_stale_or_future(self):
        import time,contextlib,physical_state
        class World:
            lock=threading.RLock()
            s=dict(activity=dict(id="walking",duration=60.,start=time.time()-1.,
                physicalOrigin={"x":0},physicalFrame={"elapsed":.05}))
            def snapshot(self,now):
                return dict(roomRevision="r",physicalEpoch="e",actionId="walking",
                    physicalElapsed=physical_state.elapsed(self.s["activity"],now))
        class Physical:
            def payload_limit(self):return 1024*1024
            def call(self,q,valid):return dict(mode="accepted-fixture" if valid(q) else "local",mismatches=q.get("_ownerMismatch"))
            def close(self):pass
        class Sessions:
            physical=Physical()
            def close(self):pass
        with tempfile.TemporaryDirectory() as td:
            w=World();service=SimpleNamespace(data=pathlib.Path(td),world=w,keys={"renderer":"renderer-neutral","owner":"owner-neutral","coach":"coach-neutral"},textile_sessions=Sessions(),renderer_progress=SimpleNamespace(request=contextlib.nullcontext))
            with Server(service,0) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    owner=w.snapshot(time.time());sample=owner["physicalElapsed"];time.sleep(.025)
                    def req(kind,o):
                        c=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=10)
                        try:
                            c.request("POST","/api/textile-local-physical",json.dumps(dict(kind=kind,session="fixture",owner=o)),{"Authorization":"Bearer renderer-neutral"})
                            r=c.getresponse();self.assertEqual(r.status,200);return json.loads(r.read())
                        finally:c.close()
                    self.assertGreater(w.snapshot(time.time())["physicalElapsed"],sample)
                    self.assertEqual(req("local-physical-propose",owner)["mode"],"accepted-fixture")
                    time.sleep(.025)
                    self.assertEqual(req("local-physical-finish",owner)["mode"],"accepted-fixture")
                    for altered in (dict(owner,physicalElapsed=40.),dict(owner,physicalElapsed=.01),dict(owner,physicalElapsed=None),dict(owner,physicalEpoch="other"),dict(owner,actionId="changed")):
                        self.assertEqual(req("local-physical-propose",altered)["mode"],"local")
                    w.s["activity"]["physicalFrame"]["elapsed"]=sample+.1
                    self.assertEqual(req("local-physical-finish",owner)["mode"],"local")
                finally:server.shutdown();thread.join()
if __name__=="__main__":unittest.main()
