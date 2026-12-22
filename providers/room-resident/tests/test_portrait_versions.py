import hashlib,http.client,json,tempfile,threading,time,unittest
from pathlib import Path
from contextlib import closing
import server,studio


class PortraitVersions(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data=Path(tmp.name);self.models=self.data/'models';self.models.mkdir()
        self.base=self.make_release(self.models,b'base portrait')
        self.other=self.make_release(self.models/'releases'/hashlib.sha256(b'alternate portrait').hexdigest(),b'alternate portrait')
        base_release=self.models/'releases'/self.base['digest']
        self.make_release(base_release,b'base portrait')
        (self.models/'portrait-versions.json').write_text(json.dumps([self.base,self.other]))
        self.resident=server.Resident(self.data)
        self.addCleanup(self.resident.world.db.close)
        self.http=server.Server(self.resident,0)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
        self.addCleanup(self.http.server_close);self.addCleanup(self.http.shutdown)

    def make_release(self,folder,bits):
        folder.mkdir(parents=True,exist_ok=True)
        digest=hashlib.sha256(bits).hexdigest()
        (folder/'portrait.gz').write_bytes(bits)
        for marker in ('portrait','silk','lips'):(folder/(marker+'.sha256')).write_text(digest)
        (folder/'face.png').write_bytes(b'face')
        return dict(digest=digest,label=bits.decode(),faceSha256=hashlib.sha256(b'face').hexdigest())

    def call(self,method,path,role,body=None):
        with closing(http.client.HTTPConnection(*self.http.server_address,timeout=5)) as c:
            c.request(method,path,json.dumps(body) if body else None,
                      {'Authorization':'Bearer '+self.resident.keys[role],'Content-Type':'application/json'})
            r=c.getresponse();return r.status,r.read()

    def test_owner_select_restore_and_keep_assignment_and_original_asset(self):
        w=self.resident.world
        snapshot=json.loads(json.dumps(w.s))
        old=w.s['roomRevision']
        self.assertEqual(json.loads(self.call('GET','/api/state','owner')[1])['portraitVersions'],
                         [{'digest':x['digest'],'label':x['label']} for x in (self.base,self.other)])
        self.assertNotIn('portraitVersions',json.loads(self.call('GET','/api/state','renderer')[1]))
        request={'action':'select_portrait','digest':self.other['digest']}
        self.assertNotEqual(self.call('POST','/api/style','phone',request)[0],200)
        status,result=self.call('POST','/api/style','owner',request)
        self.assertEqual(status,200,result)
        self.assertEqual(json.loads(result)['digest'],self.other['digest'])
        self.assertNotEqual(w.s['roomRevision'],old)
        for k in ('purpose','phoneTask','outfit','paused','motorSkills','readThrough'):
            self.assertEqual(w.s.get(k),snapshot.get(k),k)
        self.assertEqual(self.call('GET','/model/portrait.gz','owner'),(200,b'alternate portrait'))
        self.assertEqual(self.call('GET','/model/portrait.gz','renderer'),(200,b'alternate portrait'))
        self.assertEqual((self.models/'portrait.gz').read_bytes(),b'base portrait')
        self.assertEqual(studio.capture_models(self.models,self.base['digest']),self.models)
        self.assertEqual(studio.capture_models(self.models,self.other['digest']),self.models/'releases'/self.other['digest'])
        restored=server.Resident(self.data)
        try:self.assertEqual(restored.portrait,self.other['digest'])
        finally:restored.world.db.close()
        status,result=self.call('POST','/api/style','owner',{'action':'select_portrait','digest':self.base['digest']})
        self.assertEqual(status,200,result)
        self.assertEqual(self.call('GET','/model/portrait.gz','owner'),(200,b'base portrait'))

    def test_reject_unknown_tampered_busy_and_preserve_current_choice(self):
        request={'action':'select_portrait','digest':self.other['digest']}
        self.resident.world.s['activity']={'action':'photo'}
        with self.assertRaises(ValueError):self.resident.select_portrait(request,time.time())
        self.resident.world.s['activity']=None
        with self.assertRaises(ValueError):
            self.resident.select_portrait(dict(request,digest='../portrait.gz'),time.time())
        (self.models/'releases'/self.other['digest']/'portrait.gz').write_bytes(b'broken')
        with self.assertRaises(ValueError):self.resident.select_portrait(request,time.time())
        self.assertEqual(self.resident.portrait,self.base['digest'])
        self.assertFalse((self.models/'portrait-current.json').exists())

if __name__=='__main__':unittest.main()
