"""The native Play snapshot recovery path publishes its real JPEG and
observation in one authenticated packet; no accepted operation is issued twice."""
import io,json,time,unittest
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import bridge
import sensenova_android as nova

class AtomicFallback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_lan import ProxyTests
        cls.call=ProxyTests.call;cls.local_request=ProxyTests.local_request
        ProxyTests.setUpClass.__func__(cls)

    def fixture(self,session):
        service=self.resident;w=service.world
        w.pause(True,time.time())
        if w.device.session:w.device.detach(w.device.session)
        self.assertTrue(w.device.attach(session))
        phone=bridge.Handset(service.keys["phone"],"play","emulator-5580")
        phone.lifecycle=SimpleNamespace(ident=session)
        self.addCleanup(phone.worker.shutdown,wait=True)
        return service,w,phone

    def snapshot(self,phone,view,shade,*,blocked="",sensitive=False,component="org.neutral.app/.Screen",after_component=None):
        state=dict(package=component.partition("/")[0],view=view*64,surface="c"*64,
                   nodes=[] if sensitive else [dict(label="Neutral control",clickable=True,x=200,y=300,bounds=[100,200,300,400])],
                   sensitive=sensitive,blocked=blocked,width=720,height=1280)
        out=io.BytesIO();Image.new("RGB",(720,1280),shade).save(out,format="PNG")
        with patch.object(bridge,"HOST_PORT",self.local.server_address[1]),              patch.object(bridge.handset,"focus",side_effect=[component,after_component or component]),              patch.object(bridge.handset,"observation",return_value=state),              patch.object(phone,"capture",return_value=out.getvalue()) as capture,              patch.object(phone,"dispatch") as dispatch,              patch.object(phone,"screen",side_effect=AssertionError("Separate screenshot PUT in Play fallback")):
            phone.poll_snapshot()
            dispatch.assert_not_called()
            if sensitive and bridge.handset.authentication(component):capture.assert_not_called()

    def seed_accepted(self,w,service,key,op):
        meta=nova.readiness(service);self.assertTrue(meta["matched"],meta)
        with w.lock,w.db:
            nova.write(w,dict(id=key,sessionId="a"*32,command="Inspect neutral screen",status="awaiting-observation",
                operationId=op,receiptAt=time.time(),executed=True,selected={"target":"tap","input":{"x":200,"y":300}},
                before=meta,admitted=meta,outcome=dict(id=op,ok=True,uncertain=False,notExecuted=False),
                actualResult="Android bridge accepted tap",meaning="Native input receipt only; waiting for a fresh observed screen."))
        return meta

    def test_actual_paired_snapshot_recovers_accepted_receipt_without_replay(self):
        service,w,phone=self.fixture("fixture-recovery")
        key,op="1"*32,"2"*32
        self.snapshot(phone,"a","gray")
        first=self.seed_accepted(w,service,key,op)
        self.assertEqual(first["screenSize"],[720,1280]);self.assertEqual(first["screenAt"],first["observedAt"])
        self.assertEqual(Image.open(io.BytesIO(service.screen)).format,"JPEG")
        phone.last_observed_receipt=op;phone.last_operation=op
        self.snapshot(phone,"b","blue",after_component="org.other.app/.Different")
        self.assertEqual(nova.status(service,key)["status"],"awaiting-observation")
        self.assertEqual(service.screen_view,"a"*64)
        self.snapshot(phone,"c","gray",blocked="unavailable",sensitive=True)
        self.assertIsNone(service.screen)
        row=nova.status(service,key);self.assertEqual(row["status"],"awaiting-observation")
        self.assertEqual(row["correlatedUnavailableReceipt"],op)
        # Even if the native bridge restarted after the accepted receipt, the
        # observed unavailable correlation survives; never replay the touch.
        replacement=bridge.Handset(service.keys["phone"],"play","emulator-5580")
        replacement.lifecycle=SimpleNamespace(ident=phone.lifecycle.ident)
        self.addCleanup(replacement.worker.shutdown,wait=True)
        self.snapshot(replacement,"b","blue")
        row=nova.status(service,key)
        self.assertEqual(row["status"],"operation-complete")
        self.assertEqual(row["operationId"],op);self.assertTrue(row["executed"])
        self.assertEqual(row["after"]["recoveredAfterReceipt"],op)
        self.assertEqual(row["after"]["view"],"b"*64)
        self.assertEqual(row["after"]["screenAt"],row["after"]["observedAt"])
        self.assertEqual(row["after"]["screenSize"],[720,1280])
        self.assertTrue(row["observedChange"]["view"])
        self.assertTrue(w.s["paused"])

    def test_protected_snapshot_publishes_no_pixels_or_previous_image(self):
        service,w,phone=self.fixture("fixture-protected")
        key,op="3"*32,"4"*32
        self.snapshot(phone,"a","gray")
        self.seed_accepted(w,service,key,op)
        phone.last_observed_receipt=op;phone.last_operation=op
        with patch.object(bridge,"snapshot_jpeg",side_effect=AssertionError("Protected image encoding attempted")):
            self.snapshot(phone,"d","red",blocked="authentication",sensitive=True,component="com.google.android.gms/.AccountPicker")
        row=nova.status(service,key);self.assertEqual(row["status"],"protected-observation")
        self.assertTrue(row["executed"]);self.assertIsNone(service.screen)
        self.assertIsNone(row["after"]["screenSHA256"]);self.assertIsNone(row["after"]["package"])
