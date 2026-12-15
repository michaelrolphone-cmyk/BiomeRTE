import socket
import subprocess
import unittest
from unittest.mock import patch

from firmware.spider.tools import actuator_ota as ota


MAC = "d8:f1:5b:0e:97:31"
LAST = "192.0.2.67"
MOVED = "192.0.2.77"


class ActuatorDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.cache = self.enter_patch(patch.object(ota, "neighbor_addresses"))
        self.dns = self.enter_patch(patch.object(ota.socket, "gethostbyname_ex"))
        self.dns.side_effect = socket.gaierror()
        self.ping = self.enter_patch(patch.object(ota.subprocess, "run"))

    def enter_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def locate(self):
        return ota.locate_actuator("spider-actuator.local", LAST, MAC)

    def test_cold_cache_is_probed_without_dns_or_echo_reply(self):
        self.cache.side_effect = [set(), {LAST}]
        self.ping.return_value.returncode = 1
        self.assertEqual(self.locate(), LAST)
        self.assertEqual(self.ping.call_args.args[0][-1], LAST)
        self.dns.assert_not_called()

    def test_echo_from_reassigned_address_without_matching_mac_is_rejected(self):
        self.cache.return_value = set()
        self.ping.return_value.returncode = 0
        self.assertIsNone(self.locate())

    def test_stale_old_entry_does_not_hide_new_mdns_address(self):
        self.cache.side_effect = [{LAST}, {LAST}, {LAST, MOVED}]
        self.ping.side_effect = [subprocess.TimeoutExpired("ping", 3), subprocess.CompletedProcess([], 0)]
        self.dns.side_effect = None
        self.dns.return_value = ("spider-actuator.local", [], [MOVED])
        self.assertEqual(self.locate(), MOVED)
        self.assertEqual([call.args[0][-1] for call in self.ping.call_args_list], [LAST, MOVED])

    def test_new_matching_neighbor_is_tried_without_mdns(self):
        self.cache.return_value = {MOVED}
        self.ping.return_value.returncode = 0
        self.assertEqual(self.locate(), MOVED)


class NeighborTableTests(unittest.TestCase):
    def test_macos_unpadded_octets_and_incomplete_entries(self):
        table = (f"? ({LAST}) at (incomplete) on en1 ifscope [ethernet]\n"
                 f"? ({MOVED}) at d8:f1:5b:e:97:31 on en1 ifscope [ethernet]\n")
        with patch.object(ota.sys, "platform", "darwin"), patch.object(ota.subprocess, "check_output", return_value=table):
            self.assertEqual(ota.neighbor_addresses(MAC), {MOVED})

    def test_linux_uses_only_complete_arp_entries(self):
        table = ("IP address HW type Flags HW address Mask Device\n"
                 f"{LAST} 0x1 0x0 {MAC} * wlan0\n{MOVED} 0x1 0x2 {MAC} * wlan0\n")
        with patch.object(ota.sys, "platform", "linux"), patch.object(ota.Path, "read_text", return_value=table):
            self.assertEqual(ota.neighbor_addresses(MAC), {MOVED})
