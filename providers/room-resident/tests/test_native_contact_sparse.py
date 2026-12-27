import math
import platform
import struct
import tempfile
import unittest
from pathlib import Path
from native_contact_sparse import NativeSparse, RESPONSE, validate_packet


def packet(a=2., b=-1., c=2., rhs=(1.,0.)):
    return struct.pack("<II",2,3)+b"".join(struct.pack("<iid",*x) for x in [(0,0,a),(1,0,b),(1,1,c)])+struct.pack("<2d",*rhs)


class NativeSparseTest(unittest.TestCase):
    def test_packet_rejects_invalid_order_dimensions_and_nonfinite(self):
        self.assertEqual(validate_packet(packet()),2)
        for bad in [packet()[:-1],packet(a=math.inf),struct.pack("<II",1,2)+b"\0"*40]:
            with self.assertRaises(ValueError):validate_packet(bad)

    @unittest.skipUnless(platform.system()=="Darwin","Apple Accelerate unavailable")
    def test_actual_persistent_native_factor_reuse_and_failure(self):
        with tempfile.TemporaryDirectory() as cache:
            service=NativeSparse(Path(cache))
            try:
                raw,receipt=service.solve(packet());pid=service.proc.pid
                self.assertEqual(receipt["status"],0);self.assertFalse(receipt["reused"])
                x=struct.unpack("<2d",raw[RESPONSE.size:]);self.assertAlmostEqual(x[0],2/3);self.assertAlmostEqual(x[1],1/3)
                raw,receipt=service.solve(packet(a=3.))
                self.assertEqual(receipt["status"],0);self.assertTrue(receipt["reused"]);self.assertEqual(service.proc.pid,pid)
                x=struct.unpack("<2d",raw[RESPONSE.size:]);self.assertAlmostEqual(x[0],.4);self.assertAlmostEqual(x[1],.2)
                raw,receipt=service.solve(packet(a=-1.))
                self.assertLess(receipt["status"],0);self.assertEqual(len(raw),RESPONSE.size)
                raw,receipt=service.solve(packet());self.assertEqual(receipt["status"],0);self.assertFalse(receipt["reused"]);self.assertEqual(service.proc.pid,pid)
            finally:service.close()
            self.assertIsNone(service.proc)

    @unittest.skipUnless(platform.system()=="Darwin","Apple Accelerate unavailable")
    def test_batch_native_same_factor_and_individual_residuals(self):
        with tempfile.TemporaryDirectory() as cache:
            service=NativeSparse(Path(cache))
            try:
                raw=struct.pack("<III",0x80000002,3,3)+packet()[8:56]+struct.pack("<6d",1.,0.,0.,1.,1e-12,0.)
                self.assertEqual(validate_packet(raw),2)
                result,receipt=service.solve(raw)
                self.assertEqual(RESPONSE.unpack_from(result)[3],3)
                self.assertEqual(receipt["rhsColumns"],3)
                x=struct.unpack("<6d",result[RESPONSE.size:])
                for actual,expected in zip(x,(2/3,1/3,1/3,2/3,2e-12/3,1e-12/3)):self.assertAlmostEqual(actual,expected,places=14)
                self.assertLess(receipt["relativeResidual"],1e-12)
                with self.assertRaises(ValueError):service.solve(raw[:-1])
            finally:service.close()

    @unittest.skipUnless(platform.system()=="Darwin","Apple Accelerate unavailable")
    def test_actual_renderer_http_and_studio_feed_authorization(self):
        import http.client
        import threading
        from types import SimpleNamespace
        from server import Server
        from renderer_progress import RendererProgress
        import studio
        def request(port,path,key,body,method="POST"):
            conn=http.client.HTTPConnection("127.0.0.1",port,timeout=20)
            try:
                conn.request(method,path,body,{"Authorization":"Bearer "+key})
                response=conn.getresponse();return response.status,response.read()
            finally:conn.close()
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);resident=SimpleNamespace(data=folder,world=object(),renderer_progress=RendererProgress(),keys={"renderer":"renderer-neutral","owner":"owner-neutral","coach":"coach-neutral"})
            with Server(resident,0) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    for key,code in [("bad",401),("owner-neutral",403),("coach-neutral",403)]:
                        self.assertEqual(request(server.server_port,"/api/native-contact",key,packet())[0],code)
                    self.assertIsNone(server.native_contact.proc)
                    resident.renderer_progress.begin("neutral-session")
                    work=b'{"session":"neutral-session","seq":1,"phase":"physical","stage":"neutral measured material"}'
                    for key,code in [("bad",401),("owner-neutral",403),("coach-neutral",403)]:
                        self.assertEqual(request(server.server_port,"/api/renderer-progress",key,work,"PUT")[0],code)
                    self.assertEqual(request(server.server_port,"/api/renderer-progress","renderer-neutral",work,"PUT")[0],200)
                    self.assertTrue(resident.renderer_progress.snapshot()["working"])

                    code,raw=request(server.server_port,"/api/native-contact","renderer-neutral",packet())
                    self.assertEqual(code,200);self.assertEqual(RESPONSE.unpack_from(raw)[1],0)
                    self.assertAlmostEqual(struct.unpack("<2d",raw[RESPONSE.size:])[0],2/3)
                    pid=server.native_contact.proc.pid
                    code,raw=request(server.server_port,"/api/native-contact","renderer-neutral",packet(a=3.))
                    self.assertEqual(code,200);self.assertEqual(RESPONSE.unpack_from(raw)[2],1);self.assertEqual(server.native_contact.proc.pid,pid)
                    self.assertEqual(request(server.server_port,"/api/native-contact","renderer-neutral",packet()[:-1])[0],409)
                finally:server.shutdown();thread.join()
            self.assertIsNone(server.native_contact.proc)
            models=folder/"models";models.mkdir()
            with studio.feed(folder,{"frames":1},models) as feed:
                self.assertEqual(request(feed.server_port,"/native-contact","bad",packet())[0],403)
                code,raw=request(feed.server_port,"/native-contact",feed.key,packet())
                self.assertEqual(code,200);self.assertEqual(RESPONSE.unpack_from(raw)[1],0)
                self.assertEqual(feed.index,0);self.assertFalse(feed.ready.is_set())
            self.assertIsNone(feed.native_contact.proc)
