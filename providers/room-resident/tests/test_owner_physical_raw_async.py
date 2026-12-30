import unittest
from types import SimpleNamespace
from owner_raw_touch import OwnerRawTouch
def ev(phase,t=0):
 return dict(phase=phase,id=1,x=417,y=738,t=t,pressure=.5)
class PhysicalOwner(unittest.TestCase):
 def setUp(self):
  self.q=OwnerRawTouch();self.q.attach("usb")
  self.w=SimpleNamespace(s={"paused":True},device=SimpleNamespace(session="usb",live_observation=lambda:True,ui={"device":"physical","physical":True,"rawTouch":True,"sensitive":True,"blocked":"unavailable","width":1280,"height":720,"rotation":1}))
 def send(self,*events,protected=False,display=None,gesture="g"):
  self.q.submit(self.w,dict(tab="t",gesture=gesture,view="owner-public-display",events=list(events),display=display or {"width":720,"height":1600}),False,protected)
 def take(self):
  return self.q.take("usb")["batches"][0]
 def ack(self,b,ok=True):
  self.assertTrue(self.q.receipt("usb",b["batchId"],ok))
 def test_unpaired_public_touches_keep_display_geometry_and_order(self):
  self.send(ev("down"));a=self.take()
  self.assertEqual(a["display"],[720,1600,-1]);self.assertTrue(a["physical"])
  self.send(ev("move",90),ev("up",180))
  self.assertFalse(self.q.request_return());self.assertFalse(self.q.return_ready())
  self.ack(a);b=self.take();self.assertEqual([e["phase"] for e in b["events"]],["move","up"])
  self.ack(b);self.assertTrue(self.q.return_ready());self.ack(b)
 def test_actual_protection_or_wrong_owner_not_admitted(self):
  with self.assertRaises(ValueError):self.send(ev("down"),protected=True)
  self.w.device.ui["blocked"]="authentication"
  with self.assertRaises(ValueError):self.send(ev("down"))
  self.w.device.ui["blocked"]="unavailable";self.w.s["paused"]=False
  with self.assertRaises(ValueError):self.send(ev("down"))
 def test_open_contact_cancel_after_accepted_samples(self):
  self.send(ev("down"));a=self.take();self.send(ev("move",10))
  self.assertFalse(self.q.request_return())
  self.ack(a);b=self.take();self.assertEqual(b["events"][0]["phase"],"move");self.ack(b)
  c=self.take();self.assertEqual(c["events"][0]["phase"],"cancel");self.ack(c);self.assertTrue(self.q.return_ready())
 def test_failed_gesture_does_not_delete_next_independent_press(self):
  self.send(ev("down"));a=self.take();self.send(ev("up",10))
  self.send(ev("down",20),ev("up",30),gesture="g2")
  self.ack(a,False);b=self.take()
  self.assertEqual([e["phase"] for e in b["events"]],["down","up"])
  self.assertEqual(b["gesture"],"g2");self.ack(b)
 def test_transport_loss_never_replays(self):
  self.send(ev("down"));a=self.take();self.send(ev("move",10));self.q.request_return()
  self.ack(a,False);self.assertTrue(self.q.return_ready());self.assertFalse(self.q.queue)
if __name__=="__main__":unittest.main()
