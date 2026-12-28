import unittest,threading,tempfile,http.client,json
from pathlib import Path
from unittest.mock import patch
from server import Server
from copy import deepcopy
from types import SimpleNamespace
from physical_state import recovery_sample
class RecoveryTests(unittest.TestCase):
    def test_current_owner_origin_and_samples_read_only(self):
        s=dict(paused=False,activity=dict(id='a',start=100.,duration=2.,physicalOrigin={'x':0}),clock=10.)
        current=dict(roomRevision='r',physicalEpoch='e',actionId='a',physicalElapsed=1.,clock=10.)
        w=SimpleNamespace(s=s,snapshot=lambda now:current)
        def sample(state,at):return dict(actionId='a',physicalElapsed=at-100,clock=100.)
        owner=dict(roomRevision='r',physicalEpoch='e',actionId='a')
        q={**owner,'physicalElapsed':0.,'initial':True};before=deepcopy(s)
        self.assertEqual(recovery_sample(w,q,101.,sample)['state']['clock'],9.)
        self.assertEqual(s,before)
        q.update(physicalElapsed=.125,initial=False)
        self.assertAlmostEqual(recovery_sample(w,q,101.,sample)['state']['physicalElapsed'],.125)
        s['activity']['physicalFrame']={'elapsed':.125}
        self.assertEqual(recovery_sample(w,{**q,'physicalElapsed':0.,'initial':True},101.,sample)['mode'],'unavailable')
        pose=[0.,0.,0.,1.]*17+[0.,.83,0.]
        s['activity']['physicalFrame']={'elapsed':.125,'clock':9.125,'pose':pose}
        before=deepcopy(s)
        r=recovery_sample(w,{**q,'physicalElapsed':0.,'initial':True},101.,sample)
        self.assertEqual(r['mode'],'resume');self.assertEqual(r['state']['physicalElapsed'],.125)
        self.assertEqual(r['state']['clock'],9.125);self.assertEqual(r['state']['physicalRecoveryPose'],pose)
        self.assertEqual(s,before)
        self.assertEqual(recovery_sample(w,{**q,'physicalElapsed':0.,'initial':True,'actionId':'stale'},101.,sample)['mode'],'superseded')
        self.assertEqual(recovery_sample(w,{**q,'physicalElapsed':0.},101.,sample)['mode'],'superseded')
        self.assertEqual(recovery_sample(w,{**q,'actionId':'other'},101.,sample)['mode'],'superseded')
    def test_renderer_endpoint_owner_scope_and_read_only_sample(self):
        s=dict(paused=False,activity=dict(id='a',start=100.,duration=2.,physicalOrigin={'x':0}),clock=10.)
        current=dict(roomRevision='r',physicalEpoch='e',actionId='a',physicalElapsed=1.,clock=10.)
        w=SimpleNamespace(s=s,snapshot=lambda now:current,lock=threading.RLock())
        with tempfile.TemporaryDirectory() as td:
            svc=SimpleNamespace(data=Path(td),world=w,keys={'renderer':'fixture-renderer','owner':'fixture-owner','coach':'fixture-coach'})
            with patch('world.sample',side_effect=lambda ss,at:dict(actionId='a',physicalElapsed=at-100,clock=100.)):
                with Server(svc,0) as server:
                    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                    try:
                        def request(role,action):
                            q=dict(roomRevision='r',physicalEpoch='e',actionId=action,physicalElapsed=0.,initial=True)
                            c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
                            try:
                                c.request('POST','/api/physical-recovery-sample',json.dumps(q),{'Authorization':'Bearer fixture-'+role})
                                response=c.getresponse();return response.status,json.loads(response.read())
                            finally:c.close()
                        before=deepcopy(s)
                        self.assertEqual(request('owner','a')[0],403)
                        self.assertEqual(request('renderer','stale')[1]['mode'],'superseded')
                        self.assertEqual(request('renderer','a')[1]['state']['physicalElapsed'],0.)
                        self.assertEqual(s,before)
                    finally:server.shutdown();thread.join()

if __name__=='__main__':unittest.main()
