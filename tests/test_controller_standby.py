import asyncio
import contextlib
import json
import pathlib
import sqlite3
import sys
import threading
from unittest.mock import AsyncMock, patch

from biomerte import controller_standby as standby
from biomerte.service_checkpoint import CheckpointError
from biomerte.service_daemon import CheckpointHelper
from tests.test_checkpoint_helper_event_loop import BINDING
from tests import test_controller_prestage as fixture
import unittest


class AutomaticControllerStandby(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.PrivateControllerStandby.setUp
    state = fixture.PrivateControllerStandby.state

    def test_same_ext4_private_mounts_work_and_bind_aliases_are_rejected(self):
        active=pathlib.Path("/state/authority");private=pathlib.Path("/controller-standby")
        rows=["12 2 8:7 / / rw - ext4 /dev/mmcblk0p7 rw",
              "18 12 8:7 /volumes/site /state rw - ext4 /dev/mmcblk0p7 rw"]
        def accepted(source):
            return standby.independent_mount(private,active,rows+[
                f"23 12 8:7 {source} /controller-standby rw - ext4 /dev/mmcblk0p7 rw"])
        self.assertTrue(accepted("/volumes/private"))
        self.assertFalse(accepted("/volumes/site/authority"))
        self.assertFalse(accepted("/volumes/site/authority/hidden"))
        self.assertFalse(accepted("/volumes/site"))
        self.assertFalse(standby.independent_mount(private,active,rows))

    def configure(self):
        root=self.root/"physical-test-volume";root.mkdir(mode=0o700)
        self.config.update(controller_standby_root=str(root),controller_standby_reserve_mib=1,
                           worker_id="mac",replica_workers=["mac","pi"])
        helper=CheckpointHelper.__new__(CheckpointHelper)
        helper.config=self.config;helper.lock=asyncio.Lock();helper.store=self.store;helper.archive=None
        helper.fetch_chunks=AsyncMock();helper.publish_packet=AsyncMock();helper.seed_verified_blocks=AsyncMock()
        helper.validate=AsyncMock()
        helper.transport=AsyncMock()
        helper.transport.check_grant.return_value={"valid":True}
        helper.standby=standby.AutomaticStandby(helper)
        self.addCleanup(patch.stopall)
        patch.object(standby,"mounted",return_value=True).start()
        create=asyncio.create_subprocess_exec
        async def spawn(*args,**kwargs):
            # Use the test directory as a provisioned volume in the child too.
            return await create(sys.executable,"-c",
                "import biomerte.controller_standby as s; s.mounted=lambda r,b:True; s.main()",*args[3:],**kwargs)
        patch.object(asyncio,"create_subprocess_exec",side_effect=spawn).start()
        return helper,root

    def advertise(self,helper,ref,owner="pi",durable=True):
        remote=dict(BINDING,worker_id=owner,worker_incarnation="remote",grant_token="remote-grant")
        helper.status=AsyncMock(return_value=(dict(head=dict(ref,binding=remote,boot_epoch="epoch"),boot_epoch="epoch",
            workers=[dict(worker_id="mac",worker_incarnation="boot1",status=200,checkpoint=ref,result=dict(durable=durable))]),
            {"mac":dict(worker_id="mac",worker_incarnation="boot1")}))
        return remote

    def request(self,number):
        return dict(protocol="biomerte-service-adapter/1",operation="prepare",id="grant-"+str(number),
                    binding=dict(BINDING,grant_token="local-"+str(number)))

    async def test_unattended_remote_custody_loss_promotion_restart_and_slot_reuse(self):
        helper,root=self.configure();auto=helper.standby
        first=self.store.head()
        self.advertise(helper,first,owner="mac");await auto.cycle()
        self.assertEqual(auto.status["state"],"waiting_for_remote_owner")
        self.advertise(helper,first,durable=False);await auto.cycle()
        self.assertEqual(auto.status["state"],"waiting_for_witnessed_custody")
        remote=self.advertise(helper,first)
        await auto.cycle()
        self.assertEqual((auto.status["state"],auto.status["slot"]),("sealed","a"))
        self.assertIsNone(self.store.phase())
        first_request=self.request(1)
        # Crash after the durable ordinary prepare and before selecting its home.
        with patch.object(auto,"finish",side_effect=OSError("interrupted pointer installation")):
            with self.assertRaises(OSError): await helper.prepare(first_request)
        self.assertIsNone(standby.route(self.config,root,"active.json"))
        helper.standby=standby.AutomaticStandby(helper)
        replay=await helper.prepare(first_request)
        self.assertEqual(replay["state"]["checkpoint"], first["digest"])
        self.assertEqual(standby.route(self.config,root,"active.json")["slot"],"a")
        with standby.hold_authority_home(self.config,first_request["binding"]) as first_home:
            with contextlib.closing(sqlite3.connect(pathlib.Path(first_home)/"site.sqlite")) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM records").fetchone(),(3,))
            second=self.store.advance(self.state([("new",7)]),remote)
            self.advertise(helper,self.store.head());await helper.standby.cycle()
            self.assertEqual((helper.standby.status["state"],helper.standby.status["slot"]),("sealed","b"))
            second_request=self.request(2)
            self.assertEqual((await helper.prepare(second_request))["state"]["checkpoint"],second["digest"])
            with standby.hold_authority_home(self.config,second_request["binding"]) as second_home:
                self.assertNotEqual(first_home,second_home)
            with self.assertRaises(CheckpointError):
                standby.effective_authority_home(self.config,first_request["binding"])
            # The older child is still holding a shared directory lock on a.
            with self.assertRaises(CheckpointError):
                standby.stage_passive(self.config,second["digest"])
        # After that stale child terminates, the same allocated slot can be recycled.
        await helper.standby.cycle()
        self.assertEqual((helper.standby.status["state"],helper.standby.status["slot"]),("sealed","a"))
        self.assertEqual(standby.route(self.config,root,"active.json")["slot"],"b")

    async def test_local_preparation_retires_inflight_private_process(self):
        helper,root=self.configure()
        auto=helper.standby
        # Launch a real isolated stand-in which holds no production data.
        patch.stopall()
        patch.object(standby,"mounted",return_value=True).start()
        auto.process=await asyncio.create_subprocess_exec(sys.executable,"-c","import time; time.sleep(60)")
        async with auto.preparation():
            self.assertIsNotNone(auto.process.returncode)
            self.assertEqual(auto.paused,1)
            await auto.cycle()
        self.assertEqual(auto.paused,0)

    async def test_denied_grant_does_not_interrupt_passive_maintenance(self):
        helper,_ = self.configure()
        auto = helper.standby
        helper.validate.side_effect = CheckpointError("superseded grant")
        class PassiveProcess:
            returncode = None
            def terminate(self):
                raise AssertionError("denied grant interrupted the private writer")
        auto.process = PassiveProcess()
        with self.assertRaisesRegex(CheckpointError,"superseded grant"):
            await helper.prepare(self.request(1))
        self.assertEqual(auto.revision,0)
        self.assertEqual(auto.paused,0)

    async def test_cancelled_process_retirement_releases_passive_pause(self):
        helper,_ = self.configure()
        auto = helper.standby
        waiting = asyncio.Event()
        class SlowExit:
            returncode = None
            def terminate(self):
                pass
            async def wait(self):
                waiting.set()
                await asyncio.Future()
        auto.process = SlowExit()
        async def prepare():
            async with auto.preparation():
                self.fail("cancelled preparation entered")
        preparing = asyncio.create_task(prepare())
        await asyncio.wait_for(waiting.wait(),2)
        preparing.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await preparing
        self.assertEqual(auto.paused,0)

    async def test_prior_child_cannot_reopen_the_same_slot_during_new_grant_preparation(self):
        helper,_ = self.configure()
        self.advertise(helper,self.store.head())
        first,second = self.request(1),self.request(2)
        await helper.prepare(first)
        async def check_exclusive(*args,**kwargs):
            with self.assertRaises(BlockingIOError):
                with standby.hold_authority_home(self.config,first["binding"]):
                    self.fail("stale child acquired a home being recovered for another grant")
        helper.publish_packet.side_effect = check_exclusive
        await helper.prepare(second)
        with standby.hold_authority_home(self.config,second["binding"]) as home:
            self.assertEqual(home,self.config["authority_home"])

    async def test_cancelled_selection_cannot_overwrite_a_newer_grant(self):
        helper,root = self.configure()
        self.advertise(helper,self.store.head())
        first, second = self.request(1), self.request(2)
        entered = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        finish = helper.standby.finish
        def delayed_finish(record):
            if record["grant"] == standby.grant_id(first["binding"]):
                loop.call_soon_threadsafe(entered.set)
                if not release.wait(5):
                    raise RuntimeError("test selection never released")
            finish(record)
        with patch.object(helper.standby,"finish",side_effect=delayed_finish):
            pending = asyncio.create_task(helper.prepare(first))
            await asyncio.wait_for(entered.wait(),2)
            pending.cancel()
            successor = asyncio.create_task(helper.prepare(second))
            try:
                await asyncio.sleep(.05)
                self.assertTrue(helper.lock.locked())
                self.assertFalse(successor.done())
            finally:
                release.set()
                await asyncio.gather(pending,successor,return_exceptions=True)
        self.assertTrue(pending.cancelled())
        self.assertEqual(successor.result()["binding"],second["binding"])
        self.assertEqual(standby.route(self.config,root,"active.json")["grant"],standby.grant_id(second["binding"]))

    async def test_fallback_uses_normal_preparation_and_rejects_low_space(self):
        helper,root=self.configure()
        ref=self.store.head();self.advertise(helper,ref)
        with patch.object(standby,"check_free",side_effect=CheckpointError("low space")):
            with self.assertRaisesRegex(CheckpointError,"low space"):
                await helper.prepare(self.request(0))
        self.assertIsNone(self.store.phase());helper.publish_packet.assert_not_awaited()
        request=self.request(1)
        await helper.prepare(request)
        self.assertEqual(standby.route(self.config,root,"active.json")["slot"],"base")
        self.assertEqual(standby.effective_authority_home(self.config,request["binding"]),self.config["authority_home"])
        pathname=root/"active.json"
        forged=json.loads(pathname.read_bytes());forged["record"]["slot"]="a"
        pathname.write_text(json.dumps(forged))
        with self.assertRaises(CheckpointError):
            standby.effective_authority_home(self.config,request["binding"])
