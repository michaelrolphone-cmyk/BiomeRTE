"""Authenticated production route; no connected device or external app."""
import http.client,io,json,struct,tempfile,threading,time,unittest
from pathlib import Path
from PIL import Image
import server
class PhysicalOwnerHTTP(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
  self.r=server.Resident(Path(tmp.name));self.addCleanup(self.r.world.db.close)
  self.http=server.Server(self.r,0);self.addCleanup(self.http.server_close);self.addCleanup(self.http.shutdown);self.addCleanup(self.r.stop.set)
  threading.Thread(target=self.http.serve_forever,daemon=True).start()
  self.session_conn=self.call("phone","/api/handset/session",dict(device="physical"),raw=True);self.assertEqual(self.session_conn.read(1),b"1");self.session=self.session_conn.getheader("X-Handset-Session")
  self.ui=dict(device="physical",physical=True,bridgeInstance="a"*32,package="android",view="b"*64,surface="c"*64,width=720,height=1600,rotation=0,sensitive=True,blocked="unavailable",nodes=[],rawTouch=True,frameSequence=1,capturedAt=time.time(),sessionId=self.session,captureState="transition")
  meta=json.dumps(self.ui).encode();r=self.request("phone","/api/handset",struct.pack("!I",len(meta))+meta,"application/x-room-android");self.assertEqual(r.status,200);r.read()
 def request(self,role,path,body=None,mime="application/json"):
  c=http.client.HTTPConnection(*self.http.server_address,timeout=8);self.addCleanup(c.close)
  c.request("POST" if body is not None else "GET",path,body,{"Authorization":"Bearer "+self.r.keys[role],"Content-Type":mime})
  return c.getresponse()
 def call(self,role,path,data=None,raw=False):
  r=self.request(role,path,None if data is None else json.dumps(data).encode())
  if raw:return r
  self.assertEqual(r.status,200,(path,r.status));b=r.read();return json.loads(b) if b else {}
 def touch(self,phase,t):
  return self.call("owner","/api/phone-control",dict(rawTouch=True,tab="tab",gesture="gesture",view="owner-public-display",display=dict(width=720,height=1600),events=[dict(phase=phase,id=1,x=417,y=738,t=t,pressure=.5)]))
 def take(self):return self.call("phone","/api/handset/raw-touch",dict(sessionId=self.session))["batches"][0]
 def ack(self,b):return self.call("phone","/api/handset/raw-touch-result",dict(sessionId=self.session,batchId=b["batchId"],ok=True))
 def test_owner_touch_and_take_return_during_actual_unpaired_metadata(self):
  first=self.call("owner","/api/pause",dict(paused=True));self.assertTrue(first["paused"]);self.assertFalse(first["returning"])
  self.assertTrue(self.r.world.device.ui["rawTouch"]);self.assertEqual(self.r.world.device.ui["blocked"],"unavailable")
  self.touch("down",1);a=self.take();self.assertEqual(a["display"],[720,1600,-1])
  self.touch("move",2);self.touch("up",3)
  pending=self.call("owner","/api/pause",dict(paused=False));self.assertTrue(pending["paused"]);self.assertTrue(pending["returning"])
  self.ack(a);b=self.take();self.assertEqual(b["events"][0]["phase"],"move");self.ack(b)
  c=self.take();self.assertEqual(c["events"][0]["phase"],"up");self.ack(c);self.ack(c)
  self.assertFalse(self.r.world.s["paused"]);self.assertFalse(self.r.owner_raw_touch.return_requested)
  self.assertTrue(self.call("owner","/api/pause",dict(paused=True))["paused"])
if __name__=="__main__":unittest.main()
