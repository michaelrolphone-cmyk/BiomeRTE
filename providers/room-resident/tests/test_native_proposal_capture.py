import gzip,json,os,pathlib,tempfile,time,unittest
from types import SimpleNamespace
from textile_local_service import OneShotProposalCapture
from textile_session import wire,digest
class OneShotCaptureTests(unittest.TestCase):
    def test_one_exact_input_and_parent_no_repeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            dir=pathlib.Path(tmp);cap=OneShotProposalCapture(dir);token="a"*32
            arm=dir/"capture-next-wardrobe.json"
            arm.write_text(json.dumps({"token":token,"expiresAt":time.time()+60}));arm.chmod(0o600)
            asset=wire({"meshes":[{"p":[1,2,3]}],"localPhysical":True}).decode()
            checkpoint={"stateHash":"parent","stateBytes":"abc"}
            session=SimpleNamespace(asset=asset,asset_hash=digest(asset.encode()),checkpoint=checkpoint,state_hash="parent",body_frame="parent-frame",seq=3,kernel="kernel",channel=SimpleNamespace(limit=8192))
            q={"input":{"bodyFrame":"next-frame","dt":.03},"owner":{"roomRevision":3},"asset":True}
            deadline=time.monotonic()+10
            cap.capture(q,session,deadline,("identity",))
            artifact=dir/(token+".json.gz")
            self.assertFalse(arm.exists())
            self.assertEqual(artifact.stat().st_mode&0o777,0o600)
            with gzip.open(artifact,"rt") as stream:record=json.load(stream)
            self.assertEqual(record["asset"],asset)
            self.assertEqual(record["checkpoint"],checkpoint)
            self.assertEqual(record["inputHash"],digest(record["input"].encode()))
            self.assertEqual(json.loads(record["input"]),dict(q["input"],previousBodyFrame="parent-frame",geometry=False,checkpoint=True))
            original=artifact.read_bytes()
            q["input"]["dt"]=.02;cap.capture(q,session,deadline,("other",))
            self.assertEqual(artifact.read_bytes(),original)
    def test_expired_or_symlink_arm_never_captures(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=pathlib.Path(tmp);arm=d/"capture-next-wardrobe.json";token="b"*32
            target=d/"separate.json";target.write_text(json.dumps({"token":token,"expiresAt":time.time()+60}));target.chmod(0o600)
            arm.symlink_to(target)
            cap=OneShotProposalCapture(d);cap.capture({},None,time.monotonic()+1,())
            self.assertTrue(arm.is_symlink());self.assertFalse((d/(token+".claimed")).exists())
            arm.unlink();arm.write_text(json.dumps({"token":token,"expiresAt":time.time()-1}));arm.chmod(0o600)
            cap.capture({},None,time.monotonic()+1,())
            self.assertTrue(arm.exists());self.assertFalse((d/(token+".json.gz")).exists())
if __name__=="__main__":unittest.main()
