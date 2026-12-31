import io,struct,threading,time,unittest
import live_capture as cap
class GenuineRead(unittest.TestCase):
    def test_native_work_is_not_a_frame(self):
        p=b"@work accessibility";data=cap.packet(io.BytesIO(struct.pack(">II",len(p),0)+p))
        self.assertEqual(data[0],"@work");self.assertFalse(data[4])
    def test_current_native_read_no_age_reset(self):
        c=cap.Capture.__new__(cap.Capture);now=time.monotonic()
        c.lock=threading.Condition();c.started=now-25;c.last_frame=now-20
        c.last_packet=now;c.native_read_at=now;c.dead=False;c.latest=None;c.failure="worker exited"
        stop=threading.Event()
        def beat():
            while not stop.wait(.08):
                with c.lock:
                    c.last_packet=c.native_read_at=time.monotonic();c.lock.notify_all()
        t=threading.Thread(target=beat);t.start()
        try:
            f=c.take();self.assertEqual(f.state,"transition");self.assertEqual(f.reason,"accessibility");self.assertFalse(f[4])
        finally:stop.set();t.join()
    def test_unprogressing_old_capture_recovery_preserved(self):
        c=cap.Capture.__new__(cap.Capture);now=time.monotonic()
        c.lock=threading.Condition();c.started=now-25;c.last_frame=now-20;c.last_packet=now
        c.native_read_at=None;c.dead=False;c.failure="worker exited"
        c.latest=(now,cap.empty("transition","focus"))
        with self.assertRaises(EOFError):c.take()
