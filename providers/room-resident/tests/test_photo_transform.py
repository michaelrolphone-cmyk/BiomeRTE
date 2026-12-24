import asyncio,base64,hashlib,hmac,http.client,importlib.util,io,json,sqlite3,tempfile,time,uuid,unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import away,camera_roll as roll,test_lan
from photo_transform import PhotoJobs,publish

def jpeg(color):
    stream=io.BytesIO();Image.new("RGB",(360,640),color).save(stream,format="JPEG");return stream.getvalue()

def capture(db,data,key):
    raw=jpeg("red");rendered=jpeg("blue")
    db.execute("INSERT INTO photos VALUES(?,?,?)",(key,raw,"renderer"))
    roll.enqueue(db,key,10,roll.exposure(dict(clock=30),dict(action="photo",target="front",seconds=1),None,[]))
    db.execute("UPDATE renders SET status='ready',completed=1 WHERE id=?",(key,))
    roll.gallery(data).mkdir(exist_ok=True);(roll.gallery(data)/(key+".jpg")).write_bytes(rendered)
    (roll.gallery(data)/(key+".poster.jpg")).write_bytes(rendered)
    return raw,rendered

class PhotoTransform(unittest.TestCase):
    def test_raw_and_raytrace_create_distinct_new_photos(self):
        with tempfile.TemporaryDirectory() as folder:
            data=Path(folder);db=sqlite3.connect(data/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            source="a"*32;raw,rendered=capture(db,data,source);db.commit()
            jobs=PhotoJobs(data)
            with patch.object(jobs,"ensure_worker"):
                a=jobs.queue_photo(db,source,dict(requestId="b"*32,variant="raw"))
                b=jobs.queue_photo(db,source,dict(requestId="c"*32,variant="rendered"))
                self.assertEqual((jobs.folder(a["id"])/"input.jpg").read_bytes(),raw)
                self.assertEqual((jobs.folder(b["id"])/"input.jpg").read_bytes(),rendered)
                self.assertEqual({k:a[k] for k in ["model","seed","steps","strength","width","height"]},{k:b[k] for k in ["model","seed","steps","strength","width","height"]})
                self.assertEqual(jobs.queue_photo(db,source,dict(requestId="b"*32,variant="raw"))["id"],a["id"])
                self.assertTrue(jobs.enrich(db,[roll.items(db,source)])[0]["preRender"])
                for job,color in [(a,"green"),(b,"yellow")]:
                    Image.new("RGB",(job["width"],job["height"]),color).save(jobs.folder(job["id"])/"result.png")
                    publish(jobs,job)
                    derived=roll.items(db,job["id"])
                    self.assertEqual(derived["variant"],"photorealistic")
                    self.assertEqual(derived["sourceCaptureId"],source)
                    self.assertEqual(derived["sourceVariant"],job["sourceVariant"])
                    self.assertFalse(jobs.enrich(db,[derived])[0]["preRender"])
                    self.assertEqual(jobs.read(job["id"])["status"],"complete")
                self.assertEqual(bytes(db.execute("SELECT image FROM photos WHERE id=?",(source,)).fetchone()[0]),raw)
                self.assertEqual((roll.gallery(data)/(source+".jpg")).read_bytes(),rendered)
                self.assertEqual(db.execute("SELECT count(*) FROM renders").fetchone()[0],3)
            db.close()

class PhotoTransport(unittest.TestCase):
    setUpClass=classmethod(test_lan.ProxyTests.setUpClass.__func__)
    call=test_lan.ProxyTests.call
    def test_raw_and_transform_owner_routes(self):
        key=b'disposable-relay-key'
        spec=importlib.util.spec_from_file_location('away_lan_photo',Path(__file__).resolve().parents[1]/'mac-away-support/lan.py')
        relay=importlib.util.module_from_spec(spec);spec.loader.exec_module(relay)
        class Session:
            @asynccontextmanager
            async def request(inner,method,url,data=None,headers=None,**kw):
                p=url.removeprefix('http://127.0.0.1:18765');c=http.client.HTTPConnection(*self.local.server_address,timeout=10)
                try:
                    c.request(method,p,data,headers or {});resp=c.getresponse();body=resp.read()
                    class Response:
                        status=resp.status;headers=dict(resp.headers);content=None
                        async def iter_chunked(x,n):yield body
                    result=Response();result.content=result;yield result
                finally:c.close()
        def signed(method,path,body=b''):
            payload=json.dumps(dict(method=method,path=path,body=base64.b64encode(body).decode(),ts=int(time.time()*1000),id=str(uuid.uuid4())))
            packet=dict(payload=payload,tag=hmac.new(key,b'request:'+payload.encode(),hashlib.sha256).hexdigest())
            async def send():
                with patch.object(away,'lan',relay),patch.object(relay,'DATA',self.data):
                    async with away.handler(key)(packet,Session()) as response:return response.status,b''.join([b async for b in response.content.iter_chunked(65536)])
            return asyncio.run(send())
        uid="ac"*16;world=self.resident.world
        with world.lock,world.db:raw,rendered=capture(world.db,self.data,uid)
        self.assertEqual(self.call('/api/roll/'+uid+'/raw',role='phone')[0],401)
        self.assertEqual(self.call('/api/roll/'+uid+'/raw'),(200,raw))
        self.assertEqual(signed('GET','/api/roll/'+uid+'/raw'),(200,raw))
        with patch('photo_transform.PhotoJobs.ensure_worker'):
            for i,variant in enumerate(['raw','rendered']):
                data=json.dumps(dict(requestId=('b' if i==0 else 'c')*32,variant=variant)).encode()
                path='/api/roll/'+uid+'/transform'
                result=self.call(path,body=data) if i==0 else signed('POST',path,data)
                self.assertEqual(result[0],200,result[1]);job=json.loads(result[1]);self.assertEqual(job['sourceVariant'],variant)
                self.assertEqual(self.call(path,role='coach',body=data)[0],401)
            detail=json.loads(self.call('/api/roll/'+uid)[1]);self.assertTrue(detail['preRender']);self.assertEqual(len(detail['transformJobs']),2)
