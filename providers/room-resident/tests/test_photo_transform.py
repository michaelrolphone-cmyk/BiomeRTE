import asyncio,base64,hashlib,hmac,http.client,importlib.util,io,json,sqlite3,tempfile,time,uuid,unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import away,camera_roll as roll,test_lan
from photo_transform import PhotoJobs,publish,prepare_checkpoint,DEFAULT_PROMPT,effective_prompt
from mflux_jobs import Jobs,atomic_json
import zipfile,subprocess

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
    def test_prompt_saved_and_bound_to_actual_job(self):
        with tempfile.TemporaryDirectory() as folder:
            data=Path(folder);db=sqlite3.connect(data/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            source="a"*32;capture(db,data,source);db.commit();jobs=PhotoJobs(data)
            self.assertEqual(jobs.prompt_settings(),dict(text=DEFAULT_PROMPT,includeTrigger=True))
            text="Neutral scene — exact Unicode and newlines.\nNo hidden additions."
            self.assertEqual(jobs.save_prompt(dict(text=text,includeTrigger=False)),dict(text=text,includeTrigger=False))
            with patch.object(jobs,"ensure_worker"):
                j=jobs.queue_photo(db,source,dict(requestId="b"*32,variant="raw"))
                self.assertEqual(j["prompt"],text)
                self.assertEqual(effective_prompt(text,"test_trigger",True),"test_trigger, "+text)
                jobs.save_prompt(dict(text="New default",includeTrigger=True))
                self.assertEqual(jobs.read(j["id"])["prompt"],text)
                Image.new("RGB",(j["width"],j["height"]),"green").save(jobs.folder(j["id"])/"result.png")
                publish(jobs,j)
                self.assertEqual(roll.items(db,j["id"])["generationPrompt"],text)
                with db:self.assertTrue(roll.delete_capture(db,j["id"]))
                jobs.remove_result(j["id"])
                self.assertEqual(jobs.read(j["id"])["status"],"deleted")
                self.assertFalse((jobs.folder(j["id"])/"result.png").exists())
                self.assertIsNotNone(roll.items(db,source))
                self.assertIsNone(roll.items(db,j["id"]))
            db.close()

class PartialCheckpointTests(unittest.TestCase):
    def test_checkpoint_test_waits_for_saved_boundary_and_resumes_same_job(self):
        with tempfile.TemporaryDirectory() as folder:
            data=Path(folder);db=sqlite3.connect(data/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            source="a"*32;raw,_=capture(db,data,source);db.commit()
            trainer=Jobs(data);train="d"*32;path=trainer.jobs/train;path.mkdir()
            atomic_json(path/"manifest.json",dict(id=train,kind="train",created=1,updated=1,status="running",settings=dict(checkpointEvery=18),totalSteps=180,stepsCompleted=11,trigger="test_subject",stopRequested=False))
            jobs=PhotoJobs(data)
            with patch.object(jobs,"ensure_worker"):
                self.assertEqual(jobs.checkpoint_options()[0]["targetSteps"],18)
                test=jobs.queue_photo(db,source,dict(requestId="b"*32,variant="raw",checkpointTrain=train))
                self.assertEqual(test["checkpointTarget"],18)
                self.assertEqual(jobs.queue_photo(db,source,dict(requestId="b"*32,variant="raw",checkpointTrain=train))["id"],test["id"])
                self.assertFalse(trainer.read(train)["stopRequested"])
                self.assertEqual((jobs.folder(test["id"])/"input.jpg").read_bytes(),raw)
            checkpoints=path/"output"/"checkpoints";checkpoints.mkdir(parents=True)
            header=json.dumps({"layer.lora_A":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}).encode()
            adapter=len(header).to_bytes(8,"little")+header+b"\x00"*4
            members={k:k+(".safetensors" if k in ("lora_adapter","optimizer") else ".json") for k in ("config","optimizer","iterator","loss","lora_adapter")}
            def old_worker_or_checkpoint(_):
                state=trainer.read(train)
                if not (checkpoints/"0000018_checkpoint.zip").exists():
                    self.assertFalse(state["stopRequested"])
                    with zipfile.ZipFile(checkpoints/"0000018_checkpoint.zip","w") as z:
                        z.writestr("checkpoint.json",json.dumps({"files":members}))
                        for k,name in members.items():z.writestr(name,adapter if k=="lora_adapter" else b"{}")
                elif state.get("checkpointTest")==test["id"]:
                    self.assertEqual(state["stepsCompleted"],18);self.assertTrue(state["stopRequested"])
                    trainer.change(train,status="stopped")
                else:self.fail("unexpected wait state")
            with patch("photo_transform.time.sleep",side_effect=old_worker_or_checkpoint),patch("photo_transform.subprocess.run",return_value=subprocess.CompletedProcess([],0)):
                prepare_checkpoint(jobs,test)
            self.assertEqual((jobs.folder(test["id"])/"checkpoint-adapter.safetensors").read_bytes(),adapter)
            self.assertEqual(jobs.read(test["id"])["checkpointSteps"],18)
            self.assertEqual(trainer.read(train)["status"],"stopped")
            with patch.object(trainer,"ensure_worker") as launch:
                self.assertTrue(trainer.resume_after_checkpoint_test(train,test["id"]))
                launch.assert_called_once()
            self.assertEqual(trainer.read(train)["status"],"queued")
            self.assertFalse(trainer.read(train)["stopRequested"])
            self.assertTrue((checkpoints/"0000018_checkpoint.zip").is_file())
            trainer.change(train,status="running",stepsCompleted=24)
            with patch.object(jobs,"ensure_worker"):
                now=jobs.queue_photo(db,source,dict(requestId="c"*32,variant="rendered",checkpointTrain=train,checkpointNow=True))
            self.assertEqual(now["checkpointTarget"],18)
            self.assertTrue(now["checkpointNow"])
            def stop_now(_):
                self.assertTrue(trainer.read(train)["stopRequested"])
                trainer.change(train,status="stopped")
            with patch("photo_transform.time.sleep",side_effect=stop_now),patch("photo_transform.subprocess.run",return_value=subprocess.CompletedProcess([],0)):
                prepare_checkpoint(jobs,now)
            self.assertEqual(jobs.read(now["id"])["checkpointSteps"],18)
            with patch.object(trainer,"ensure_worker"):self.assertTrue(trainer.resume_after_checkpoint_test(train,now["id"]))
            # Explicit owner stop must never be undone by automatic resume.
            self.assertTrue(trainer.pause_for_checkpoint_test(train,test["id"],18))
            trainer.change(train,status="stopped");trainer.stop_job(train)
            self.assertFalse(trainer.resume_after_checkpoint_test(train,test["id"]))
            db.close()

    def test_remote_checkpoint_runs_locally_without_yielding_rental(self):
        with tempfile.TemporaryDirectory() as folder:
            data=Path(folder);db=sqlite3.connect(data/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            source="a"*32;capture(db,data,source);db.commit()
            trainer=Jobs(data);train="d"*32;path=trainer.jobs/train;path.mkdir()
            atomic_json(path/"manifest.json",dict(id=train,kind="train",created=1,updated=1,status="running",executionBackend="rented",settings=dict(checkpointEvery=18),totalSteps=180,stepsCompleted=18,remoteStepsCompleted=27,trigger="test_subject",stopRequested=False))
            saved=path/"output-cloud"/"checkpoints";saved.mkdir(parents=True)
            header=json.dumps({"layer.lora_A":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}).encode()
            adapter=len(header).to_bytes(8,"little")+header+b"\x00"*4
            members={k:k+(".safetensors" if k in ("lora_adapter","optimizer") else ".json") for k in ("config","optimizer","iterator","loss","lora_adapter")}
            def save(step):
                with zipfile.ZipFile(saved/(f"{step:07d}_checkpoint.zip"),"w") as z:
                    z.writestr("checkpoint.json",json.dumps({"files":members}))
                    for k,name in members.items():z.writestr(name,adapter if k=="lora_adapter" else b"{}")
            save(18);jobs=PhotoJobs(data)
            with patch.object(jobs,"ensure_worker"):
                self.assertEqual(jobs.checkpoint_options()[0]["backend"],"rented")
                now=jobs.queue_photo(db,source,dict(requestId="b"*32,variant="raw",checkpointTrain=train,checkpointNow=True))
                nxt=jobs.queue_photo(db,source,dict(requestId="c"*32,variant="raw",checkpointTrain=train))
            self.assertEqual(now["checkpointTarget"],18);self.assertEqual(nxt["checkpointTarget"],36)
            def next_saved(_):
                save(36);trainer.change(train,stepsCompleted=36,remoteStepsCompleted=42)
            with patch("photo_transform.time.sleep",side_effect=next_saved),patch("photo_transform.subprocess.run",return_value=subprocess.CompletedProcess([],0)),patch.object(Jobs,"pause_for_checkpoint_test",side_effect=AssertionError("rented training must never yield")):
                prepare_checkpoint(jobs,now);prepare_checkpoint(jobs,nxt)
            self.assertEqual(jobs.read(now["id"])["checkpointSteps"],18)
            self.assertEqual(jobs.read(nxt["id"])["checkpointSteps"],36)
            self.assertFalse(trainer.read(train)["stopRequested"]);self.assertEqual(trainer.read(train)["status"],"running")
            db.close()

class PhotoTransport(unittest.TestCase):
    setUpClass=classmethod(test_lan.ProxyTests.setUpClass.__func__)
    call=test_lan.ProxyTests.call
    def test_rental_waiting_photo_owner_routes(self):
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
        uid="ad"*16;world=self.resident.world
        with world.lock,world.db:raw,rendered=capture(world.db,self.data,uid)

        request=json.dumps(dict(requestId="ce"*16,variant="rendered",stackMode="override",adapterStack=[])).encode()
        path='/api/roll/'+uid+'/transform'
        jobs=self.resident.photo_jobs
        with patch.object(jobs,"ensure_worker"):
            code,body=signed("POST",path,request);self.assertEqual(code,200,body)
            job=json.loads(body);rent=json.dumps(dict(jobId=job["id"],requestId="cd"*16)).encode()
            for role in ("phone","coach"):self.assertEqual(self.call(path+"-rent",body=rent,role=role)[0],401)
            code,body=self.call(path+"-rent",body=rent);self.assertEqual(code,200,body)
            j=json.loads(body);self.assertEqual(j["executionBackend"],"rented")
            code,body=signed("POST",path+"-rent",rent);self.assertEqual(code,200,body)
            self.assertEqual(json.loads(body)["photoRentalRequests"],["cd"*16])
            jobs.stop_job(j["id"])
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
        self.assertEqual(self.call('/api/lora')[0],200)
        self.assertEqual(signed('GET','/api/lora')[0],200)
        self.assertEqual(self.call('/api/lora/settings')[0],200)
        self.assertEqual(signed('GET','/api/lora/settings')[0],200)
        priority=json.dumps(dict(enabled=True)).encode()
        self.assertEqual(self.call('/api/model-work-priority',body=priority,role='phone')[0],401)
        status,body=self.call('/api/model-work-priority',body=priority);self.assertEqual(status,200)
        self.assertTrue(json.loads(body)['enabled'])
        status,body=signed('POST','/api/model-work-priority',json.dumps(dict(enabled=False)).encode())
        self.assertEqual(status,200);self.assertFalse(json.loads(body)['enabled'])

        shared=json.dumps(dict(importedLoras=[],trainedAdapterWeight=1.4)).encode()
        self.assertEqual(self.call('/api/lora/settings',body=shared)[0],200)
        self.assertEqual(signed('POST','/api/lora/settings',shared)[0],200)
        self.assertEqual(json.loads(self.call('/api/lora/settings')[1])['trainedAdapterWeight'],1.4)
        self.assertEqual(json.loads(signed('GET','/api/lora/settings')[1])['trainedAdapterWeight'],1.4)
        for role in ('phone','coach'):
            self.assertEqual(self.call('/api/lora/settings',role=role)[0],401)

        for role in ('phone','coach'):
            self.assertEqual(self.call('/api/lora',role=role)[0],401)
        browse=json.dumps(dict(url="https://huggingface.co/owner/repo")).encode()
        with patch('hf_loras.Library.discover',return_value=dict(repo="owner/repo",files=[])):
            self.assertEqual(self.call('/api/lora/browse',body=browse)[0],200)
            self.assertEqual(signed('POST','/api/lora/browse',browse)[0],200)

        # Edit the global image prompt before choosing any capture.
        global_default=dict(text="Neutral global photo and video prompt",includeTrigger=False)
        body=json.dumps(global_default).encode()
        for role in ('phone','coach'):
            self.assertEqual(self.call('/api/image-prompt',role=role)[0],401)
            self.assertEqual(self.call('/api/image-prompt',body=body,role=role)[0],401)
        self.assertEqual(signed('POST','/api/image-prompt',body)[0],200)
        self.assertEqual(json.loads(self.call('/api/image-prompt')[1]),global_default)
        self.assertEqual(json.loads(signed('GET','/api/image-prompt')[1]),global_default)
        scene_path='/api/scene-description-prompt'
        scene_default=dict(prompt="Neutral scene instruction — local owner.")
        scene_body=json.dumps(scene_default).encode()
        for role in ('phone','coach'):
            self.assertEqual(self.call(scene_path,role=role)[0],401)
            self.assertEqual(self.call(scene_path,body=scene_body,role=role)[0],401)
        self.assertEqual(signed('POST',scene_path,scene_body)[0],200)
        self.assertEqual(json.loads(self.call(scene_path)[1]),scene_default)
        self.assertEqual(json.loads(signed('GET',scene_path)[1]),scene_default)
        self.assertEqual(self.call(scene_path,body=scene_body)[0],200)

        with patch('photo_transform.PhotoJobs.ensure_worker'):
            for i,variant in enumerate(['raw','rendered']):
                data=json.dumps(dict(requestId=('b' if i==0 else 'c')*32,variant=variant)).encode()
                path='/api/roll/'+uid+'/transform'
                result=self.call(path,body=data) if i==0 else signed('POST',path,data)
                self.assertEqual(result[0],200,result[1]);job=json.loads(result[1]);self.assertEqual(job['sourceVariant'],variant)
                self.assertEqual(job['promptText'],global_default['text']);self.assertFalse(job['includeTrigger'])
                self.assertEqual(job['scenePrompt'],scene_default['prompt'] if variant=='rendered' else None)
                self.assertEqual(self.call(path,role='coach',body=data)[0],401)
            detail=json.loads(self.call('/api/roll/'+uid)[1]);self.assertTrue(detail['preRender']);self.assertEqual(len(detail['transformJobs']),2)
            trainer=Jobs(self.data);train="d"*32;folder=trainer.jobs/train;folder.mkdir()
            atomic_json(folder/"manifest.json",dict(id=train,kind="train",created=1,updated=1,status="running",settings=dict(checkpointEvery=18),totalSteps=180,stepsCompleted=11,trigger="neutral",stopRequested=False))
            detail=json.loads(self.call('/api/roll/'+uid)[1]);self.assertEqual(detail["checkpointOptions"][0]["targetSteps"],18)
            # The actual browser's query must traverse both authenticated gateways.
            work='/api/roll?work=1'
            for response in (self.call(work), signed('GET',work)):
                self.assertEqual(response[0],200,response[1])
                payload=json.loads(response[1])
                self.assertIn(uid,[v['id'] for v in payload['items']])
                self.assertEqual(len(payload['transforms']),2)
                self.assertEqual(payload['training'][0]['id'],train)
                self.assertIn('blenderPaused',payload)
            for role in (None,'phone','coach'):
                self.assertEqual(self.call(work,role=role)[0],401)
            self.assertEqual(self.call('/api/roll?work=1&unknown=1')[0],404)
            self.assertIsNone(relay.owner_route('GET','/api/roll?work=1&unknown=1'))

            checkpoint=json.dumps(dict(requestId="e"*32,variant="raw",checkpointTrain=train)).encode()
            result=signed('POST','/api/roll/'+uid+'/transform',checkpoint)
            self.assertEqual(result[0],200)
            self.assertEqual(json.loads(result[1])["checkpointTarget"],18)
            self.assertFalse(trainer.read(train)["stopRequested"])
            self.assertEqual(self.call('/api/roll/'+uid+'/transform',role='coach',body=checkpoint)[0],401)
            prompt=json.dumps(dict(text="Custom neutral prompt",includeTrigger=False)).encode()
            res=signed('POST','/api/roll/'+uid+'/prompt',prompt)
            self.assertEqual(res[0],200);self.assertEqual(json.loads(res[1])["text"],"Custom neutral prompt")
            self.assertEqual(self.call('/api/roll/'+uid+'/prompt',role='coach',body=prompt)[0],401)
            self.assertEqual(json.loads(self.call('/api/roll/'+uid)[1])["imagePrompt"]["text"],"Custom neutral prompt")
            self.assertEqual(json.loads(signed('GET','/api/image-prompt')[1])["text"],"Custom neutral prompt")
            retry=json.dumps(dict(requestId="b"*32,variant="raw")).encode()
            result=signed('POST','/api/roll/'+uid+'/transform',retry)
            self.assertEqual(result[0],200,result[1])
            self.assertEqual(json.loads(result[1])['promptText'],global_default['text'])
            fresh=json.dumps(dict(requestId="f"*32,variant="raw")).encode()
            result=signed('POST','/api/roll/'+uid+'/transform',fresh)
            self.assertEqual(result[0],200,result[1]);self.assertEqual(json.loads(result[1])['promptText'],"Custom neutral prompt")
            # The opened result's frozen settings cross the actual signed relay,
            # not the list view, and use no later global prompt defaults.
            finished=json.loads(result[1]);jobs=self.resident.photo_jobs
            Image.new("RGB",(finished["width"],finished["height"]),"green").save(jobs.folder(finished["id"])/"result.png")
            publish(jobs,jobs.read(finished["id"]))
            code,proof=signed("GET","/api/roll/"+finished["id"])
            self.assertEqual(code,200);proof=json.loads(proof)["inferenceProvenance"]
            self.assertEqual(proof,json.loads(self.call("/api/roll/"+finished["id"])[1])["inferenceProvenance"])
            self.assertEqual(proof["stages"][0]["prompt"],"Custom neutral prompt")
            self.assertEqual(self.call('/api/roll/'+uid+'/delete',role='coach',body=b'{}')[0],401)
            result=signed('POST','/api/roll/'+uid+'/delete',b'{}')
            self.assertEqual(result[0],200);self.assertEqual(json.loads(result[1])["status"],"deleted")
            self.assertEqual(json.loads(result[1])["variant"],"rendered")
            self.assertFalse(json.loads(result[1])["captureRemoved"])
            self.assertEqual(signed('GET','/api/roll/'+uid+'/raw'),(200,raw))
            self.assertEqual(signed('GET','/api/roll/'+uid+'/master')[0],404)
            self.assertEqual(signed('POST','/api/roll/'+uid+'/delete',b'{}')[0],200)
            self.assertEqual(signed('GET','/api/roll/'+uid+'/raw'),(200,raw))
            result=signed('POST','/api/roll/'+uid+'/delete',b'{"variant":"raw"}')
            self.assertTrue(json.loads(result[1])["captureRemoved"])
            self.assertEqual(signed('GET','/api/roll/'+uid)[0],404)

class HistoricalSelectionTests(unittest.TestCase):
    def test_explicit_historical_checkpoint_from_saved_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);jobs=PhotoJobs(p);trainer=Jobs(p);train="f"*32
            folder=trainer.jobs/train;folder.mkdir()
            atomic_json(folder/"manifest.json",dict(id=train,kind="train",status="complete",trigger="fixture"))
            with patch("photo_transform.checkpoints",return_value=[(18,None,None),(54,None,None),(90,None,None)]):
                self.assertEqual(jobs.checkpoint_selection(trainer,train,True,54),(54,"fixture"))
                with self.assertRaises(ValueError):jobs.checkpoint_selection(trainer,train,True,53)
                self.assertEqual(jobs.checkpoint_selection(trainer,train,False,54),(54,"fixture"))

class WorkProgressTests(unittest.TestCase):
    def test_video_frame_and_current_denoise_progress(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            jobs=PhotoJobs(Path(tmp));key="e"*32;folder=jobs.jobs/key;folder.mkdir()
            generated=folder/"generated";generated.mkdir()
            now=time.time()
            for i in range(3):
                f=generated/f"{i:06d}.png";f.write_bytes(b"frame")
                os.utime(f,(now-150+i*60,now-150+i*60))
            (folder/"run.log").write_text("5/5 [01:00]\nFRAME 3/24\n2/5 [00:30]\n")
            j=dict(id=key,kind="transform",status="running",transformKind="video",frames=24,totalSteps=24)
            x=jobs.describe(j)
            self.assertEqual(x["stepsCompleted"],3)
            self.assertEqual((x["workProgress"]["framesCompleted"],x["workProgress"]["framesTotal"]),(3,24))
            self.assertEqual((x["workProgress"]["denoiseCompleted"],x["workProgress"]["denoiseTotal"]),(2,5))
            self.assertEqual(x["workProgress"]["secondsPerFrame"],60)
            self.assertGreater(x["workProgress"]["etaSeconds"],0)
