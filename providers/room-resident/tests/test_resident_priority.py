import http.client,json,socket,threading,time,tempfile,unittest
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
from urllib.request import Request,build_opener
from unittest.mock import patch
from resident_priority import Priority,Yielded,check
from thought_budget import SharedContext
import model_log

class PriorityTests(unittest.TestCase):
    def test_armed_when_idle_and_auto_restore(self):
        mode=Priority()
        with mode.thought() as ticket:
            self.assertEqual(mode.set(True)['phase'],'armed')
            ticket.check()
            self.assertEqual(mode.tick(False,True)['phase'],'yielding')
            self.assertTrue(mode.captions)
            self.assertEqual(mode.snapshot()['yielded'],1)
            with self.assertRaises(Yielded):ticket.check()
            self.assertFalse(mode.tick(False,False)['enabled'])
        with mode.thought() as fresh:fresh.check()
    def test_complete_not_discarded(self):
        mode=Priority()
        with mode.thought() as ticket:
            ticket.finish()
            self.assertEqual(mode.set(True,True)['yielded'],0)
            ticket.check()
    def test_waiting_cache_reservation_cancelled_without_leak(self):
        mode=Priority();pool=SharedContext(lambda x:None,threading.Event())
        out=[];started=threading.Event()
        def work():
            try:
                with mode.thought():
                    started.set()
                    with pool.reserve(2,16384,9000,0):out.append('unexpected grant')
            except Yielded:out.append('yielded')
        with pool.reserve(1,16384,9000,0):
            t=threading.Thread(target=work);t.start();self.assertTrue(started.wait(2))
            end=time.monotonic()+2
            while "2" not in pool.snapshot()['waiting'] and time.monotonic()<end:time.sleep(.01)
            self.assertIn("2",pool.snapshot()['waiting'])
            mode.set(True,True);t.join(2)
            self.assertFalse(t.is_alive());self.assertEqual(out,['yielded'])
            self.assertNotIn("2",pool.snapshot()['waiting'])
        self.assertEqual(pool.snapshot()['reserved'],0)
    def test_real_socket_interrupt_before_response_headers(self):
        mode=Priority();entered=threading.Event();peer_closed=threading.Event()
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']));entered.set()
                self.connection.settimeout(4)
                try:
                    if self.connection.recv(1)==b'':peer_closed.set()
                except OSError:pass
            def log_message(self,*a):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        errors=[];original=http.client.HTTPConnection
        def connection(host,port,timeout=None):return original('127.0.0.1',server.server_port,timeout=timeout)
        def work():
            try:
                with mode.thought():
                    req=Request('http://127.0.0.1:1234/v1/chat/completions',data=b'{}')
                    model_log.complete(build_opener(),req,'neutral',json.loads)
            except Exception as e:errors.append(e)
        try:
            with patch('resident_priority.http.client.HTTPConnection',side_effect=connection):
                worker=threading.Thread(target=work);worker.start()
                self.assertTrue(entered.wait(2));mode.set(True,True)
                worker.join(3);self.assertFalse(worker.is_alive())
                self.assertTrue(peer_closed.wait(2));self.assertIsInstance(errors[0],Yielded)
        finally:server.shutdown();server.server_close()
    def test_normal_caption_not_cancelled(self):
        mode=Priority()
        with mode.thought():
            mode.set(True,False,True)
            with self.assertRaises(Yielded):check()
        self.assertFalse(mode.tick(False,False)['active'])
        check() # non-resident model work does not inherit ticket
