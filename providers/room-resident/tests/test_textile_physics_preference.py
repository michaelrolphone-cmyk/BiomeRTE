import http.client,json,pathlib,tempfile,threading,unittest
from types import SimpleNamespace
from unittest.mock import patch
from server import Server
from textile_local_service import physical_preference,LocalPhysicalSessions
import textile_session_placement as placement
class PhysicalPreference(unittest.TestCase):
    def test_owner_only_persistent_selection_no_rental(self):
        class World:
            lock=threading.RLock()
            def snapshot(self,now):return {}
        with tempfile.TemporaryDirectory() as d:
            service=SimpleNamespace(data=pathlib.Path(d),world=World(),keys={"renderer":"renderer-neutral","owner":"owner-neutral","coach":"coach-neutral"})
            with Server(service,0) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    def req(key,method,body=None):
                        c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
                        try:
                            c.request(method,'/api/physics-device',json.dumps(body) if body else None,{'Authorization':'Bearer '+key})
                            r=c.getresponse();return r.status,json.loads(r.read())
                        finally:c.close()
                    self.assertEqual(req('owner-neutral','GET'),(200,{'mode':'automatic'}))
                    self.assertNotEqual(req('renderer-neutral','POST',{'mode':'qualified'})[0],200)
                    self.assertEqual(physical_preference(service.data),'automatic')
                    self.assertEqual(req('owner-neutral','POST',{'mode':'qualified'}),(200,{'mode':'qualified'}))
                    self.assertEqual(physical_preference(service.data),'qualified')
                    self.assertNotEqual(req('owner-neutral','POST',{'mode':'paid'})[0],200)
                    self.assertEqual(physical_preference(service.data),'qualified')
                    self.assertEqual(req('owner-neutral','POST',{'mode':'automatic'}),(200,{'mode':'automatic'}))
                    self.assertFalse((service.data/'vast-compute').exists())
                finally:server.shutdown();thread.join()
    def test_dynamic_asset_is_bound_by_trusted_explicit_host(self):
        p=SimpleNamespace(exact=True,_matches=lambda:True,manifest={},memory=4<<30,source=pathlib.Path('.'),catalog=pathlib.Path('.'),gpu_idle=lambda:True,release={'checkpoint_frames':1},kernel='fixture')
        spec={'protocol':'variational-v2','qualification':{'asset_sha256':'a'*64}}
        asset={'localPhysical':True,'measured':[1,2,3]}
        with patch.object(placement.metal,'eligible',return_value=spec),patch.object(placement.metal,'machine_name',return_value='Apple M2'),patch.object(placement.metal,'MetalChannel') as native,patch.object(placement,'Coordinator',side_effect=lambda a,k,op,**kw:op('epoch')):
            placement.Placement.open_local_physical(p,asset,'frame')
            self.assertNotEqual(native.call_args.kwargs['physical_asset'],spec['qualification']['asset_sha256'])
            self.assertEqual(native.call_args.kwargs['physical_asset'],placement.sha(placement.wire(asset)))
            self.assertIsNone(native.call_args.kwargs['timeout'])
    def test_not_selected_never_opens_device(self):
        opened=[]
        service=LocalPhysicalSessions(lambda *a:opened.append(a),enabled=lambda:False)
        r=service.call({'session':'test','kind':'local-physical-propose'},lambda q:True)
        self.assertEqual(r['mode'],'local');self.assertFalse(opened)
if __name__=='__main__':unittest.main()
