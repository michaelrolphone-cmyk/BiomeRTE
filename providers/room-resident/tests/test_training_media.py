"""A silent synthetic video through TLS LAN and signed away handler."""
import asyncio,base64,hashlib,hmac,http.client,importlib.util,json,subprocess,time,uuid,threading
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
import unittest
import away
from training_media import CHUNK,binary
import test_lan

class ParallelTrainingTransport(unittest.TestCase):
    """Reuse the disposable real LAN proxy and upstream Resident."""
    setUpClass=classmethod(test_lan.ProxyTests.setUpClass.__func__)
    call=test_lan.ProxyTests.call
    def test_parallel_video_uploads_share_group_and_preserve_independent_offsets(self):
        from concurrent.futures import ThreadPoolExecutor
        fixture=self.data/'parallel-training-fixture.mp4'
        subprocess.run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',
            'testsrc2=size=320x240:rate=12','-t','3','-c:v','mpeg4','-q:v','2','-threads','1',str(fixture)],check=True)
        raw=fixture.read_bytes()
        self.assertGreater(len(raw),CHUNK)
        def post(path,record):
            status,out=self.call(path,role='owner',verb='POST',body=json.dumps(record).encode())
            self.assertEqual(status,200,(path,out));return json.loads(out)
        group=post('/api/training/groups',dict(name='Parallel upload group',requestId=uuid.uuid4().hex))
        barrier=threading.Barrier(3)
        def upload(i):
            meta=dict(name=f'parallel-{i}.mp4',size=len(raw),fingerprint=hashlib.sha256(raw+bytes([i,37])).hexdigest(),samples=3,group=group['id'])
            source=post('/api/training/start',meta);key=source['id'];barrier.wait(timeout=15)
            for offset in range(0,len(raw),CHUNK):
                part={'bytes':base64.b64encode(raw[offset:offset+CHUNK]).decode()}
                receipt=post(f'/api/training/chunk/{key}/{offset}',part)
                self.assertEqual(receipt['received'],min(offset+CHUNK,len(raw)))
                if offset==0:self.assertEqual(post('/api/training/start',meta)['received'],CHUNK)
            self.assertEqual((self.data/'mflux-training/sources'/key/'video').read_bytes(),raw)
            return key
        with ThreadPoolExecutor(max_workers=3) as pool:ids=list(pool.map(upload,range(3)))
        self.assertEqual(len(set(ids)),3)
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            status,out=self.call('/api/training',role='owner',verb='GET')
            self.assertEqual(status,200)
            state=json.loads(out);chosen=next(g for g in state['groups'] if g['id']==group['id'])
            items=[s for s in state['sources'] if s['id'] in ids]
            if len(items)==3 and all(s['status'] in ('ready','error') for s in items):break
            time.sleep(.25)
        self.assertEqual(set(chosen['sources']),set(ids));self.assertEqual(chosen['availableCount'],9)
        self.assertTrue(all(s['status']=='ready' for s in items),[(s['id'],s['status']) for s in items])

