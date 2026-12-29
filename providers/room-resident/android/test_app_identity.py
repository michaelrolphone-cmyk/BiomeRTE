import base64
import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch
import app_identity

def row(pkg,label):
    return pkg.encode()+b"\t"+base64.b64encode(label.encode())+b"\n"

class Labels(unittest.TestCase):
    def test_exact_unicode_and_unknown(self):
        raw=row("org.example.alpha","Café 🎵")+row("org.example.beta","org.example.beta")+row("org.example.other","Unrequested")+b"org.example.beta\tbad!\n"
        self.assertEqual(app_identity.parse(raw,{"org.example.alpha","org.example.beta"}),{"org.example.alpha":"Café 🎵"})

    def test_async_cache_preserves_observed_timestamp_and_filters_identity(self):
        inv=app_identity.Inventory(Mock())
        self.addCleanup(inv.close)
        inv.worker=Mock()
        job=Future()
        inv.worker.submit.return_value=job
        app="org.example.alpha";other="org.example.other"
        screen={"package":app,"focusWindow":{"resumedPackage":other}}
        inv.update(screen,[app],1)
        self.assertNotIn("appIdentities",screen)
        inv.worker.submit.assert_called_once()
        sig=("fixture",)
        job.set_result(({app:"Alpha",other:"Other"},12.5,sig))
        next_screen={"package":app,"focusWindow":{"resumedPackage":other}}
        inv.update(next_screen,[app],1)
        self.assertEqual(next_screen["appIdentities"],[{"package":app,"label":"Alpha","source":app_identity.SOURCE}])
        self.assertEqual(next_screen["foregroundAppIdentity"]["package"],app)
        self.assertEqual(next_screen["resumedAppIdentity"]["package"],other)
        self.assertEqual(next_screen["appIdentitiesObservedAt"],12.5)
        self.assertEqual(inv.signature,sig)
        inv.worker.submit.assert_called_once()
        protected={"package":other,"focusWindow":{"resumedPackage":other},"sensitive":True}
        inv.update(protected,[app],2)
        self.assertNotIn("foregroundAppIdentity",protected)
        self.assertNotIn("resumedAppIdentity",protected)
        self.assertEqual(protected["appIdentitiesObservedAt"],12.5)
        self.assertEqual(len(protected["appIdentities"]),1)

    @patch.dict("os.environ",{"ANDROID_HOME":"/fixture"},clear=True)
    @patch("app_identity._built_helper")
    def test_no_resource_read_for_unchanged_native_signature(self,build):
        adb=Mock(side_effect=[b"package:org.example.alpha versionCode:1",b"en-US"])
        requested={"org.example.alpha"}
        signature=(tuple(requested),(b"package:org.example.alpha versionCode:1",),b"en-US")
        self.assertEqual(app_identity.query(adb,requested,signature),(None,None,signature))
        build.assert_not_called()
        self.assertEqual(adb.call_count,2)

    @patch.dict("os.environ",{"ANDROID_HOME":"/fixture"},clear=True)
    @patch("app_identity._built_helper",return_value="/fixture.jar")
    def test_resource_query_and_cleanup(self,build):
        package="org.example.alpha"
        adb=Mock(side_effect=[b"package:org.example.alpha versionCode:2",b"en-US",b"",row(package,"Alpha"),b""])
        labels,stamp,signature=app_identity.query(adb,{package})
        self.assertEqual(labels,{package:"Alpha"})
        self.assertIsNotNone(stamp)
        self.assertEqual(adb.call_args_list[-1].args[:3],("shell","rm","-f"))
        self.assertEqual(adb.call_args_list[-2].args[-1],package)
        self.assertEqual(signature[0],(package,))
