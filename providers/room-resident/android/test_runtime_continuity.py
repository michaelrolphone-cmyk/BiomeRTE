"""No live adb. Exercise the production launch, receipt and reconnection paths."""
from concurrent.futures import Future
import threading
import unittest
from unittest.mock import Mock, patch

import bridge
import play_avd


class RuntimeContinuity(unittest.TestCase):
    def phone(self):
        phone=bridge.Handset("token","play","emulator-5580")
        self.addCleanup(phone.worker.shutdown)
        phone.inventory=["org.example.reader"]
        phone.refresh_at=float("inf")
        return phone

    def test_independent_launch_receipt_and_no_input_replay(self):
        phone=self.phone()
        phone.capture_stream=Mock()
        phone.capture_stream.take.return_value=("",0,0,b"",b"")
        phone.publish_play=Mock(return_value={})
        phone.acknowledge=Mock()
        job=Future()
        cmd=dict(action="phone",id="same",target="open",view="v",input={"package":"org.example.reader"})
        state=dict(package="org.example.home",view="v",sensitive=False)
        with patch.object(phone.worker,'submit',return_value=job) as submit, patch.object(
                bridge.handset,'focus',return_value='org.example.home/.Main'):
            for _ in range(2):phone.dispatch(cmd,state,"org.example.home/.Main")
            self.assertEqual(phone.operation_lineage()["activeOperation"],"same")
            phone.poll()
            phone.acknowledge.assert_not_called()
            self.assertEqual(phone.publish_play.call_count,1)
            job.set_result("org.example.reader")
            phone.poll()
            phone.dispatch(cmd,state,"org.example.home/.Main")
            submit.assert_called_once()
        self.assertEqual(phone.receipt,dict(id="same",ok=True))
        self.assertEqual(phone.publish_play.call_count,2)

    def test_blocked_native_touch_does_not_block_dialog_or_reissue(self):
        phone=self.phone()
        phone.capture_stream=Mock()
        phone.capture_stream.take.return_value=("android/@window-4",720,1280,b"xml",b"jpeg")
        target=dict(view="v",package="org.example.home",sensitive=False,width=720,height=1280,
                    focusWindow=dict(windowId=1))
        overlay=dict(target,package="android",view="d",focusWindow=dict(windowId=4,windowType=3))
        cmd=dict(action="phone",id="a",target="tap",view="v",input=dict(x=852,y=772))
        phone.publish_play=Mock(side_effect=[dict(command=cmd),dict(command=cmd),{}])
        phone.post=Mock(return_value={})
        started=threading.Event()
        release=threading.Event()
        def native(*args,**kw):
            self.assertEqual(kw["stdin"],b"input tap 613 987\n")
            started.set()
            release.wait(5)
            return b""
        phone.adb=Mock(side_effect=native)
        def verify(*args,**kw):kw["evidence"].update(status="verified")
        with patch.object(bridge.handset,"observation",side_effect=[target,overlay,overlay]),patch.object(
                bridge.handset,"verify_window",side_effect=verify):
            try:
                phone.poll()
                self.assertTrue(started.wait(2))
                self.assertEqual(phone.operation_lineage()["activeOperation"],"a")
                phone.poll()
                self.assertEqual(phone.publish_play.call_args.args[0]["view"],"d")
                self.assertFalse(phone.issuing[1].done())
                phone.post.assert_not_called()
            finally:
                release.set()
            phone.issuing[1].result(timeout=2)
            phone.poll()
            phone.adb.assert_called_once()
            phone.post.assert_called_once()
            self.assertEqual(phone.receipt["touchPixels"],[[613,987]])
            self.assertTrue(phone.receipt["ok"])
            self.assertEqual(phone.receipt["interactionValidation"]["status"],"verified")
            # A returned input ACK is not yet a correlated frame. The
            # publisher kept taking ordinary frames without a blocking marker.
            self.assertIsNone(phone.last_observed_receipt)
            phone.capture_stream.take.assert_called_with()
            phone.capture_stream.synchronize.return_value=1
            # The marker request has already been submitted; set its actual
            # result deterministically in the neutral fixture.
            from concurrent.futures import Future
            from live_capture import Frame
            marker=Future();marker.set_result(1)
            phone.receipt_barrier["job"]=marker
            captured=Frame(("android/@window-4",720,1280,b"xml",b"jpeg"))
            captured.sync_generation=1
            phone.correlate_receipt(phone.capture_stream,captured)
            self.assertEqual(phone.last_observed_receipt,"a")

    def test_capture_runs_while_launcher_inventory_waits(self):
        phone=self.phone()
        phone.capture_stream=Mock()
        phone.capture_stream.take.return_value=("",0,0,b"",b"")
        phone.publish_play=Mock(return_value={})
        phone.refresh_at=0
        job=Future()
        with patch.object(phone.worker,'submit',return_value=job) as submit:
            phone.poll()
            phone.poll()
            self.assertEqual(phone.publish_play.call_count,2)
            self.assertEqual(phone.inventory,["org.example.reader"])
            job.set_result(["org.example.new"])
            phone.poll()
            submit.assert_called_once()
            self.assertEqual(phone.inventory,["org.example.new"])

    def test_long_bridge_outage_recovers_without_reboot(self):
        stopped=threading.Event()
        phone=self.phone()
        phone.capture_stream=Mock()
        phone.owns_tunnel=Mock(return_value=True)
        phone.poll=Mock(side_effect=([OSError("disconnected")]*35)+[None])
        def wait(delay):
            return phone.poll.call_count==36
        stopped.wait=wait
        proc=Mock()
        proc.poll.return_value=None
        lifecycle=Mock()
        with patch.object(play_avd,"selected"), patch("builtins.print"):
            play_avd.serve_frames(phone,Mock(),proc,stopped,lifecycle,Mock())
        self.assertEqual(phone.poll.call_count,36)
        proc.terminate.assert_not_called()
        lifecycle.close.assert_not_called()

    def test_lost_command_reply_reopens_only_delivery_session(self):
        phone=self.phone()
        phone.lifecycle=Mock(ident="session")
        phone.last_observed_receipt="confirmed"
        with patch.object(bridge,"call",side_effect=OSError("lost")):
            with self.assertRaises(OSError):
                phone.publish_play(dict(view="a"*64,sensitive=False),b"\xff\xd8\xff\xd9")
        self.assertEqual(phone.last_observed_receipt,"confirmed")
        phone.lifecycle.close.assert_called_once()

    def test_real_shell_translation_and_recorded_basis(self):
        phone=self.phone()
        phone.acknowledge=Mock()
        phone.adb=Mock(return_value=b'')
        for y,py in [(495,633),(772,987)]:
            cmd=dict(id=str(y),action="phone",view="v",target="tap",input=dict(x=852,y=y))
            state=dict(view="v",package="org.example.home",width=720,height=1280,sensitive=False)
            with patch.object(bridge.handset,"focus",return_value="org.example.home/.Main"):
                phone.dispatch(cmd,state,"org.example.home/.Main")
            self.assertEqual(phone.adb.call_args.kwargs['stdin'],f'input tap 613 {py}\n'.encode())
            self.assertEqual(phone.receipt['touchPixels'],[[613,py]])
            self.assertEqual(phone.receipt['displaySize'],[720,1280])

    def test_resource_selection_keeps_control_on_smaller_hosts(self):
        with patch.dict(play_avd.os.environ,{},clear=True):
            with patch.object(play_avd.os,"cpu_count",return_value=8):
                self.assertEqual(play_avd.emulator_resources(),("4","3072"))
            with patch.object(play_avd.os,"cpu_count",return_value=4):
                self.assertEqual(play_avd.emulator_resources(),("2","3072"))
            with patch.dict(play_avd.os.environ,ROOM_ANDROID_CORES="3",ROOM_ANDROID_MEMORY_MB="4096"):
                self.assertEqual(play_avd.emulator_resources(),("3","4096"))