class TrainingTransport(unittest.TestCase):
    """Reuse a separate disposable LAN proxy and upstream Resident."""
    setUpClass=classmethod(test_lan.ProxyTests.setUpClass.__func__)
    call=test_lan.ProxyTests.call
    def test_training_both_routes(self):
        fixture=self.data/'training-fixture.mp4'
        subprocess.run([binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',
            'testsrc2=size=320x240:rate=12','-t','3','-c:v','mpeg4','-q:v','2','-threads','1',str(fixture)],check=True)
        raw=fixture.read_bytes()
        self.assertGreater(len(raw),CHUNK)
        key=b'disposable-relay-key'
        spec=importlib.util.spec_from_file_location('away_lan_candidate',Path(__file__).resolve().parents[1]/'mac-away-support/lan.py')
        relay=importlib.util.module_from_spec(spec);spec.loader.exec_module(relay)
        class Session:
            @asynccontextmanager
            async def request(inner,method,url,data=None,headers=None,**kw):
                path=url.removeprefix('http://127.0.0.1:18765')
                c=http.client.HTTPConnection(*self.local.server_address,timeout=10)
                try:
                    c.request(method,path,data,headers or {})
                    resp=c.getresponse(); body=resp.read()
                    class Response:
                        status=resp.status
                        headers=dict(resp.headers)
                        content=None
                        async def iter_chunked(x,n):
                            yield body
                    result=Response();result.content=result
                    yield result
                finally:c.close()
        def signed(method,path,body=b'',tamper=False):
            payload=json.dumps(dict(method=method,path=path,body=base64.b64encode(body).decode(),
                                    ts=int(time.time()*1000),id=str(uuid.uuid4())))
            packet=dict(payload=payload,tag=hmac.new(key,b'request:'+payload.encode(),hashlib.sha256).hexdigest())
            if tamper:packet['tag']='0'*64
            async def send():
                with patch.object(away,'lan',relay),patch.object(relay,'DATA',self.data):
                    async with away.handler(key)(packet,Session()) as response:
                        return response.status,b''.join([b async for b in response.content.iter_chunked(65536)])
            return asyncio.run(send())
        def lan_call(method,path,data=None,role='owner'):
            return self.call(path,role=role,verb=method,body=data)
        self.assertEqual(lan_call('GET','/api/training',role='coach')[0],401)
        for route in (lan_call,signed):
            status,out=route('GET','/api/training/rented-captions');self.assertEqual(status,200);self.assertEqual(json.loads(out)['phase'],'idle')
            status,out=route('POST','/api/training/rented-captions',json.dumps({'enabled':False}).encode());self.assertEqual(status,200)
        self.assertEqual(lan_call('POST','/api/training/rented-captions',b'{"enabled":true}',role='coach')[0],401)
        self.assertEqual(signed('POST','/api/training/rented-captions',b'{"enabled":true}',tamper=True)[0],403)
        self.assertEqual(signed('GET','/api/training',tamper=True)[0],403)
        self.assertEqual(signed('GET','/api/training/preview/../1')[0],403)
        def post(route,path,record):
            status,out=route('POST',path,json.dumps(record).encode())
            self.assertEqual(status,200,(path,out))
            return json.loads(out)
        for i,route in enumerate((lan_call,signed)):
            upload_group=post(route,'/api/training/groups',dict(name='Upload group '+str(i),requestId=uuid.uuid4().hex))
            rec=post(route,'/api/training/start',dict(name='../fixture.mp4',size=len(raw),
                fingerprint=hashlib.sha256(raw+bytes([i])).hexdigest(),samples=3,group=upload_group['id']))
            source=rec['id']
            self.assertEqual(rec['name'],'fixture.mp4')
            for offset in range(0,len(raw),CHUNK):
                data={'bytes':base64.b64encode(raw[offset:offset+CHUNK]).decode()}
                path=f'/api/training/chunk/{source}/{offset}'
                curr=post(route,path,data)
                if offset==0:
                    self.assertEqual(post(route,path,data)['received'],CHUNK)
                    self.assertEqual(post(route,'/api/training/start',dict(name='fixture.mp4',size=len(raw),
                        fingerprint=rec['fingerprint'],samples=3))['received'],CHUNK)
            self.assertEqual(curr['received'],len(raw))
            deadline=time.monotonic()+90
            while time.monotonic()<deadline:
                code,out=route('GET','/api/training')
                self.assertEqual(code,200)
                current=next(j for j in json.loads(out)['sources'] if j['id']==source)
                if current['status'] in ('error','ready'):break
                time.sleep(.25)
            self.assertEqual(current['status'],'ready',current)
            self.assertEqual(len(current['frames']),3)
            state=json.loads(route('GET','/api/training')[1])
            chosen=next(g for g in state['groups'] if g['id']==upload_group['id'])
            self.assertEqual(chosen['sources'],[source]);self.assertEqual(chosen['availableCount'],3)
            self.assertEqual(chosen['pendingUploads'],[])
            attached=post(route,'/api/training/groups/'+upload_group['id']+'/members',dict(sources=[source],associate=True))
            self.assertEqual(attached['members'],chosen['members'])

            frames=current['frames']; last=-1
            for f in frames:
                self.assertGreater(f['seconds'],last);last=f['seconds']
                status,preview=route('GET',f"/api/training/preview/{source}/{f['index']}")
                self.assertEqual(status,200);self.assertTrue(preview.startswith(b'\xff\xd8'))
            self.assertEqual((self.data/'mflux-training/sources'/source/'video').read_bytes(),raw)
            post(route,f"/api/training/frame/{source}/{frames[0]['index']}",dict(selected=False))
            post(route,f"/api/training/frame/{source}/{frames[1]['index']}",dict(caption='blue test pattern'))
            # Rotate the remaining blank selected frame only. The preview,
            # caption inference and prepared full-size image must agree.
            import io
            from PIL import Image
            third=frames[2]['index']
            path=f"/api/training/frame/{source}/{third}"
            self.assertEqual(post(route,path,dict(rotation=90))['rotation'],90)
            status,preview=route('GET',f"/api/training/preview/{source}/{third}")
            self.assertEqual(status,200)
            self.assertEqual(Image.open(io.BytesIO(preview)).size,(240,320))
            calls=[];entered=threading.Event();release=threading.Event()
            def captioner(service,image,context,prompt=None,*,priority=False):
                calls.append((Image.open(io.BytesIO(image)).size,context));entered.set();release.wait(8)
                return 'upright colorful test bars'
            context='The color bars are a calibration target.'
            self.assertEqual(post(route,f'/api/training/context/{source}',{'context':context})['context'],context)
            self.assertEqual(lan_call('POST',f'/api/training/context/{source}',b'{}',role='coach')[0],401)
            with patch('training_caption.describe',side_effect=captioner):
                job=post(route,f'/api/training/describe/{source}',{})
                self.assertEqual(job['total'],1);self.assertTrue(entered.wait(8))
                self.assertTrue(post(route,f'/api/training/caption-priority/{source}',{'enabled':True})['priority'])
                self.assertEqual(post(route,f'/api/training/caption-control/{source}',{'paused':True})['status'],'paused')
                self.assertEqual(post(route,f'/api/training/caption-control/{source}',{'paused':False})['status'],'running')
                self.assertEqual(lan_call('POST',f'/api/training/caption-priority/{source}',b'{}',role='coach')[0],401)
                release.set()
                deadline=time.monotonic()+15
                while time.monotonic()<deadline:
                    current=next(j for j in json.loads(route('GET','/api/training')[1])['sources'] if j['id']==source)
                    if current['captionJob']['status']=='complete':break
                    time.sleep(.05)
                self.assertEqual(current['captionJob']['completed'],1,current)
                self.assertEqual(calls,[((240,320),context)])
                self.assertEqual(current['frames'][0]['caption'],'')
                self.assertEqual(current['frames'][1]['caption'],'blue test pattern')
                self.assertEqual(current['frames'][2]['caption'],'upright colorful test bars')
                self.assertEqual(post(route,f'/api/training/describe/{source}',{})['total'],0)
            self.assertEqual(lan_call('POST',f'/api/training/describe/{source}',b'{}',role='coach')[0],401)
            dataset=post(route,'/api/training/prepare',dict(trigger='fixture'))
            record=next(x for x in dataset['frames'] if x['source']==source and x['index']==third)
            self.assertEqual(record['rotation'],90)
            with Image.open(Path(dataset['path'])/record['image']) as rotated:
                self.assertEqual(rotated.size,(240,320))
            with Image.open(self.data/'mflux-training/sources'/source/'frames'/f'{third}.jpg') as original:
                self.assertEqual(original.size,(320,240))
            self.assertEqual(dataset['count'],(i+1)*2)
            p=Path(dataset['path'])
            self.assertEqual(len(list(p.glob('*.jpg'))),dataset['count'])
            self.assertEqual(len(list(p.glob('*.txt'))),dataset['count'])
            self.assertTrue(any(f.read_text()=='fixture, blue test pattern' for f in p.glob('*.txt')))
            # Owner group routes traverse the same TLS and signed relay.
            group_path='/api/training/groups'
            group=post(route,group_path,dict(requestId=uuid.uuid4().hex,name='Fixture group '+str(i)))
            gid=group['id'];members=group_path+'/'+gid+'/members'
            self.assertEqual(lan_call('POST',group_path,b'{}',role='coach')[0],401)
            self.assertEqual(lan_call('POST',members,b'{}',role='coach')[0],401)
            self.assertEqual(signed('POST',members,b'{}',tamper=True)[0],403)
            self.assertEqual(post(route,members,dict(source=source,mode='selected'))['availableCount'],2)
            updated=post(route,members,dict(source=source,index=frames[0]['index'],seconds=frames[0]['seconds'],included=True))
            self.assertEqual(updated['availableCount'],3)
            self.assertEqual(post(route,group_path+'/'+gid,dict(name='Renamed '+str(i)))['name'],'Renamed '+str(i))
            group_dataset=post(route,'/api/training/prepare',dict(trigger='fixture',group=gid))
            self.assertEqual(group_dataset['count'],3)
            self.assertEqual({f['source'] for f in group_dataset['frames']},{source})
            state=json.loads(route('GET','/api/training')[1])
            self.assertEqual(next(g for g in state['groups'] if g['id']==gid)['datasets'],[group_dataset['id']])
            current=next(s for s in state['sources'] if s['id']==source)
            self.assertFalse(current['frames'][0]['selected'])
            with patch('mflux_jobs.Jobs.ensure_worker'):
                rid=uuid.uuid4().hex
                self.assertEqual(post(route,'/api/training/train',dict(requestId=rid,dataset=group_dataset['id'],group=gid,epochs=2,rank=4,resolution=256,learningRate=.0001))['totalSteps'],6)
                post(route,f'/api/training/run/{rid}/stop',{})
                self.assertEqual(route('POST','/api/training/train',json.dumps(dict(requestId=uuid.uuid4().hex,dataset=dataset['id'],group=gid)).encode())[0],409)
            # The prepared synthetic dataset has reviewed captions; use an exact
            # new job receipt and a stubbed worker so no real training runs.
            # Fill the remaining selected blank fixtures in other source, if any.
            self.assertTrue(all(item['caption'].strip() for item in dataset['frames']))
            with patch('mflux_jobs.Jobs.ensure_worker'):
                rid=uuid.uuid4().hex
                job=post(route,'/api/training/train',dict(requestId=rid,dataset=dataset['id'],epochs=2,rank=4,resolution=256,learningRate=.0001))
                self.assertEqual(job['totalSteps'],dataset['count']*2)
                self.assertEqual(job['status'],'queued')
                self.assertEqual(lan_call('POST','/api/training/train',b'{}',role='coach')[0],401)
                self.assertEqual(post(route,f'/api/training/run/{rid}/stop',{})['status'],'stopped')


