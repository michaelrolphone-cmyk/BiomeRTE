import gzip,http.client,json,tempfile,threading,unittest
from pathlib import Path
import server,capture_refinement as scenes
class RetainedPresentationSource(unittest.TestCase):
 def test_private_exact_source_only_renderer_session_and_revision(self):
  with tempfile.TemporaryDirectory() as folder:
   r=server.Resident(Path(folder));self.addCleanup(r.world.db.close)
   r.portrait='f'*64;r.presentation_session='a'*32
   state=dict(clock=12.,roomRevision=r.world.s['roomRevision'],portraitDigest=r.portrait)
   cam=dict(matrix=[float(i%5==0) for i in range(16)],fov=43,near=.03,far=65,focus=1,lens='phone')
   doc=dict(version=1,requestId='b'*32,frame=0,capturedAt=100.,camera=cam,state=state,physical=dict(format='room-physical/1',identity=state,payload=dict(body=dict(pose=[1]),quilt={},textiles={})),cameraBases=dict(eyes={},phone={},follow={},room={},eyePosition=[0,1,0]))
   blob=gzip.compress(json.dumps(doc).encode());rec=scenes.save_retained(r.world,r.data,blob)
   httpd=server.Server(r,0);threading.Thread(target=httpd.serve_forever,daemon=True).start()
   def get(path,role='renderer',session=None):
    c=http.client.HTTPConnection(*httpd.server_address,timeout=5)
    try:
     c.request('GET',path,headers={'Authorization':'Bearer '+r.keys[role],'X-Presentation-Session':session or r.presentation_session})
     v=c.getresponse();return v.status,v.read()
    finally:c.close()
   try:
    self.assertEqual(get('/api/presentation-source','owner')[0],403)
    self.assertEqual(get('/api/presentation-source',session='wrong')[0],409)
    status,body=get('/api/presentation-source');self.assertEqual(status,200);self.assertEqual(json.loads(body),rec)
    self.assertEqual(r.presentation_source_pin,rec['id'])
    self.assertEqual(get('/api/presentation-source/'+rec['id']),(200,blob))
    r.world.s['roomRevision']='changed';self.assertEqual(get('/api/presentation-source')[0],404)
   finally:httpd.shutdown();httpd.server_close()
