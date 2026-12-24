import base64,io,json,sqlite3,tempfile,threading,unittest,zipfile
from pathlib import Path
from PIL import Image
import numpy as np
import camera_roll as roll
import view_capture
import studio
import test_lan
from photo_transform import PhotoJobs
from unittest.mock import patch

def image_bytes(im,fmt):
    f=io.BytesIO();im.save(f,format=fmt);return base64.b64encode(f.getvalue()).decode()

class World:
    def __init__(self,data):
        self.lock=threading.RLock();self.db=sqlite3.connect(Path(data)/"room.sqlite")
        self.db.row_factory=sqlite3.Row
        self.db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)")
        roll.init(self.db);view_capture.init(self.db);self.s={}
    def persist(self):pass

class OwnerViewCapture(unittest.TestCase):
    def test_aligned_owner_capture_and_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            data=Path(temp);w=World(data);key="a"*32
            request=dict(id=key,lens="follow",width=32,height=48,view=dict(yaw=0,pitch=0,zoom=1,aspect=2/3,panX=0,panY=0))
            with w.db:self.assertEqual(view_capture.request(w.db,request)["status"],"queued")
            self.assertEqual(view_capture.pending(w.db),request)
            depth=np.zeros((48,32,3),np.uint8);depth[:,:,0]=2000//256;depth[:,:,1]=2000%256
            landmark=dict(world=[0,0,2],pixel=[16,24],inFrame=True,distanceMetres=2)
            spec=dict(id=key,jpeg=image_bytes(Image.new("RGB",(32,48),"teal"),"JPEG"),depth=image_bytes(Image.fromarray(depth),"PNG"),
                       geometry=dict(camera=dict(far=40),pose={"Head":landmark,"Face061":landmark,"Face291":landmark}))
            self.assertEqual(view_capture.accept(w,data,spec)["status"],"ready")
            item=roll.items(w.db,key);self.assertTrue(item["rawOnly"]);self.assertEqual(item["variant"],"view-capture")
            self.assertTrue((roll.gallery(data)/(key+".jpg")).is_file())
            with zipfile.ZipFile(roll.control_path(data,item)) as z:
                manifest=json.loads(z.read("manifest.json"));self.assertEqual((manifest["width"],manifest["height"],manifest["frames"]),(32,48,1))
                meta=json.loads(z.read("pose/000000.json"));self.assertIn("Face061",meta["facialGeometry"]["landmarks"])
                arr=np.asarray(Image.open(io.BytesIO(z.read("depth-mm/000000.png"))))
                self.assertTrue((arr==2000).all());self.assertEqual(z.testzip(),None)
            self.assertEqual(view_capture.accept(w,data,spec)["status"],"ready")
            self.assertIsNone(view_capture.pending(w.db))
            self.assertEqual(w.db.execute("SELECT count(*) FROM renders").fetchone()[0],1)
            jobs=PhotoJobs(data)
            with patch.object(jobs,"ensure_worker"):
                guided=jobs.queue_photo(w.db,key,dict(requestId="b"*32,variant="raw",useControls=True))
                plain=jobs.queue_photo(w.db,key,dict(requestId="c"*32,variant="raw",useControls=False))
            self.assertTrue(guided["useControls"]);self.assertEqual(guided["faceCount"],2)
            self.assertFalse(plain["useControls"])
            with zipfile.ZipFile(roll.control_path(data,item)) as z:
                self.assertEqual((jobs.folder(guided["id"])/"depth.png").read_bytes(),z.read("depth/000000.png"))
                self.assertEqual((jobs.folder(guided["id"])/"pose.png").read_bytes(),z.read("pose/000000.png"))
            self.assertFalse((jobs.folder(plain["id"])/"depth.png").exists())
            w.db.close()
    def test_manual_queue_priority_preserves_progress(self):
        with tempfile.TemporaryDirectory() as temp:
            w=World(temp);a="a"*32;b="b"*32
            for key,frames,t in [(a,1,1),(b,96,2)]:
                w.db.execute("INSERT INTO photos VALUES(?,?,?)",(key,b"x","renderer"))
                roll.enqueue(w.db,key,t,dict(kind="photo" if frames==1 else "video",lens="front",frames=frames,fps=24,width=32,height=48))
            w.db.execute("UPDATE renders SET completed=70 WHERE id=?",(b,))
            self.assertTrue(roll.prioritize(w.db,b));items=roll.progress(w.db,temp,roll.items(w.db))
            self.assertEqual(next(x for x in items if x["id"]==b)["queuePosition"],1)
            self.assertEqual(studio.claim(w)["id"],b)
            self.assertEqual(w.db.execute("SELECT completed FROM renders WHERE id=?",(b,)).fetchone()[0],70)
            w.db.close()

class ViewCaptureTransport(unittest.TestCase):
    setUpClass=classmethod(test_lan.ProxyTests.setUpClass.__func__)
    call=test_lan.ProxyTests.call
    local_request=test_lan.ProxyTests.local_request
    def test_owner_request_renderer_capture(self):
        key="f"*32
        obj=dict(id=key,lens="follow",width=32,height=48,view=dict(yaw=0,pitch=0,zoom=1,aspect=2/3,panX=0,panY=0))
        self.assertEqual(self.call("/api/view-capture",role="coach",body=json.dumps(obj).encode())[0],401)
        self.assertEqual(self.call("/api/view-capture",body=json.dumps(obj).encode())[0],200)
        self.assertEqual(json.loads(self.local_request("GET","/api/state","renderer")[1])["viewCapture"]["id"],key)
        depth=np.zeros((48,32,3),np.uint8);depth[:,:,0]=2000//256;depth[:,:,1]=2000%256
        landmark=dict(world=[0,0,2],pixel=[16,24],inFrame=True,distanceMetres=2)
        payload=dict(id=key,jpeg=image_bytes(Image.new("RGB",(32,48),"teal"),"JPEG"),depth=image_bytes(Image.fromarray(depth),"PNG"),geometry=dict(camera=dict(far=40),pose={"Head":landmark}))
        self.assertEqual(self.local_request("PUT","/api/view-capture","owner",json.dumps(payload).encode())[0],403)
        result=self.local_request("PUT","/api/view-capture","renderer",json.dumps(payload).encode())
        self.assertEqual(result[0],200,result[1])
        self.assertEqual(json.loads(self.call("/api/view-capture/"+key)[1])["status"],"ready")
        detail=json.loads(self.call("/api/roll/"+key)[1])
        self.assertTrue(detail["rawOnly"]);self.assertTrue(detail["controlData"])
        self.assertEqual(self.call("/api/roll/"+key+"/raw")[0],200)
        self.assertEqual(self.call("/api/roll/"+key+"/controls")[0],200)
