import unittest,tempfile,sqlite3,json
from pathlib import Path
from PIL import Image
from photo_transform import PhotoJobs,local_photo_grid,local_photo_inputs,output_photo_rgb,recover_saved_local_dimensions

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
if __name__=="__main__":unittest.main()
