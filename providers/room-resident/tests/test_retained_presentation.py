"""Actual HTTP owner route and causal separation of retained presentation."""
import http.client,io,json,tempfile,threading,time,unittest,struct
from pathlib import Path
from PIL import Image
import server

class RetainedPresentation(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.r=server.Resident(Path(self.tmp.name));self.addCleanup(self.r.world.db.close)
  self.httpd=server.Server(self.r,0);self.addCleanup(self.httpd.server_close);self.addCleanup(self.httpd.shutdown)
  threading.Thread(target=self.httpd.serve_forever,daemon=True).start()
  self.r.presentation_session='a'*32
  self.controls=dict(viewer='b'*32,lens='room',yaw=0,pitch=0,zoom=1,aspect=1)
  self.call('owner','POST','/api/observer',self.controls)
  self.camera=self.r.viewers[self.controls['viewer']];self.generation=self.camera.observer['id']
  self.revision=self.r.world.s['roomRevision']
  f=io.BytesIO();Image.new('RGB',(8,8),'yellow').save(f,'JPEG');self.jpeg=f.getvalue()
 def call(self,role,method,path,value=None,headers=None):
  c=http.client.HTTPConnection(*self.httpd.server_address,timeout=5)
  try:
   data=json.dumps(value) if isinstance(value,dict) else value
   c.request(method,path,data,dict({'Authorization':'Bearer '+self.r.keys[role]},**(headers or {})))
   r=c.getresponse();return r.status,r.headers,r.read()
  finally:c.close()
 def upload(self,receipt=None,revision=None):
  headers={'Content-Type':'image/jpeg','X-Observer':self.generation,'X-Room-Revision':revision or self.revision,
    'X-View':'','X-Observer-Outfit':self.r.fitting(),'X-Observer-Pose':json.dumps([self.controls['yaw'],0,1,1])}
  if receipt:headers['X-Accepted-Presentation']=json.dumps(receipt)
  return self.call('renderer','PUT','/api/observer',self.jpeg,headers)
 def test_presentation_diagnostic_is_owner_only_and_never_freshness(self):
  self.r.presentation_diagnostics.begin(self.r.presentation_session)
  before=self.r.observer_at
  event=dict(session=self.r.presentation_session,source='child',stage='pose-applied',publication=2,poseAt=time.time()-120,bodyClock=4.,materialPending=True)
  self.assertEqual(self.call('owner','POST','/api/presentation-status',event)[0],403)
  self.assertEqual(self.call('renderer','POST','/api/presentation-status',dict(event,session='c'*32))[0],409)
  self.assertEqual(self.call('renderer','POST','/api/presentation-status',dict(event,stage='bogus'))[0],400)
  self.assertEqual(self.call('renderer','POST','/api/presentation-status',event)[0],200)
  error=dict(session=self.r.presentation_session,source='child',stage='upload-error',error='HTTP 409 Expired observer frame Bearer SECRET-TOKEN')
  self.assertEqual(self.call('renderer','POST','/api/presentation-status',error)[0],200)
  s=json.loads(self.call('owner','GET','/api/state')[2])['presentationDiagnostics']['child']
  self.assertEqual(s['pose-applied']['publication'],2);self.assertEqual(s['pose-applied']['poseAt'],event['poseAt'])
  self.assertIn('Expired observer frame',s['upload-error']['error']);self.assertNotIn('SECRET-TOKEN',s['upload-error']['error'])
  self.assertNotIn('presentationDiagnostics',json.loads(self.call('renderer','GET','/api/state')[2]))
  self.assertEqual(self.r.observer_at,before);self.assertIsNone(self.camera.observer_presentation)
 def test_owner_demand_reprojects_old_accepted_pose_without_physical_receipt(self):
  command={'session':self.r.presentation_session,'generation':self.generation}
  self.assertEqual(self.call('owner','POST','/api/presentation-demand',command)[0],403)
  self.assertEqual(self.call('renderer','POST','/api/presentation-demand',dict(command,session='c'*32))[0],409)
  status,_,body=self.call('renderer','POST','/api/presentation-demand',command);self.assertEqual(status,200)
  first=json.loads(body);self.assertEqual(first['revision'],self.revision)
  self.controls['yaw']=.25;self.call('owner','POST','/api/observer',self.controls)
  second=json.loads(self.call('renderer','POST','/api/presentation-demand',command)[2]);self.assertEqual(second['demand']['yaw'],.25)
  self.assertEqual(second['demand']['id'],self.generation)
  receipt=dict(session=self.r.presentation_session,poseAt=time.time()-120,bodyClock=7.,materialPending=True)
  prior=self.r.observer_at;self.assertEqual(self.upload(receipt)[0],200)
  self.assertEqual(self.r.observer_at,prior)
  expected={k:v for k,v in receipt.items() if k!='session'};self.assertEqual(self.camera.observer_presentation,expected)
  s,h,body=self.call('owner','POST','/api/observer',self.controls);self.assertEqual(s,200);self.assertEqual(body,self.jpeg)
  self.assertEqual(h.get_content_type(),'image/jpeg')
  state=json.loads(self.call('owner','GET','/api/state')[2]);self.assertEqual(state['presentationViews'][self.generation],expected)
  # Real owner stream transports the original pose age with its pixels.
  c=http.client.HTTPConnection(*self.httpd.server_address,timeout=5)
  try:
   c.request('POST','/api/observer',json.dumps(dict(self.controls,waitForFrame=True,stream=True,window=1)),{'Authorization':'Bearer '+self.r.keys['owner']})
   r=c.getresponse();n,h=struct.unpack('!II',r.read(8));meta=json.loads(r.read(h));self.assertEqual(r.read(n-4-h),self.jpeg);self.assertEqual(meta['presentation'],expected)
  finally:c.close()
  self.assertEqual(self.upload(receipt,revision='invalid')[0],409)
  self.assertEqual(self.upload(dict(receipt,session='c'*32))[0],409)
  # A visual-only redraw must not be used as today's physical picking proof.
  self.r.silk=True
  with self.assertRaisesRegex(ValueError,'Expired clothing pick'):
   self.r.handle_fabric(dict(phase='start',id='c'*32,observer=self.generation,x=0,y=0,pose=self.camera.observer_pose))
  # A real accepted authoritative observer restores ordinary semantics.
  self.assertEqual(self.upload()[0],200);self.assertIsNone(self.camera.observer_presentation)
  self.assertGreater(self.r.observer_at,prior)
