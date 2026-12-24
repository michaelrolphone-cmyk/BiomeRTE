import json,unittest
import resident_wire_compact as c
import brain

class CompactWire(unittest.TestCase):
 def fixture(self):
  rows=[dict(id=('%032x'%i),status='queued',kind='video',fps=24,width=1080,height=1920,
          frames=96,framesCompleted=0,syncedToPhone=False,queuePosition=i,optional=i if i%2 else None) for i in range(1,37)]
  rows[5].pop('optional')
  return {'mediaCatalog':{'pendingCaptures':rows,'syncedFiles':[{'file':'real.mp4','lens':'front','capturedAt':1}]},
          'actionFeedback':[dict(kind='action result',action='ring_light',confidence='observed',physicalEffect={'status':'unchanged','measured':['ringLight'],'changes':{}}) for _ in range(5)],
          'available':{'phone':['tap','type'],'video':['front','rear']},'conversation':[{'from':'owner','text':'a distinct voice'},{'from':'resident','text':'another voice'}]}
 def test_lossless_wire_and_tables_no_dropped_rows(self):
  obs=self.fixture();packed=c.compact(obs)
  self.assertEqual(c.expand(packed),obs)
  self.assertLess(c.size(packed),c.size(obs))
  self.assertIn('physicalEffectCommon',packed)
  self.assertEqual(packed['available'],obs['available']);self.assertEqual(packed['conversation'],obs['conversation'])
  self.assertEqual(len(c.expand(packed)['mediaCatalog']['pendingCaptures']),36)
  self.assertNotIn('optional',c.expand(packed)['mediaCatalog']['pendingCaptures'][5])
 def test_exact_distinct_types_and_literals(self):
  raw=[{'flag':False,'literal':{'$table':'text'}},{'flag':0,'literal':{'$literal':'text'}}]*12
  result=c.unpack(c.pack(raw))
  self.assertEqual(json.dumps(result,sort_keys=True),json.dumps(raw,sort_keys=True))
 def test_wire_changes_no_canonical_observation_or_response_contract(self):
  ctx=self.fixture();ctx['thinkingDepth']='quick';body={'model':'neutral','response_format':{'type':'json_schema'}}
  body,canonical=brain.resident_wire(body,'Neutral persona',ctx,[])
  packed=json.loads(body['messages'][-1]['content'])
  self.assertEqual(c.expand(packed)['available'],ctx['available'])
  self.assertEqual(c.expand(packed)['mediaCatalog'],ctx['mediaCatalog'])
  self.assertEqual(canonical['mediaCatalog'],ctx['mediaCatalog'])
  self.assertEqual(body['response_format'],{'type':'json_schema'})
