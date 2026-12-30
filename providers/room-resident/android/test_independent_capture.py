import io,os,struct,threading,time,unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock,patch
import bridge
import live_capture as live
import test_live_capture

class IndependentCapture(unittest.TestCase):
    def test_native_marker_wait_does_not_consume_or_pause_publisher(self):
        reader,writer=os.pipe();proc=Mock()
        proc.stdout=os.fdopen(reader,"rb",buffering=0)
        proc.kill.side_effect=lambda:os.close(writer)
        with patch.object(live.subprocess,"Popen",return_value=proc):
            stream=live.Capture(Mock(physical=False,mode="play",serial="emulator-test",adb=Mock(return_value=b"")),"jar")
        self.addCleanup(stream.close)
        marker_ready=threading.Event();marker=[]
        def request(line):
            marker.append(b"@"+line.strip());marker_ready.set()
        proc.stdin.write.side_effect=request
        with ThreadPoolExecutor(max_workers=1) as pool:
            proof=pool.submit(stream.verify_frame,time.monotonic())
            self.assertTrue(marker_ready.wait(2))
            # While a native marker is delayed, actual received frames keep
            # their public identity. The proof must NOT return any of them.
            for seq in range(1,9):
                os.write(writer,test_live_capture.CaptureTests.clocked(seq,seq*100000000))
                seen=stream.take()
                self.assertEqual(seen.timing["sequence"],seq)
                self.assertEqual(seen.sync_generation,0)
                self.assertFalse(proof.done())
            os.write(writer,struct.pack(">II",len(marker[0]),0)+marker[0]+test_live_capture.CaptureTests.clocked(9,900000000))
            proved=proof.result(timeout=2)
            presented=stream.take()
            self.assertIs(proved,presented)
            self.assertEqual(proved.timing["sequence"],9)
            self.assertEqual(proved.sync_generation,1)
            proc.stdin.write.assert_called_once()

    def test_slow_actual_proof_and_input_do_not_block_poll_or_duplicate_touch(self):
        phone=bridge.Handset("test","play","emulator-5580")
        self.addCleanup(phone.worker.shutdown)
        phone.capture_stream=Mock()
        frame=live.Frame(("org.example/.Main",720,1280,b"xml",b"\xff\xd8pixel\xff\xd9"))
        phone.capture_stream.take.return_value=frame
        phone.capture_stream.synchronize.return_value=1
        phone.refresh_at=float("inf")
        state=dict(package="org.example",view="literal",sensitive=False,width=720,height=1280,focusWindow=dict(windowId=1))
        cmd=dict(id="owner-one",action="phone",target="tap",view="literal",input=dict(x=250,y=500))
        phone.publish_play=Mock(return_value={"command":cmd})
        phone.post=Mock(return_value={})
        validating=threading.Event();allow_proof=threading.Event();injecting=threading.Event();allow_input=threading.Event()
        def proof(*args,**kw):
            validating.set();self.assertTrue(allow_proof.wait(4))
            kw["evidence"].update(status="verified")
        def input(*args,**kwargs):
            self.assertEqual(kwargs["stdin"],b"input tap 180 640\n")
            injecting.set();self.assertTrue(allow_input.wait(4));return b""
        phone.adb=Mock(side_effect=input)
        try:
            with patch.object(bridge.handset,"observation",return_value=state),patch.object(bridge.handset,"verify_window",side_effect=proof) as verify:
                phone.poll();self.assertTrue(validating.wait(2))
                for _ in range(8):phone.poll()
                self.assertEqual(phone.publish_play.call_count,9)
                phone.adb.assert_not_called();self.assertEqual(verify.call_count,1)
                self.assertFalse(phone.issuing[1].done())
                allow_proof.set();self.assertTrue(injecting.wait(2))
                for _ in range(7):phone.poll()
                self.assertEqual(phone.publish_play.call_count,16)
                self.assertFalse(phone.issuing[1].done())
                phone.adb.assert_called_once();phone.post.assert_not_called()
                allow_input.set();phone.issuing[1].result(timeout=2)
                phone.publish_play.return_value={}
                phone.poll();self.assertTrue(phone.receipt["ok"])
                self.assertEqual(phone.receipt["touchPixels"],[[180,640]])
                self.assertIsNone(phone.last_observed_receipt)
                phone.receipt_barrier["job"].result(timeout=2)
                phone.dispatch(cmd,state,"org.example/.Main",streaming=True)
                self.assertIsNone(phone.last_observed_receipt)
                frame.sync_generation=1;phone.poll()
                self.assertEqual(phone.last_observed_receipt,"owner-one")
                phone.capture_stream.synchronize.assert_called_once()
                phone.adb.assert_called_once()
                self.assertTrue(all(not call.args for call in phone.capture_stream.take.call_args_list))
        finally:
            allow_proof.set();allow_input.set()

    def test_changed_current_window_rejected_before_any_input(self):
        phone=bridge.Handset("test","play","emulator-5580");self.addCleanup(phone.worker.shutdown)
        phone.capture_stream=Mock();phone.capture_stream.synchronize.return_value=1
        phone.refresh_at=float("inf")
        state=dict(package="org.example",view="literal",sensitive=False,width=720,height=1280,focusWindow=dict(windowId=1))
        cmd=dict(id="changed",action="phone",target="tap",view="literal",input=dict(x=250,y=500))
        phone.adb=Mock()
        with patch.object(bridge.handset,"verify_window",side_effect=bridge.handset.Declined("Android focused window changed")):
            phone.dispatch(cmd,state,"org.example/.Main",streaming=True)
            r=phone.issuing[1].result(timeout=2)["receipt"]
        self.assertFalse(r["ok"]);self.assertFalse(r["inputStarted"]);phone.adb.assert_not_called()
