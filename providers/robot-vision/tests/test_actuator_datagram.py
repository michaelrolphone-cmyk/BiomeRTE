import hashlib
import hmac
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from actuator_datagram import ActuatorDatagrams
from robot_motion import capture_binding
from sensor_push import ClockAlignment
from test_wireless_actuator import SOURCE, TOKEN, tick


class DatagramFeedback(unittest.TestCase):
    def setUp(self):
        now = time.monotonic()
        first = tick(1)
        clock = ClockAlignment()
        clock.observe(first["boot_id"], now - .01, now, first["capture_monotonic_us"],
                      first["capture_monotonic_us"])
        self.control = SimpleNamespace(packet=first, clock=clock, binding=capture_binding(first))
        self.control.observe = lambda p, interval: setattr(self.control, "packet", p)
        self.rx = SimpleNamespace(config={"actuator_token": TOKEN, "actuator_receiver_id": SOURCE},
                                  actuator_socket=SimpleNamespace(remote_address=("127.0.0.1", 8000)),
                                  stream=SimpleNamespace(service=SimpleNamespace(config={"robot": {"id":"spider"}}),
                                                         publish_actuator=Mock()), control=self.control)
        self.channel = ActuatorDatagrams(self.rx)
        self.transport = Mock()
        self.channel.connection_made(self.transport)
        self.peer = ("127.0.0.1", 9000)

    def signed(self, value):
        body = json.dumps(value).encode()
        return hmac.digest(TOKEN.encode(), body, hashlib.sha256) + body

    def test_only_new_feedback_from_bound_board_selects_a_command_peer(self):
        new = tick(3)
        packet = self.signed(new)
        for invalid, source in ((packet, ("127.0.0.2", 9000)), (b'0' + packet[1:], self.peer),
                                (self.signed({**new, "boot_id": "other"}), self.peer)):
            self.channel.datagram_received(invalid, source)
        self.channel.send_command("unbound")
        self.transport.sendto.assert_not_called()
        self.channel.datagram_received(packet, self.peer)
        self.channel.datagram_received(self.signed(tick(2)), self.peer)
        self.channel.datagram_received(packet, self.peer)
        self.rx.stream.publish_actuator.assert_called_once()
        self.assertEqual(self.control.packet["stream_sequence"], 3)
        self.channel.send_command("signed-board-command")
        self.transport.sendto.assert_called_once_with(b"signed-board-command", self.peer)
        self.control.binding = ("changed",)
        self.channel.send_command("late")
        self.transport.sendto.assert_called_once()
