import unittest
from quinn_burst_lifecycle import desired_for
class Tests(unittest.TestCase):
 def test_idle_drain_and_hysteresis(self):
  m={"enabled":True,"threshold":30}
  self.assertEqual(desired_for(m,0,False,"running"),"stopped")
  self.assertIsNone(desired_for(m,0,True,"running"))
  self.assertIsNone(desired_for(m,29,False,"stopped"))
  self.assertEqual(desired_for(m,30,False,"stopped"),"running")
  self.assertIsNone(desired_for(m,1,False,"running"))
  self.assertEqual(desired_for({"enabled":False},31,False,"running"),"stopped")
  self.assertIsNone(desired_for({"enabled":False},31,True,"running"))
 def test_final_tail_only_on_proven_completion(self):
  m={"enabled":True,"threshold":30,"finalBatch":"resume"}
  self.assertIsNone(desired_for(m,4,False,"stopped"))
  self.assertEqual(desired_for(m,4,False,"stopped",producer_complete=True),"running")
  self.assertEqual(desired_for(m,0,False,"stopped",producer_complete=True),"stopped")
  self.assertIsNone(desired_for(m,4,True,"stopped",producer_complete=True))
  self.assertIsNone(desired_for({"enabled":True,"threshold":30},4,False,"stopped",producer_complete=True))
 def test_section_batch_hold_precedes_threshold(self):
  m={"enabled":True,"threshold":30,"finalBatch":"resume"}
  self.assertIsNone(desired_for(m,60,False,"stopped",section_complete=False))
  self.assertEqual(desired_for(m,20,False,"stopped",section_complete=True),"running")
  self.assertEqual(desired_for(m,0,False,"running",section_complete=True),"stopped")
  self.assertEqual(desired_for(m,30,False,"stopped"),"running")
 def test_rejected_start_reconciles_actual_stopped_without_provider_mutation(self):
  import tempfile,json
  from pathlib import Path
  from unittest.mock import patch,MagicMock
  import quinn_burst_lifecycle as l
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);path=p/'run';path.mkdir()
   m={'enabled':True,'lease':12,'threshold':30}
   req={'id':'x','desired':'running','instanceId':12};op={**req,'outcome':'rejected','providerStatus':409}
   (path/'compute-control.json').write_text(json.dumps(req));(path/'compute-operation.json').write_text(json.dumps(op))
   lease=MagicMock();row={'id':12,'retainDisk':True,'computeState':'starting'};inst={'id':12,'actual_status':'exited','intended_status':'stopped','cur_state':'stopped'}
   with patch.object(l.vast,'Lease',return_value=lease),patch.object(l,'_check',return_value=row),patch.object(l,'_instance',return_value=inst),patch.object(l,'save_compute_state') as save,patch.object(l,'change_compute') as change:
    self.assertEqual(l.reconcile(p,path,m,33,True),'blocked')
    save.assert_called_once_with(lease,inst,'stopped');change.assert_not_called()
   self.assertFalse((path/'compute-control.json').exists())
   self.assertEqual(json.loads((path/'compute-operation.json').read_text()),op)
 def test_invalid(self):
  with self.assertRaises(ValueError):desired_for({},-1,False,"running")
if __name__=="__main__":unittest.main()
