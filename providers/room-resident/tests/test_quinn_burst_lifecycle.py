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
 def test_invalid(self):
  with self.assertRaises(ValueError):desired_for({},-1,False,"running")
if __name__=="__main__":unittest.main()
