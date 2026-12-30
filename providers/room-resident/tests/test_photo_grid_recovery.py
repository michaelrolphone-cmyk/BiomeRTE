import unittest,tempfile,sqlite3,json
from pathlib import Path
from PIL import Image
import auto_media_pipeline,camera_roll,inference_provenance,remote_photo
from photo_transform import PhotoJobs,local_photo_grid,local_photo_inputs,output_photo_rgb,publish,recover_saved_local_dimensions

class PhotoGridRecovery(unittest.TestCase):
 def test_grid_and_exact_aspect_output(self):
  self.assertEqual(local_photo_grid(776,1280),(768,1280))
  self.assertEqual(local_photo_grid(1024,576),(1024,576))
  job={"width":776,"height":1280,"executionBackend":"local"}
  im=Image.new("RGB",(768,1280),(25,40,60))
  with self.assertRaises(ValueError):output_photo_rgb(im,job)
  out,fit=output_photo_rgb(im,{**job,"inferenceWidth":768,"inferenceHeight":1280,"inferenceGrid":16})
  self.assertEqual(out.size,(776,1280));self.assertEqual(fit["method"],"aspect-preserving-center-crop")
  with self.assertRaises(ValueError):output_photo_rgb(Image.new("RGB",(752,1280)),job,legacy_grid_recovery=True)
  with self.assertRaises(ValueError):output_photo_rgb(im,{**job,"executionBackend":"rented"},legacy_grid_recovery=True)
 def test_prepares_all_model_inputs_without_replacing_source(self):
  with tempfile.TemporaryDirectory() as tmp:
   class J:
    def change(self,key,**kwargs):self.receipt=kwargs
   j=J();p=Path(tmp);src=p/"input.jpg"
   Image.new("RGB",(776,1280),(1,2,3)).save(src)
   for name in ("depth.png","pose.png"):Image.new("RGB",(776,1280),(1,2,3)).save(p/name)
   original=src.read_bytes()
   u,inputs=local_photo_inputs(j,dict(id="a",width=776,height=1280),p,src,controls=True)
   self.assertEqual((u["width"],u["height"]),(768,1280));self.assertEqual(src.read_bytes(),original)
   for f in inputs.values():
    with Image.open(f) as im:self.assertEqual(im.size,(768,1280))
   self.assertEqual(j.receipt,{"inferenceWidth":768,"inferenceHeight":1280,"inferenceGrid":16})
 def test_real_saved_result_finalization_uses_existing_job(self):
  with tempfile.TemporaryDirectory() as tmp:
   data=Path(tmp);j=PhotoJobs(data);key="1"*32;source="2"*32;p=j.jobs/key;p.mkdir()
   db=sqlite3.connect(data/"room.sqlite")
   db.executescript("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT);CREATE TABLE renders(id TEXT PRIMARY KEY,created REAL,recipe TEXT,status TEXT,completed INTEGER,phone INTEGER);")
   db.execute("INSERT INTO renders VALUES(?,1,'{}','ready',1,0)",(source,));db.commit();db.close()
   job=dict(id=key,status="failed",error="ValueError: Unexpected MFLUX output dimensions",executionBackend="local",width=776,height=1280,sourceCaptureId=source,sourceVariant="rendered",model="Z-Image Turbo 4-bit",lens="follow",created=2.,seed=42,steps=9,totalSteps=5,strength=.45)
   (p/"manifest.json").write_text(json.dumps(job));Image.new("RGB",(776,1280)).save(p/"input.jpg");Image.new("RGB",(768,1280)).save(p/"result.png")
   old=(p/"result.png").read_bytes()
   (p/"run.log").write_text("WARNING: Width and height should be multiples of 16. Rounding down.\n100%|##########| 5/5 [00:01<00:00, 1.0it/s]\nINFO: Image saved successfully at: "+str(p/"result.png")+"\n")
   (p/"inference-execution.json").write_text(json.dumps({"jobId":key,"executions":[{"jobId":key,"backend":"local","width":776,"height":1280,"seed":42,"configuredSteps":9,"strength":.45}]}))
   final=recover_saved_local_dimensions(j,key);self.assertEqual(final["status"],"complete");self.assertEqual(final["resultId"],key)
   self.assertEqual((p/"result.png").read_bytes(),old)
   with Image.open(data/"Gallery"/(key+".jpg")) as im:self.assertEqual(im.size,(776,1280))
   db=sqlite3.connect(data/"room.sqlite");recipe=json.loads(db.execute("SELECT recipe FROM renders WHERE id=?",(key,)).fetchone()[0]);self.assertEqual(recipe["sourceCaptureId"],source);self.assertTrue(recipe["outputRecoveredWithoutInference"]);self.assertEqual(db.execute("SELECT count(*) FROM renders").fetchone()[0],2)
   self.assertEqual(recover_saved_local_dimensions(j,key)["status"],"complete")


