import unittest
from retained_compute_benchmark import stopped
class ProviderStatus(unittest.TestCase):
 def test_stopped_alias_needs_intent_and_actual(self):
  for actual in ("stopped","exited"):
   self.assertTrue(stopped(dict(actual_status=actual,cur_state="stopped",intended_status="stopped")))
  for row in (dict(actual_status="exited",cur_state="stopped",intended_status="running"),dict(actual_status="running",cur_state="stopped",intended_status="stopped"),dict(actual_status="exited",cur_state="offline",intended_status="stopped")):
   self.assertFalse(stopped(row))
