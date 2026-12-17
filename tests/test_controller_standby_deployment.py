import asyncio
from contextlib import contextmanager
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

from biomerte import service_daemon
from tests.test_service_adapters import staged_manifest

source = Path(__file__).resolve().parents[1] / "deploy/controller-authority/standby_config.py"
spec = importlib.util.spec_from_file_location("standby_config", source)
config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(config)


class StandbyMount(unittest.TestCase):
    def setUp(self):
        self.service = dict(authority_kind="controller", service_id="test-service", authority_id="1"*64,
                            authority_home="/state/home", checkpoint_db="/state/head.sqlite", private_dir="/config")
        self.manifest = staged_manifest(authority=dict(kind="controller", id="1"*64))

    def test_host_specific_storage_keeps_one_manifest_and_pairs_helper_with_child(self):
        settings = {"adapters":{"existing":{"service_id":"other"}}, "bindings":{"old":{"source":"/old"}}}
        mac = config.prepare(self.service,self.manifest,settings,volume="mac-standby")
        pi = config.prepare(self.service,self.manifest,{},source="/mnt/spare/private/controller")
        self.assertEqual(mac["manifest.json"],pi["manifest.json"])
        self.assertEqual(mac["host-settings.json"]["adapters"],settings["adapters"])
        self.assertEqual(mac["host-settings.json"]["bindings"]["old"],settings["bindings"]["old"])
        for case,source,kind in ((mac,"mac-standby","volume"),(pi,"/mnt/spare/private/controller","bind")):
            self.assertEqual(case["helper-mount.json"],dict(Type=kind,Target=config.TARGET,Source=source,ReadOnly=False))
            self.assertEqual(case["manifest.json"]["mounts"][-1]["target"],case["service.json"]["controller_standby_root"])
        self.assertEqual(mac,config.prepare(mac["service.json"],mac["manifest.json"],mac["host-settings.json"],volume="mac-standby"))
        self.assertNotIn("controller_standby_root",self.service)
        with self.assertRaises(ValueError):
            config.prepare(mac["service.json"],mac["manifest.json"],mac["host-settings.json"],volume="switched")
        with self.assertRaises(ValueError):
            config.prepare(dict(self.service,authority_id="2"*64),self.manifest,{},volume="other")
        with self.assertRaises(ValueError):
            config.prepare(self.service,self.manifest,settings,source="/old")


class ActiveSlot(unittest.IsolatedAsyncioTestCase):
    async def test_daemon_holds_home_during_startup_and_until_cancelled_service_exits(self):
        entered,held=asyncio.Event(),[]
        settings=dict(authority_home="/base",authority_kind="controller",controller_standby_root="/standby")
        @contextmanager
        def hold(configuration,binding):
            self.assertIs(configuration,settings)
            self.assertEqual(binding,{"grant":"current"})
            held.append(True)
            try:
                yield "/standby/slots/a"
            finally:
                held.pop()

        async def work(configuration,role):
            self.assertTrue(held)
            self.assertEqual((configuration["authority_home"],role),("/standby/slots/a","authority"))
            entered.set()
            try:
                await asyncio.Future()
            finally:
                self.assertTrue(held)

        with patch("biomerte.controller_standby.hold_authority_home",hold), \
             patch.object(service_daemon,"env_binding",return_value={"grant":"current"}), \
             patch.object(service_daemon,"serve",work):
            task=asyncio.create_task(service_daemon.run(settings,"authority"))
            await asyncio.wait_for(entered.wait(),2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(held)
        self.assertEqual(settings["authority_home"],"/base")
