"""Exercise loopback observation framing and acceptance/handoff accounting."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import struct
import threading
import time
import unittest
from benchmarks.execution_trial import Client, packet, record


def frame(meta, data=b''):
    raw = json.dumps(meta).encode()
    return struct.pack('!II', len(raw)+len(data)+4, len(raw)) + raw + data


class Observer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def shared(self):
        if self.headers['X-Room-Epoch'] != '4' or self.headers['Authorization'] != 'Bearer private':
            self.send_error(403)
            return False
        return True

    def do_GET(self):
        if not self.shared():
            return
        s = self.server
        clock = dict(acceptedSteps=10 + int(s.accepted), attemptedSteps=11+int(s.control.is_set()))
        now = time.time()
        n = int(s.control.is_set())
        data = dict(epoch=4, sequence=8+n, clock=100+n, serverTime=now, ready=True,
                    materialClock=clock, metrics={'senseMs':2.5}, resources={'peakRss':1234},
                    sensors={'eye':dict(sequence=7+n, capturedAt=now-.02, pending=False),
                             'tactile':dict(sequence=12, capturedAt=now-5, pending=True)},
                    contact={'active':2, 'mesh':[1,2,3]})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_POST(self):
        if not self.shared():
            return
        msg = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        s = self.server
        if msg.get('control'):
            s.accepted = s.enough_energy
            s.new_view = msg
            s.control.set()
            self.send_response(204)
            self.end_headers()
            return
        s.initial_view = msg
        self.send_response(200)
        self.end_headers()
        meta = dict(epoch=4, physicalSequence=10, frameSequence=5, inputSequence=1,
                    acceptedSteps=10, attemptedSteps=11, capturedAt=time.time(), drawMs=5, encodedMs=1)
        pic = b'\xff\xd8one\xff\xd9'
        self.wfile.write(frame(dict(meta, epoch=3), pic) + frame(dict(meta, waiting=True)) + frame(meta,pic))
        if not s.control.wait(2):
            return
        fresh = dict(meta, inputSequence=2, physicalSequence=11, frameSequence=6, busy=True,
                     acceptedSteps=10+int(s.accepted), attemptedSteps=12, capturedAt=time.time())
        self.wfile.write(frame(meta,pic) + frame(fresh,b'\xff\xd8two\xff\xd9') + frame(fresh,pic))
        s.done.wait(2)


class Trial(unittest.TestCase):
    def setUp(self):
        self.s = ThreadingHTTPServer(('127.0.0.1', 0), Observer)
        self.s.control, self.s.done = threading.Event(), threading.Event()
        self.s.accepted = False
        self.url = 'http://127.0.0.1:'+str(self.s.server_port)
        self.addCleanup(self.s.server_close)
        self.addCleanup(self.s.shutdown)
        self.addCleanup(self.s.done.set)
        threading.Thread(target=self.s.serve_forever, kwargs={'poll_interval':.02}, daemon=True).start()

    def test_control_identity_and_accepted_clock(self):
        self.s.enough_energy = True
        calls = []
        row = record(self.url,'private',4,.15,first_timeout=2,flow=lambda:calls.append('action'),
                     primary=lambda:calls.append('inference'),present=lambda image:True)
        self.assertEqual(sorted(calls), ['action','inference'])
        self.assertTrue(row['ready'], row)
        self.assertEqual(self.s.initial_view['viewer'], self.s.new_view['viewer'])
        self.assertEqual(row['accepted_sim_s'], 1/45)
        self.assertEqual(row['clock_delta_s'], 1)
        self.assertEqual(row['distinct_frames'], 1)
        self.assertEqual(row['displayed_frames'], 1)
        self.assertEqual((row['first_draw_ms'],row['first_encode_ms'],row['first_jpeg_bytes']),(5,1,7))
        self.assertEqual(row['primary_samples'], 1)
        self.assertGreater(row['input_to_display_ms'], 0)
        self.assertEqual(row['skipped'], {'wrong_epoch':1, 'progress_or_retained':1, 'out_of_order':2})
        self.assertEqual(row['sensors']['eye']['arrival_age_ms']['n'], 1)
        self.assertEqual(row['sensors']['tactile']['arrival_age_ms']['n'], 0)
        self.assertEqual(row['contact'], {'active':2})
        self.assertNotIn('private', json.dumps(row, allow_nan=False))

    def test_rejection_and_view_redraw_never_credit_physical_time(self):
        self.s.enough_energy = False
        row = record(self.url,'private',4,.15,first_timeout=2)
        self.assertEqual(row['attempted_steps'], 1)
        self.assertEqual(row['accepted_sim_s'], 0)
        self.assertEqual(row['distinct_frames'], 0)
        self.assertEqual(row['delivered_frames'], 1)
        self.assertIsNone(row['displayed_frames'])
        self.assertIsNone(row['input_to_display_ms'])
        self.assertIsNone(row['primary_p95_ms'])

    def test_framing_and_direct_loopback_only(self):
        with self.assertRaises(ValueError):
            Client('http://external.invalid','key',4)
        with self.assertRaises(EOFError):
            packet(io.BytesIO(frame({'epoch':4})[:-1]))
        with self.assertRaises(ValueError):
            packet(io.BytesIO(struct.pack('!II', 70, 128)))


if __name__ == '__main__':
    unittest.main()
