import unittest
from quinn_burst_remote import _can_relaunch
class Relaunch(unittest.TestCase):
 def test_proven_post_ready(self):
  mode={'burst':'b'};p={'burst':'b','runningEpoch':2,'launchId':'1','at':3}
  q={'burst':'b','runningEpoch':2,'launchId':'1','qualifiedAt':4}
  self.assertTrue(_can_relaunch(p,q,mode,2,10))
  self.assertFalse(_can_relaunch(p,None,mode,2,10))
  self.assertFalse(_can_relaunch(p,{**q,'launchId':'wrong'},mode,2,10))
  self.assertFalse(_can_relaunch({**p,'recoverySaved':10},q,mode,2,10))
  self.assertTrue(_can_relaunch({**p,'recoverySaved':10},q,mode,2,11))
  self.assertTrue(_can_relaunch(p,None,mode,3,10))
if __name__=='__main__':unittest.main()
