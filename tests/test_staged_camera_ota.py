"""Integrity and single-delivery behavior of the paired Mac's staged Wi-Fi update."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("rover_stage", Path(__file__).resolve().parents[1] / "deploy/stage_rover_camera_ota.py")
stage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage)


class CameraUpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pkg = self.root / "package"
        self.pkg.mkdir()
        for name in stage.FILES:
            (self.pkg/name).write_bytes(name.encode())
        self.sha = stage.sha(self.pkg/"firmware.bin")
        self.receipt = self.pkg/"ota-receipts"/("rover-gimbal-s3-" + self.sha + ".json")
        self.receipt.parent.mkdir()
        self.job = dict(receiver_id=stage.RECEIVER, release="1.0-front-gimbal.2", from_release="1.0-front-gimbal.1",
                        sha256=self.sha, files={name:stage.sha(self.pkg/name) for name in stage.FILES})
        stage.save(self.root/"approved-job.json",self.job)
        stage.save(self.root/"status.json",{"state":"waiting_for_head"})
        self.ota = Mock()
        self.ota.camera_host.return_value="192.0.2.1"
        self.ota.upload_ota.board_state.return_value=dict(ota_mode="recovery",firmware=self.job["from_release"],
                                                        running_partition="app0", boot_id="0"*32)
        self.patch_import = patch.object(stage.importlib,"import_module",return_value=self.ota)
        self.process = patch.object(stage.subprocess,"run")
        self.patch_import.start()
        self.run = self.process.start()
        self.addCleanup(self.patch_import.stop)
        self.addCleanup(self.process.stop)
        self.original = list(stage.sys.path)
        self.addCleanup(lambda: stage.sys.path.__setitem__(slice(None),self.original))
        self.finish_patch = patch.object(stage,"finish",side_effect=lambda root,state: stage.save(root/"status.json",state))
        self.finish_patch.start()
        self.addCleanup(self.finish_patch.stop)

    def test_offline_does_not_invite_or_open_a_receipt(self):
        self.ota.upload_ota.board_state.side_effect = TimeoutError()
        stage.run_once(self.root)
        self.run.assert_not_called()
        self.assertFalse(self.receipt.exists())
        self.assertEqual("waiting_for_head",stage.load(self.root/"status.json")["state"])

    def test_pending_transfer_reconciles_only_its_verified_identity(self):
        def interrupted(args,cwd):
            stage.save(self.receipt,dict(receiver_id=stage.RECEIVER,image_sha256=self.sha,
                                       expected_release=self.job["release"],boot_confirmation="pending"))
            return SimpleNamespace(returncode=3)
        self.run.side_effect=interrupted
        self.ota.upload_ota.verify_receipt.return_value=True
        stage.run_once(self.root)
        stage.run_once(self.root)
        self.run.assert_called_once_with([stage.sys.executable,str(self.pkg/"ota.py"),"--host","192.0.2.1"],cwd=self.pkg)
        self.ota.upload_ota.verify_receipt.assert_called_once_with(self.receipt,timeout=20)
        self.assertEqual("confirmed",stage.load(self.root/"status.json")["state"])

    def test_unapproved_release_and_already_running_release_do_not_reflash(self):
        for fw, expected in (("1.0-front-gimbal.7","superseded"),(self.job["release"],"observed_release_unverified")):
            stage.save(self.root/"status.json",{"state":"waiting_for_head"})
            self.ota.upload_ota.board_state.return_value["firmware"]=fw
            stage.run_once(self.root)
            self.assertEqual(expected,stage.load(self.root/"status.json")["state"])
        self.run.assert_not_called()

    def test_rejects_mismatched_receipt_and_changed_files(self):
        stage.save(self.receipt,dict(receiver_id="other",image_sha256=self.sha,expected_release=self.job["release"]))
        with self.assertRaisesRegex(ValueError,"receipt"):
            stage.run_once(self.root)
        self.receipt.unlink()
        (self.pkg/"upload_ota.py").write_text("changed")
        with self.assertRaisesRegex(ValueError,"artifact"):
            stage.run_once(self.root)
        self.run.assert_not_called()

    def test_normal_application_requires_an_idle_and_settled_head(self):
        self.ota.upload_ota.board_state.return_value["ota_mode"] = "normal"
        private = self.root / ".local/share/biome-robot-vision"
        private.mkdir(parents=True)
        stage.save(private / "gimbal-control-private.json", dict(username="admin", password="test"))
        response = Mock(status=200)
        with patch.object(Path, "home", return_value=self.root), patch.object(stage.http.client, "HTTPConnection") as connect:
            connect.return_value.getresponse.return_value = response
            neutral = dict(valid=True, pan_deg=0, tilt_deg=0, scanning=False, settled=True)
            for pose in (dict(neutral, scanning=True), dict(neutral, settled=False), dict(neutral, pan_deg=5),
                         dict(neutral, tilt_deg=-1), dict(neutral, valid=False), dict(neutral, pan_deg=False),
                         {"scanning": 0, "settled": 1}, {}, None):
                response.read.return_value = json.dumps({"gimbal": pose}).encode()
                stage.run_once(self.root)
                self.assertEqual("waiting_for_idle_head", stage.load(self.root / "status.json")["state"])
                self.run.assert_not_called()
            response.read.return_value = json.dumps({"gimbal": neutral}).encode()
            stage.run_once(self.root)
            self.run.assert_called_once()
            connect.return_value.request.assert_called_with("GET", "/api/gimbal",
                                                           headers={"Authorization": "Basic YWRtaW46dGVzdA=="})

    def test_recovery_does_not_require_a_live_gimbal(self):
        with patch.object(stage, "idle_head") as idle:
            stage.run_once(self.root)
        idle.assert_not_called()
        self.run.assert_called_once()
