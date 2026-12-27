import base64,json,pathlib,subprocess,tempfile,unittest
from textile_session import Coordinator,Channel,SessionUnavailable
ROOT=pathlib.Path(__file__).resolve().parents[1]
MEMORY=4*1024**3
class TextileSessionTests(unittest.TestCase):
    def test_exact_folded_checkpoint_and_eviction(self):
        raw=json.loads(subprocess.check_output(["node",str(ROOT/"benchmarks/textile_session_fixture.mjs"),"4","direct"]))
        def factory(epoch):return Channel(["node",str(ROOT/"textile_session_worker.mjs")],memory_bytes=MEMORY,timeout=120)
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/"accepted.json"
            c=Coordinator(raw["asset"],"exact-fixture",factory,factory,body_frame="fold-body-0",checkpoint_frames=2,state_path=p)
            try:
                for i,x in enumerate(raw["inputs"]):
                    def evict(result,mode):
                        if i==2 and mode=="remote":c.channel.close()
                    r=c.advance(x,geometry=True,before_accept=evict)
                    self.assertEqual(r["geometry"][0]["xyzF64LE"],raw["baseline"][i]["geometry"])
                    self.assertEqual(r["sensory"][0]["reading"],raw["baseline"][i]["reading"])
                    self.assertEqual(r["seq"],i+1)
                self.assertEqual(c.mode,"local")
                self.assertEqual(c.view()["geometry"][0]["xyzF64LE"],raw["baseline"][-1]["geometry"])
                state=c.state_hash
            finally:c.close()
            resumed=Coordinator(raw["asset"],"exact-fixture",factory,None,body_frame="fold-body-0",checkpoint_frames=2,state_path=p)
            try:self.assertEqual(resumed.state_hash,state);self.assertEqual(resumed.view()["geometry"][0]["xyzF64LE"],raw["baseline"][-1]["geometry"])
            finally:resumed.close()
    def test_bad_identity_stale_commit_and_unsupported_collider(self):
        raw=json.loads(subprocess.check_output(["node",str(ROOT/"benchmarks/textile_session_fixture.mjs"),"1"]))
        def factory(epoch):return Channel(["node",str(ROOT/"textile_session_worker.mjs")],memory_bytes=MEMORY,timeout=120)
        c=Coordinator(raw["asset"],"exact-fixture",factory,None,body_frame="fold-body-0",checkpoint_frames=2)
        try:
            with self.assertRaises(SessionUnavailable):c.advance(dict(raw["inputs"][0],shapes=[{"kind":"unsupported","id":"x"}]))
            self.assertEqual(c.seq,0)
        finally:c.close()
if __name__=="__main__":unittest.main()
