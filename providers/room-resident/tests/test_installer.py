from types import SimpleNamespace
import unittest
from unittest.mock import call, patch
import install_mac as installer


class LaunchTest(unittest.TestCase):
    @patch('install_mac.time.sleep')
    def test_wait_for_new_process_not_draining_server(self, sleep):
        old = SimpleNamespace(stdout=b'\tpid = 123\n')
        new = SimpleNamespace(stdout=b'\tpid = 456\n')
        with patch.object(installer, 'launch', side_effect=[
                old, None, old, SimpleNamespace(stdout=b''), new]) as launch:
            installer.restart('gui/501/example')
            self.assertEqual(launch.call_args_list.count(
                call('kill', 'SIGTERM', 'gui/501/example')), 1)
            self.assertEqual(sleep.call_count, 2)

    def test_update_keeps_wifi_disabled(self):
        with patch.object(installer, 'verify_assets') as verify, \
             patch.object(installer, 'restart') as restart, \
             patch.object(installer, 'launch', return_value=SimpleNamespace(returncode=1)):
            installer.refresh_browser('gui/501')
            verify.assert_called_once()
            restart.assert_not_called()

    def test_wifi_refresh_follows_loopback_and_honors_pin(self):
        args = ['python3', str(installer.ROOT/'lan.py'), '--pin', 'original']
        config = installer.plistlib.dumps({'ProgramArguments': args})
        order = []
        with patch.object(installer.Path, 'read_bytes', return_value=config), \
             patch.object(installer, 'verify_assets', side_effect=lambda f: order.append(f().host)), \
             patch.object(installer, 'restart', side_effect=order.append), \
             patch.object(installer, 'launch', return_value=SimpleNamespace(returncode=0)), \
             patch.object(installer.ssl, 'create_default_context'), \
             patch.object(installer.lan, 'pinned_network') as discover:
            address = SimpleNamespace(ip='192.168.1.2')
            discover.side_effect = ValueError('changed')
            with self.assertRaisesRegex(RuntimeError, 'network pin'):
                installer.refresh_browser('gui/501')
            self.assertEqual(order, ['127.0.0.1'])
            order.clear()
            discover.side_effect = None
            discover.return_value = address, 'host.local', 'original'
            installer.refresh_browser('gui/501')
            self.assertEqual(order, ['127.0.0.1', 'gui/501/org.biomerte.room-lan', '192.168.1.2'])

    @patch('install_mac.time.sleep')
    def test_asynchronous_removal(self, sleep):
        late = SimpleNamespace(returncode=5, stderr=b'Input/output error')
        done = SimpleNamespace(returncode=0)
        with patch.object(installer, 'enrolled', side_effect=[True,False,False,False]), \
             patch.object(installer, 'launch', side_effect=[late,done]) as launch:
            installer.load_agent('gui/501', 'a.plist')
            self.assertEqual(launch.call_count, 2)

    @patch('install_mac.time.sleep')
    def test_unknown_reply_does_not_duplicate_service(self, sleep):
        late = SimpleNamespace(returncode=5, stderr=b'Input/output error')
        with patch.object(installer, 'enrolled', side_effect=[False,True]), \
             patch.object(installer, 'launch', return_value=late) as launch:
            installer.load_agent('gui/501', 'a.plist')
            self.assertEqual(launch.call_count, 1)
