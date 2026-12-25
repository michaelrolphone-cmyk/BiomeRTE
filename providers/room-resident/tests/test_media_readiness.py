import pathlib,tempfile,unittest,json
import camera_roll as roll,brain,resident_experience
from world import World
SOURCE='a'*32
FINAL='b'*32
class MediaReadiness(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.p=pathlib.Path(self.tmp.name)
  self.w=World(self.p/'room.sqlite',10,portrait=True,silk=True)
  self.w.autonomous_resident=True
 def tearDown(self):
  self.w.db.close();self.tmp.cleanup()
 def row(self,uid=SOURCE,status='queued',phone=0,completed=0,**plan):
  defaults=dict(kind='video',lens='front',frames=96,fps=24,width=1080,height=1920)
  defaults.update(plan)
  self.w.db.execute("INSERT INTO photos VALUES(?,?,?)",(uid,None,"renderer"))
  self.w.db.execute("INSERT INTO renders(id,created,recipe,status,phone,completed) VALUES(?,?,?,?,?,?)",(uid,10,json.dumps(defaults),status,phone,completed))
 def status(self,uid=SOURCE):
  return self.w.query_media_status(uid)
 def update(self,uid=SOURCE,**kw):
  self.w.db.execute("UPDATE renders SET "+','.join(k+'=?' for k in kw)+" WHERE id=?",(*kw.values(),uid))
 def manifest(self,status,**values):
  p=self.p/'Gallery'/'.mflux-transforms'/'jobs'/FINAL
  p.mkdir(parents=True,exist_ok=True)
  (p/'manifest.json').write_text(json.dumps(dict(id=FINAL,sourceCaptureId=SOURCE,status=status,transformKind='video',frames=96,**values)))
 def test_actual_ray_then_sync_then_ready(self):
  self.row()
  self.assertEqual(self.status()['receiptStatus'],'processing')
  self.assertEqual(self.status()['rayRender']['status'],'queued')
  self.update(status='rendering',completed=12)
  self.assertEqual(self.status()['rayRender']['framesCompleted'],12)
  self.update(status='ready',completed=96)
  self.assertEqual(self.status()['processingStage'],'phone sync')
  self.assertEqual(self.status()['receiptStatus'],'processing')
  self.update(phone=1)
  self.assertEqual(self.status()['receiptStatus'],'ready')
  self.assertEqual(self.status()['file'],SOURCE+'.mp4')
 def test_final_inference_and_sync_require_actual_final_identity(self):
  self.row(autoPipelineJob=FINAL)
  self.assertEqual(self.status(FINAL)['sourceCaptureId'],SOURCE)
  self.update(status='ready',completed=96,phone=1)
  self.manifest('waiting',stepsCompleted=0,totalSteps=96)
  self.assertEqual(self.status()['processingStage'],'final inference')
  self.assertEqual(self.status()['receiptStatus'],'processing') # source synced is insufficient
  self.assertEqual(self.status()['finalInference']['status'],'waiting')
  self.manifest('running',stepsCompleted=8,totalSteps=96)
  self.assertEqual(self.status()['finalInference']['stepsCompleted'],8)
  self.row(FINAL,status='ready',completed=96,pipelineFinal=True,sourceCaptureId=SOURCE)
  self.assertEqual(self.status()['processingStage'],'phone sync')
  self.assertEqual(self.status(FINAL)['sourceCaptureId'],SOURCE)
  self.update(FINAL,phone=1)
  self.assertEqual(self.status()['file'],FINAL+'.mp4')
  self.assertEqual(self.status()['receiptStatus'],'ready')
  self.assertEqual(roll.synced_filename(self.w.db,SOURCE),FINAL+'.mp4')
 def test_ray_failure_and_final_inference_failure_are_distinct(self):
  self.row(autoPipelineJob=FINAL,status='failed')
  self.update(error='Ray fault')
  self.assertEqual((self.status()['receiptStatus'],self.status()['processingStage']),('failed','ray render'))
  self.update(status='ready',completed=96,error='')
  self.manifest('failed',stepsCompleted=2,totalSteps=96)
  self.assertEqual((self.status()['receiptStatus'],self.status()['processingStage']),('failed','final inference'))
 def test_receipts_observed_once_and_survive_restart(self):
  self.row()
  roll.tracked_media(self.w.db,SOURCE)
  self.w.tick(11);self.w.tick(12)
  self.update(status='rendering',completed=3)
  self.w.tick(13)
  self.update(completed=6)
  self.w.tick(14)
  self.w.db.commit();self.w.db.close();self.w=World(self.p/'room.sqlite',15,portrait=True,silk=True);self.w.autonomous_resident=True
  self.w.tick(16)
  self.update(status='ready',completed=96)
  self.w.tick(17)
  self.update(phone=1);self.w.tick(18)
  events=[e for e in resident_experience.review(self.w.db,0,100000)['events'] if e.get('kind')=='media processing receipt']
  self.assertEqual([e['mediaReceipt']['processingStage'] for e in events],['ray render','ray render','phone sync','complete'])
  self.assertEqual(events[-1]['mediaReceipt']['receiptStatus'],'ready')
 def test_media_query_available_during_independent_body_action(self):
  self.row();self.w.s['phoneHeld']=True
  op=self.w.begin(dict(action='wait',seconds=20),11,resident=True)
  obs=self.w.observe(11)
  self.assertIn('text',obs['available'])
  self.assertIn('media_status',obs['available'])
  self.assertIn('video',obs['available'])
  obs.update(thinkingDepth='quick',thoughtLane=1,resourceBudget={'capacity':32768})
  body,_,ctx,_=brain.resident_payload(dict(model='local',vision=False,personality=''),obs,None,None,None,'local',None)
  variants=body['response_format']['json_schema']['schema']['properties']['operation']['oneOf']
  self.assertTrue(any('media_status' in v['properties']['action']['enum'] for v in variants))
  self.assertEqual(self.status()['receiptStatus'],'processing')
  self.assertEqual(self.w.s['activity']['id'],op)
  self.assertEqual(self.w.db.execute('SELECT count(*) FROM renders').fetchone()[0],1)
 def test_latest_recording_and_catalog_progress_are_live(self):
  self.row(autoPipelineJob=FINAL,status='ready',completed=96)
  self.w.s.update(lastRecording=dict(id=SOURCE,status='queued'),photoId=SOURCE)
  self.manifest('running',stepsCompleted=14,totalSteps=96)
  obs=self.w.observe(11)
  self.assertEqual(obs['lastRecording']['status'],'processing')
  self.assertEqual(obs['lastRecording']['mediaReceipt']['finalInference']['stepsCompleted'],14)
  self.assertEqual(obs['latestMedia']['mediaReceipt']['finalCaptureId'],FINAL)
  self.assertIn(SOURCE,[x['sourceCaptureId'] for x in obs['mediaCatalog']['pendingCaptures']])
  self.row(FINAL,status='ready',completed=96,pipelineFinal=True,sourceCaptureId=SOURCE)
  pending=roll.resident_pending(self.w.db,self.p)
  self.assertTrue(any(x['sourceCaptureId']==SOURCE and x['processingStage']=='phone sync' for x in pending))
  self.update(FINAL,phone=1)
  obs=self.w.observe(12)
  self.assertEqual(obs['lastRecording']['status'],'ready')
  self.assertEqual(obs['latestMedia']['mediaReceipt']['file'],FINAL+'.mp4')
  self.assertTrue(any(x['file']==FINAL+'.mp4' and x['sourceCaptureId']==SOURCE for x in obs['mediaCatalog']['syncedFiles']))
 def test_no_invented_receipt_for_unknown_id(self):
  with self.assertRaises(ValueError):self.status()
if __name__=='__main__':unittest.main()
