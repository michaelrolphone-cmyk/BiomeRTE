import unittest
from types import SimpleNamespace
from textile_local_service import LocalPhysicalSessions
from textile_session import NativePhysicalRejected

class NativeRetryCustody(unittest.TestCase):
    def fixture(self,fail):
        self.closed=0
        class Session:
            body_frame='origin';state_hash='parent';channel=SimpleNamespace(interrupt=lambda:None)
            def propose_local(s,*args,**kwargs):return fail()
            def close(s):self.closed+=1
        self.session=Session()
        service=LocalPhysicalSessions(lambda asset,frame:self.session,memory_bytes=1<<28,enabled=lambda:True,devices=lambda:('portable',))
        request=dict(kind='local-physical-propose',session='s',owner={},previousBodyFrame='origin',previousHash=None,asset={'localPhysical':True},input={'localPhysical':{}})
        return service,request
    def test_actual_numerical_rejection_is_not_transport_fallback(self):
        detail={'nativeOuterRejected':True,'gain':1e-4};numerical={'nativeOuterRejected':3}
        def fail():raise NativePhysicalRejected('Unresolved cloth energy',detail,numerical)
        s,q=self.fixture(fail);result=s.call(q,lambda _:True)
        self.assertEqual(result['mode'],'numerical-rejected');self.assertEqual(result['detail'],detail);self.assertEqual(result['numerical'],numerical)
        self.assertEqual(s.latest['timing']['acceptedSeconds'],0);self.assertEqual(self.closed,1)
    def test_stale_owner_overrides_numerical_rejection(self):
        current=True
        def fail():
            nonlocal current
            current=False;raise NativePhysicalRejected('Unresolved cloth energy',{'nativeOuterRejected':True})
        s,q=self.fixture(fail);result=s.call(q,lambda _:current)
        self.assertEqual(result['mode'],'superseded')
