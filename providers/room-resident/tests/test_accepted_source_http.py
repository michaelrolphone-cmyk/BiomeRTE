import gzip,hashlib,http.client,json,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
import capture_refinement as scenes
import server
import wardrobe_checkpoint as wardrobe

class AcceptedSourceHTTP(unittest.TestCase):
    def test_authenticated_reservation_and_delayed_archive_exact_entry(self):
        with tempfile.TemporaryDirectory() as root:
            resident=server.Resident(Path(root));self.addCleanup(resident.world.db.close)
            resident.presentation_session='a'*32;resident.portrait='f'*64
            world=resident.world;world.s.setdefault('physicalEpoch','neutral-test-epoch');epoch=world.s['physicalEpoch'];rev=world.s['roomRevision']
            db=world.db;ad,pd='a'*64,'b'*64
            ref=dict(sha256=hashlib.sha256((ad+':'+pd).encode()).hexdigest(),anchorDigest=ad,patchDigest=pd,patternSignature='material')
            marker=dict(frameClock=12.,sha256=ref['sha256'],bytes=1,interactive=dict(anchorDigest=ad,patchDigest=pd),identity=dict(quiltSeq=7,shopSeq=None))
            with db:
                scenes.init_retained(db)
                db.execute('CREATE TABLE IF NOT EXISTS wardrobe_interactive_anchor(digest TEXT PRIMARY KEY, bytes INTEGER, payload BLOB)')
                db.execute('CREATE TABLE IF NOT EXISTS wardrobe_physical_checkpoint(id INTEGER PRIMARY KEY, marker TEXT, payload BLOB)')
                db.execute('INSERT OR IGNORE INTO wardrobe_physical_checkpoint VALUES(1,?,?)',('{}',b''))
                db.execute('INSERT INTO wardrobe_interactive_patch VALUES(?,?,?)',(pd,1,b'x'))
                db.execute('INSERT INTO wardrobe_interactive_anchor VALUES(?,?,?)',(ad,1,b'y'))
            httpd=server.Server(resident,0);self.addCleanup(httpd.server_close);self.addCleanup(httpd.shutdown)
            threading.Thread(target=httpd.serve_forever,daemon=True).start()
            def call(stage,body,role='renderer'):
                c=http.client.HTTPConnection(*httpd.server_address,timeout=8)
                try:
                    headers={'Authorization':'Bearer '+resident.keys[role],'X-Presentation-Session':resident.presentation_session}
                    if stage:headers.update({'X-Capture-Stage':stage,'Content-Type':'application/json'})
                    c.request('PUT','/api/capture-source',body=body,headers=headers)
                    r=c.getresponse();raw=r.read();return r.status,json.loads(raw) if raw else None
                finally:c.close()
            proof=dict(id='c'*32,clock=12.,capturedAt=100.,portraitDigest=resident.portrait,roomRevision=rev,physicalEpoch=epoch,quiltSeq=7,shopSeq=None,wardrobeReference=ref,cameraBases=dict(eyes={},phone={},follow={},room={},eyePosition=[0,1,0]))
            with patch.object(wardrobe,'current_marker',return_value=marker):
                status,reservation=call('reserve',json.dumps(proof));self.assertEqual(status,200);self.assertEqual(reservation['status'],'reserved')
                self.assertIsNone(scenes.retained(db,proof['id']))
            state=dict(clock=12.,roomRevision=rev,portraitDigest=resident.portrait,physicalEpoch=epoch,quiltSurface=dict(seq=7))
            camera=dict(matrix=[float(i%5==0) for i in range(16)],fov=43,near=.03,far=65,focus=1,lens='phone')
            doc=dict(version=1,requestId=proof['id'],frame=0,capturedAt=100.,camera=camera,state=state,physical=dict(format='room-physical-reference/1',identity=state,payload=dict(body=dict(pose=[1]),quilt={},textiles={}),wardrobeReference=ref),cameraBases=proof['cameraBases'])
            with patch.object(wardrobe,'current_marker',return_value={'frameClock':13.,'sha256':'d'*64}):
                status,receipt=call(None,gzip.compress(json.dumps(doc,separators=(',',':')).encode()))
            self.assertEqual(status,200);self.assertEqual(receipt['clock'],12.);self.assertEqual(receipt['wardrobeReference'],ref)
            self.assertEqual(scenes.retained(db,proof['id']),receipt)
            self.assertEqual(call('cancel',json.dumps({'id':proof['id']}))[1]['status'],'ready')
if __name__=='__main__':unittest.main()