class StillPublication(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data=Path(tmp.name)
        self.jobs=PhotoJobs(self.data)
        self.key="3"*32
        self.source="4"*32
        self.path=self.jobs.jobs/self.key
        self.path.mkdir()
        self.db=sqlite3.connect(self.data/"room.sqlite")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)")
        camera_roll.init(self.db)
        self.error="ValueError: Unexpected MFLUX output dimensions"
        source=dict(kind="photo",autoPipelineJob=self.key,autoPipelineError=self.error,autoPipelineQueued=True)
        with self.db:
            self.db.execute("INSERT INTO photos VALUES(?,?,'owner-view')",(self.source,b"original"))
            self.db.execute("INSERT INTO renders(id,created,recipe,status,completed) VALUES(?,1,?,'ready',1)",(self.source,json.dumps(source)))
        self.job=dict(id=self.key,status="running",executionBackend="local",width=1280,height=776,
                      autoPipeline=True,sourceCaptureId=self.source,sourceVariant="rendered",
                      model="Z-Image Turbo 4-bit",lens="room",created=2.,seed=42,steps=9,
                      totalSteps=5,strength=.45,prompt="A neutral room")
        (self.path/"manifest.json").write_text(json.dumps(self.job))
        Image.new("RGB",(1280,776)).save(self.path/"input.jpg")
        self.output=self.path/"result.png"
        Image.new("RGB",(1280,768)).save(self.output)
        self.original=self.output.read_bytes()

    def published(self):
        result=json.loads(self.db.execute("SELECT recipe FROM renders WHERE id=?",(self.key,)).fetchone()[0])
        with Image.open(self.data/"Gallery"/(self.key+".jpg")) as im:
            self.assertEqual(im.size,(1280,776))
        self.assertEqual(self.output.read_bytes(),self.original)
        self.assertEqual(result["sourceCaptureId"],self.source)
        stage=result["inferenceProvenance"]["stages"][0]
        self.assertEqual((stage["width"],stage["height"]),(1280,768))
        self.assertEqual(stage["dimensionFit"],result["dimensionFit"])
        return stage

    def test_grid_keeps_worker_evidence(self):
        model="/models--org--z-image/snapshots/"+"f"*40
        aligned,_=local_photo_inputs(self.jobs,self.job,self.path,self.path/"input.jpg")
        inference_provenance.capture_local_execution(self.path,aligned,model,[],"/missing/python")
        publish(self.jobs,self.job)
        self.assertEqual(self.published()["baseRevision"],"f"*40)

    def test_retry_publishes_saved_pixels_once_without_log_wording(self):
        model="/models--org--z-image/snapshots/"+"e"*40
        inference_provenance.capture_local_execution(self.path,self.job,model,[],"/missing/python")
        self.jobs.change(self.key,status="failed",error=self.error,inferenceMs=3200.)
        for _ in range(2):
            with self.db:
                self.assertTrue(auto_media_pipeline.retry(self.db,self.data,self.source))
        source=json.loads(self.db.execute("SELECT recipe FROM renders WHERE id=?",(self.source,)).fetchone()[0])
        self.assertEqual(source["autoPipelineJob"],self.key)
        self.assertNotIn("autoPipelineError",source)
        self.assertEqual(self.published()["baseRevision"],"e"*40)
        self.assertEqual(self.db.execute("SELECT count(*) FROM renders").fetchone()[0],2)

    def test_downloaded_grid_requires_matching_receipt_and_pixels(self):
        self.job=self.jobs.change(self.key,executionBackend="rented")
        manifest=remote_photo.make_manifest(self.path,self.job,None)[0]
        path=self.path/"photo-manifest.json"
        path.write_text(json.dumps(manifest))
        receipt=dict(manifestSHA256=remote_photo.digest(path),baseRevision=remote_photo.BASE_REVISION,
                     controlRevision=None,layers=[],backend="rented-cuda",requestedResolution=[1280,776],
                     resolution=[1280,768],bytes=len(self.original),resultSHA256=remote_photo.digest(self.output))
        for invalid in [dict(requestedResolution=[1280,768]),dict(resolution=[1280,752]),dict(resultSHA256="a"*64)]:
            with self.assertRaises(ValueError):
                remote_photo.verify_receipt(self.path,manifest,dict(receipt,**invalid),self.output)
        (self.path/"remote-photo-receipt.json").write_text(json.dumps(receipt))
        remote_photo.recover_result(self.jobs,self.job)
        publish(self.jobs,self.job)
        self.assertEqual(self.published()["baseRevision"],remote_photo.BASE_REVISION)

    def test_missing_optional_command_only_accepts_matching_source(self):
        self.jobs.change(self.key,status="failed",error=self.error,inferenceMs=3200.)
        source=self.data/"Gallery"/(self.source+".jpg")
        source.write_bytes(b"another source")
        with self.assertRaisesRegex(ValueError,"input differs"):
            recover_saved_local_dimensions(self.jobs,self.key)
        source.write_bytes((self.path/"input.jpg").read_bytes())
        recover_saved_local_dimensions(self.jobs,self.key)
        self.assertIsNone(self.published()["baseRevision"])

    def test_damaged_saved_image_allows_normal_owner_retry(self):
        self.jobs.change(self.key,status="failed",error=self.error,inferenceMs=3200.)
        (self.data/"Gallery"/(self.source+".jpg")).write_bytes((self.path/"input.jpg").read_bytes())
        self.output.write_bytes(self.original[:25])
        with self.db:
            self.assertTrue(auto_media_pipeline.retry(self.db,self.data,self.source))
        source=json.loads(self.db.execute("SELECT recipe FROM renders WHERE id=?",(self.source,)).fetchone()[0])
        self.assertNotEqual(source["autoPipelineJob"],self.key)
        self.assertEqual(self.jobs.read(self.key)["status"],"failed")
        self.assertFalse((self.data/"Gallery"/(self.key+".jpg")).exists())

if __name__=="__main__":unittest.main()
