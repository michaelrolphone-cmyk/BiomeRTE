import json,tempfile,unittest
from pathlib import Path
from world import World
import camera_roll as roll
from copy import deepcopy

class Recording(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.path=Path(self.tmp.name)/'room.sqlite'
  self.w=World(self.path,100,portrait=True)
  self.addCleanup(lambda:self.w.db.close())
  self.w.autonomous_resident=True
  self.w.s['phoneHeld']=True

 def test_video_records_actual_concurrent_movement(self):
  w=self.w
  uid=w.begin(dict(action='video',target='front',seconds=4),100,resident=True)
  self.assertIsNone(w.s['activity'])
  o=w.observe(100);self.assertEqual(o['recording']['id'],uid);self.assertIn('walk',o['available'])
  for i in range(1,21):w.tick(100+i/20)
  move=w.begin(dict(action='walk',target='vanity'),101,resident=True)
  self.assertEqual(w.s['activity']['id'],move)
  for i in range(21,81):w.tick(100+i/20)
  recipe=json.loads(w.db.execute('SELECT recipe FROM renders WHERE id=?',(uid,)).fetchone()[0])
  self.assertEqual(recipe['frames'],96);self.assertEqual(len(recipe['timeline']),96)
  state=deepcopy(recipe['state']);frames=[]
  for delta in recipe['timeline']:
   for k in delta['remove']:state.pop(k,None)
   state.update(delta['set']);frames.append(deepcopy(state))
  self.assertEqual(frames[0]['action'],'wait')
  self.assertIn('walk',{f['action'] for f in frames})
  self.assertGreater(len({round(f['x'],4) for f in frames}),1)
  self.assertNotEqual(frames[24]['progress'],frames[45]['progress'])
  self.assertEqual(w.db.execute('SELECT status FROM renders WHERE id=?',(uid,)).fetchone()[0],'queued')
  self.assertIsNone(w.db.execute('SELECT image FROM photos WHERE id=?',(uid,)).fetchone()[0])
  self.assertNotEqual(w.s.get('photoId'),uid)
  self.assertNotIn('residentRecording',w.s)
  self.assertEqual(w.s['lastRecording']['frames'],96)

 def test_start_while_body_active_and_partial_shutdown(self):
  w=self.w
  move=w.begin(dict(action='walk',target='vanity'),100,resident=True)
  self.assertIn('video',w.observe(100.1)['available'])
  uid=w.begin(dict(action='video',target='rear',seconds=4),100.1,resident=True)
  self.assertEqual(w.s['activity']['id'],move)
  w.tick(101.1)
  with w.db:w.persist()
  saved=len(w.s['residentRecording']['timeline'])
  self.assertGreater(saved,1)
  w.db.close()
  self.w=World(self.path,150,portrait=True)
  recipe=json.loads(self.w.db.execute('SELECT recipe FROM renders WHERE id=?',(uid,)).fetchone()[0])
  self.assertEqual(recipe['frames'],saved)
  self.assertTrue(recipe['interrupted'])
  self.assertFalse(self.w.s.get('residentRecording'))

 def test_legacy_exposure_remains_unchanged(self):
  recipe=roll.exposure(dict(clock=30),dict(action='video',target='front',seconds=3),None,[])
  self.assertNotIn('timeline',recipe);self.assertEqual(recipe['frames'],72)
