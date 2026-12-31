"""Owner-only Play sign-in and restoration using a temporary agent profile."""
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import play_avd as play
import play_signin as owner


class OwnerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name).resolve()/"data"
        self.a = play.parse(["run", "--data", str(self.data), "--sdk", str(self.data/"sdk"),
                             "--apk", str(self.data/"room.apk"), "--console-port", "5576"])
        self.cfg = play.agent(self.a)
        self.raw = plistlib.dumps(self.cfg)
        self.agent = self.data.parent/"phone.plist"
        self.agent.write_bytes(self.raw)
        self.live = dict(online=True, appOnline=True, screen=True, paused=False, action="wait",
                         handset=dict(device="play", apps=[play.handset.PLAY, play.bridge.APP]))
        for obj, name, value in ((play, "PLIST", self.agent), (play.time, "sleep", Mock())):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_uses_exact_enrolled_profile_and_refuses_docker(self):
        with patch.object(play, "check_avd") as check:
            a, raw = owner.profile()
            self.assertEqual((raw,a.serial,a.data), (self.raw,"emulator-5576",self.data))
            check.assert_called_once_with(a)
            for update in ({"ProgramArguments":["/bin/bash","mac.sh"]},
                           {"Label":"other"}, {"EnvironmentVariables":{}},
                           {"ProgramArguments":self.cfg["ProgramArguments"]+["--port","3456"]}):
                self.agent.write_bytes(plistlib.dumps(dict(self.cfg,**update)))
                with self.assertRaises(RuntimeError):
                    owner.profile()

    def test_prior_pause_and_unpause_on_window_close_or_error(self):
        for paused in (True,False):
            for failure in (None, KeyboardInterrupt, RuntimeError):
                self.a.action="run"
                with self.subTest(paused=paused, failure=failure), \
                        patch.object(owner,"loaded",return_value=True), \
                        patch.object(play,"state",return_value=dict(self.live,paused=paused)), \
                        patch.object(owner,"pause") as set_pause, patch.object(play,"unload") as unload, \
                        patch.object(owner,"restore") as restore, patch.object(play,"start",side_effect=failure) as start:
                    if failure:
                        with self.assertRaises(failure):
                            owner.session(self.a,self.raw)
                    else:
                        owner.session(self.a,self.raw)
                    self.assertEqual(self.a.action,"owner")
                    start.assert_called_once_with(self.a)
                    unload.assert_called_once_with()
                    restore.assert_called_once_with(self.a,self.raw)
                    self.assertEqual([c.args[1] for c in set_pause.call_args_list], [] if paused else [True,False])

    def test_refuse_foreign_or_inflight_handset(self):
        for state in [dict(self.live, handset={"device":"physical","physical":True}),
                      dict(self.live,action="phone"),dict(self.live,handset=dict(device="play",busy=True))]:
            with patch.object(owner,"loaded",return_value=True),patch.object(play,"state",return_value=state), \
                    patch.object(owner,"pause") as pause,patch.object(play,"unload") as unload:
                with self.assertRaises(RuntimeError):
                    owner.session(self.a,self.raw)
                pause.assert_not_called()
                unload.assert_not_called()

    def test_retry_registration_after_drain_and_wait_for_play(self):
        with patch.object(owner,"loaded",return_value=False), \
                patch.object(play,"state",side_effect=[self.live,dict(online=False),dict(online=False),self.live]), \
                patch.object(play,"launch",side_effect=[Mock(returncode=1),Mock(returncode=0)]) as ctl:
            owner.restore(self.a,self.raw)
            self.assertEqual(ctl.call_count,2)
            self.assertEqual(ctl.call_args.args,("bootstrap",play.SERVICE.rsplit("/",1)[0],str(self.agent)))
            self.assertEqual(self.agent.read_bytes(), self.raw)

    def test_failure_restores_pause_and_never_replaces_foreign_registration(self):
        with patch.object(owner,"loaded",return_value=True),patch.object(play,"state",return_value=self.live), \
                patch.object(owner,"pause") as pause,patch.object(play,"unload"), \
                patch.object(play,"start",side_effect=lambda _:self.agent.write_bytes(b"changed")), \
                patch.object(play,"launch") as ctl:
            with self.assertRaisesRegex(RuntimeError,"registration changed"):
                owner.session(self.a,self.raw)
            self.assertEqual(self.agent.read_bytes(),b"changed")
            ctl.assert_not_called()
            self.assertEqual([c.args[1] for c in pause.call_args_list],[True,False])
