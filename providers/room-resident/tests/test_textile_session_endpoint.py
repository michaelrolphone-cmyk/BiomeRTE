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
if __name__=="__main__":unittest.main()