if __name__=='__main__':unittest.main()

class DirectPhotoSet(unittest.TestCase):
    def test_grouped_photo_upload_retry_caption_rotation_and_dataset(self):
        import tempfile,io
        from PIL import Image
        from training_media import TrainingLibrary
        def jpeg(color,orientation=None):
            b=io.BytesIO();im=Image.new("RGB",(48,24),color)
            if orientation:
                exif=im.getexif();exif[274]=orientation;im.save(b,"JPEG",exif=exif)
            else:im.save(b,"JPEG")
            return b.getvalue()
        first=jpeg("red",6);second=jpeg("blue");bad=b"not a decodable photograph"
        parts=[dict(name="one.jpg",size=len(first)),dict(name="two.jpg",size=len(second)),dict(name="bad.jpg",size=len(bad))]
        joined=first+second+bad
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp);lib=TrainingLibrary(data)
            spec=dict(kind="photos",name="Synthetic test photos",files=parts,size=len(joined),fingerprint=hashlib.sha256(joined).hexdigest())
            source=lib.start(spec);key=source["id"]
            self.assertEqual(source["samples"],3);self.assertEqual(source["kind"],"photos")
            halfway=len(joined)//2
            lib.chunk(key,0,base64.b64encode(joined[:halfway]).decode())
            self.assertEqual(lib.start(spec)["received"],halfway)
            lib.chunk(key,0,base64.b64encode(joined[:halfway]).decode())
            lib.chunk(key,halfway,base64.b64encode(joined[halfway:]).decode())
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                rec=next(r for r in lib.listing()["sources"] if r["id"]==key)
                if rec["status"] in ("ready","error"):break
                time.sleep(.05)
            self.assertEqual(rec["status"],"ready");self.assertEqual(rec["total"],3);self.assertEqual(len(rec["frames"]),2);self.assertEqual(len(rec["photoErrors"]),1)
            self.assertEqual([f["name"] for f in rec["frames"]],["one.jpg","two.jpg"])
            self.assertEqual((lib.sources/key/"photos").read_bytes(),joined)
            with Image.open(io.BytesIO(lib.preview(key,0))) as im:self.assertEqual(im.size,(24,48))
            lib.edit(key,0,{"caption":"synthetic red portrait","rotation":90})
            lib.edit(key,1,{"selected":False})
            lib.retry(key,{})
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                rec=next(r for r in lib.listing()["sources"] if r["id"]==key)
                if rec["status"] in ("ready","error"):break
                time.sleep(.05)
            self.assertEqual(rec["frames"][0]["caption"],"synthetic red portrait")
            self.assertEqual(rec["frames"][0]["rotation"],90);self.assertFalse(rec["frames"][1]["selected"])
            record=lib.prepare({"trigger":"test_subject"});self.assertEqual(record["count"],1)
            self.assertEqual(record["frames"][0]["caption"],"test_subject, synthetic red portrait")
            img=Path(record["path"])/record["frames"][0]["image"]
            with Image.open(img) as im:self.assertEqual(im.size,(48,24))
