from types import SimpleNamespace
import unittest
from unittest.mock import patch
import install_mac as installer


class LaunchTest(unittest.TestCase):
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
