import gzip,io,json,unittest,types
from server import Handler
from textile_local_service import LocalPhysicalSessions
from textile_session import SessionUnavailable

class LocalEnvelope(unittest.TestCase):
    def test_verified_channel_reservation_not_wan_limit(self):
        service=LocalPhysicalSessions(lambda a,b:None,memory_bytes=lambda:512<<20)
        self.assertEqual(service.payload_limit(),128<<20)
        payload=json.dumps({'kind':'local-physical-propose','asset':'x'*(49<<20)}).encode()
        encoded=gzip.compress(payload)
        def read(limit):
            request=types.SimpleNamespace(headers={'Content-Length':str(len(encoded)),'Content-Encoding':'gzip'},rfile=io.BytesIO(encoded))
            request.body=lambda n:Handler.body(request,n)
            return Handler.data(request,limit,renderer_gzip=True)
        self.assertEqual(read(service.payload_limit())['kind'],'local-physical-propose')
        with self.assertRaisesRegex(ValueError,'decoded renderer'):read(32<<20)
    def test_unqualified_limit_unavailable(self):
        with self.assertRaises(SessionUnavailable):LocalPhysicalSessions(lambda a,b:None).payload_limit()

if __name__=='__main__':unittest.main()
