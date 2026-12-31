import unittest
import sensenova_android as nova
import phone_control as pc
from resident_action_evidence import Evidence,post_receipt_frame
from server import android_observation
from test_resident_action_evidence import ui,FEED,PANEL

class NavigationAttribution(unittest.TestCase):
    def test_bound_read_navigation_not_external_action(self):
        for label in ("View post","Read message","Open comments","Show reply","Preview share"):
            node=dict(label=label,clickable=True,x=200,y=300,bounds=[100,200,300,400])
            s=dict(package="org.example.neutral",nodes=[node],device="play",physical=False,sensitive=False)
            data=dict(x=200,y=300)
            self.assertTrue(nova.authorize_measured_operation(s,"tap",data,navigation_binding=dict(node)))
            if nova.EXTERNAL_EFFECT.search(label):
                with self.assertRaises(ValueError):nova.authorize_measured_operation(s,"tap",data)
        for label in ("Post","Send message","Like","View post and send","Open comments & publish","View post to share","View post, send","View post - send"):
            node=dict(label=label,clickable=True,x=200,y=300,bounds=[100,200,300,400])
            s=dict(package="org.example.neutral",nodes=[node],device="play",physical=False,sensitive=False)
            with self.assertRaises(ValueError):nova.authorize_measured_operation(s,"tap",dict(x=200,y=300),navigation_binding=dict(node))
    def test_bound_navigation_does_not_bypass_overlapping_outgoing_action(self):
        n=dict(label="View post",clickable=True,x=200,y=300,bounds=[100,200,300,400])
        other=dict(label="Send",clickable=True,x=220,y=310,bounds=[150,250,250,350])
        s=dict(package="org.example.neutral",nodes=[n,other],device="play",physical=False,sensitive=False)
        with self.assertRaises(ValueError):nova.authorize_measured_operation(s,"tap",dict(x=200,y=300),navigation_binding=dict(n))
    def test_native_sequence_and_receipt_survive_estimate_revision(self):
        before=dict(frameSequence=8,bridgeInstance="same",capturedAt=100)
        frame=dict(frameSequence=9,bridgeInstance="same",afterReceipt="op",capturedAt=100.05)
        self.assertTrue(post_receipt_frame(frame,before,"op",100.1))
        for bad in (dict(frame,frameSequence=8),dict(frame,afterReceipt="other"),dict(frame,bridgeInstance="other")):
            self.assertFalse(post_receipt_frame(bad,before,"op",100.1))
        raw=dict(frame,device="play",view="test")
        self.assertEqual(android_observation(raw,b"jpeg",100.2,("same",8,100.09)),b"jpeg")
        self.assertIsNone(android_observation(dict(raw,frameSequence=8),b"jpeg",100.2,("same",8,100.09)))
        old=dict(raw,capturedAt=90,frameSequence=10)
        self.assertEqual(android_observation(old,b"jpeg",100.2,("same",9,100.05)),b"")
        self.assertNotIn("afterReceipt",old)
    def test_app_open_actual_outcome_not_acceptance(self):
        e=Evidence()
        before=dict(ui(1,FEED),frameSequence=8,bridgeInstance="same",capturedAt=100)
        e.start(dict(id="one",target="open"),before,100)
        e.receipt(dict(id="one",target="open"),dict(ok=True),100.2)
        after=dict(ui(2,PANEL),package="org.example.other",frameSequence=9,bridgeInstance="same",capturedAt=100.1)
        self.assertIsNone(e.observe(dict(afterReceipt="other"),after,100.3))
        event=e.observe(dict(afterReceipt="one"),after,100.3)
        self.assertEqual(event["status"],"post-input change observed")
        self.assertIn("package",event["changed"])
        self.assertIn("Intended outcome not established",event["observation"])
