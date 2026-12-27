import unittest
from types import SimpleNamespace
from renderer_progress import RendererProgress
from unittest.mock import patch
from server import Resident

class RendererProgressTest(unittest.TestCase):
    def setUp(self):
        self.p=RendererProgress();self.p.begin("session-a")

    def write(self,seq,phase="physical",stage="Finite element assembly",now=1,session="session-a"):
        return self.p.record(dict(session=session,seq=seq,phase=phase,stage=stage),now)

    def test_only_current_monotonic_physical_receipts(self):
        self.assertTrue(self.write(1))
        self.assertFalse(self.write(1,now=10))
        self.assertFalse(self.write(2,session="stale",now=10))
        self.assertEqual(self.p.snapshot(20)["progressAgeSeconds"],19)
        self.p.begin("session-b")
        self.assertFalse(self.write(3))
        self.assertFalse(self.p.snapshot(20)["working"])

    def test_watchdog_keeps_real_cpu_work_but_recovers_stalled_renderer(self):
        self.assertTrue(self.write(1))
        self.assertTrue(self.p.preserve(4,100,150,lambda _:{4:0}))
        self.assertTrue(self.p.preserve(4,200,150,lambda _:{4:10}))
        self.assertTrue(self.p.preserve(4,400,150,lambda _:{4:150}))
        self.assertTrue(self.p.preserve(4,1000,150,lambda _:{4:750,5:900}))
        self.assertTrue(self.p.preserve(4,1002,150,lambda _:{4:751}))
        self.assertFalse(self.p.preserve(4,1004,150,lambda _:{4:751}))
        self.assertFalse(self.p.preserve(4,1008,150,lambda _:None))
        self.assertEqual(self.p.snapshot(1010)["progressAgeSeconds"],1009)

    def test_native_request_custody_is_not_a_sensor_frame(self):
        self.assertTrue(self.write(1))
        with self.p.request():
            self.assertTrue(self.p.preserve(4,500,150,lambda _:{4:0}))
            self.assertEqual(self.p.snapshot(500)["outstandingRequests"],1)
        self.assertEqual(self.p.snapshot()["outstandingRequests"],0)
        self.assertTrue(self.write(2,phase="error"))
        self.assertFalse(self.p.preserve(4,1000,150,lambda _:{4:1000}))

    def test_stale_and_active_actual_watchdog_decisions(self):
        service=SimpleNamespace(world=SimpleNamespace(frame_seen=None),eye_at=0,observer_at=0,renderer_progress=self.p)
        self.assertFalse(Resident.restart_camera(service,0,149,4))
        self.assertTrue(Resident.restart_camera(service,0,151,4))
        self.assertTrue(self.write(1,now=145))
        self.assertFalse(Resident.restart_camera(service,0,151,4))
        service.world.frame_seen=160
        self.assertFalse(Resident.restart_camera(service,0,224,4))
        self.assertTrue(self.write(2,phase="idle",now=224))
        self.assertTrue(Resident.restart_camera(service,0,226,4))

    def test_real_browser_tree_cpu_parser(self):
        from renderer_progress import process_cpu
        with patch("renderer_progress.subprocess.check_output",return_value="10 1 01:02.20\n20 10 00:30.10\n30 20 01:00:00.00\n40 1 100:00.00\n"):
            self.assertEqual(set(process_cpu(10)),{10,20,30})
            self.assertAlmostEqual(sum(process_cpu(10).values()),3692.3)
