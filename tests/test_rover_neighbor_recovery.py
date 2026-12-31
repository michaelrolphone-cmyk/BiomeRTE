"""Regression checks for a paired board visible only by unicast after boot."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "deploy/host-io/rover_neighbor_recovery.py"
spec = importlib.util.spec_from_file_location("neighbor_recovery", path)
nr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nr)

CFG = dict(interface='en1', interface_mac='02:00:00:00:00:01', network='192.168.1.0/24',
           devices={'192.168.1.76':'02:00:00:00:01:02', '192.168.1.9':'02:00:00:00:01:03'})
IF = 'ether 02:00:00:00:00:01\n inet 192.168.1.65 netmask 0xffffff00\n status: active'
MISS = '? (192.168.1.76) at (incomplete) on en1 ifscope [ethernet]'


class Recovery(unittest.TestCase):
    def test_pending_peer_only(self):
        rows = nr.targets(CFG, IF, MISS+'\n'+MISS.replace('.76)', '.3)'))
        self.assertEqual(len(rows), 1)
        self.assertEqual(nr.request(*rows[0]).hex(),
                         '02000000010202000000000108060001080006040001'
                         '020000000001c0a80141000000000000c0a8014c')

    def test_absent_resolved_and_conflicting_neighbors_left_alone(self):
        for row in ('', MISS.replace('(incomplete)', '2:0:0:0:1:2'),
                    MISS.replace('(incomplete)', '2:0:0:0:2:3'), MISS.replace('en1', 'en3'),
                    MISS+'\n? (192.168.1.77) at 2:0:0:0:1:2 on en1'):
            self.assertEqual(nr.targets(CFG, IF, row), [])

    def test_no_refresh_on_unexpected_network(self):
        for interface in (IF.replace('active', 'inactive'), IF.replace('.1.', '.2.'),
                          IF.replace('ff00','0000'), IF.replace('00:01', '00:02')):
            self.assertEqual(nr.targets(CFG, interface, MISS), [])

    def test_restored_route_stops_requests(self):
        replies = [MISS, IF, MISS.replace('(incomplete)', '2:0:0:0:1:2')]
        with patch.object(nr.subprocess,'check_output',side_effect=replies), patch.object(nr,'send') as send:
            nr.check(CFG)
            nr.check(CFG)
            send.assert_called_once_with('en1',nr.targets(CFG,IF,MISS))
