"""Latest-state datagrams bound to the actuator's authenticated WebSocket session."""
import asyncio
import hashlib
import hmac
import json
import time

from spider_actuator import validate_tick


class ActuatorDatagrams(asyncio.DatagramProtocol):
    def __init__(self, receiver):
        self.receiver = receiver
        self.key = receiver.config["actuator_token"].encode()
        self.peer = self.binding = self.transport = None
        self.last_seen = 0.
        self.packets = self.commands = 0

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        control = self.receiver.control
        socket = self.receiver.actuator_socket
        if not socket or not control or not control.packet or not control.clock:
            return
        if addr[0] != socket.remote_address[0] or not 32 < len(data) <= 2300:
            return
        tag, body = data[:32], data[32:]
        if not hmac.compare_digest(tag, hmac.digest(self.key, body, hashlib.sha256)):
            return
        now = time.monotonic()
        try:
            packet = json.loads(body)
            binding = validate_tick(packet, self.receiver.config["actuator_receiver_id"],
                                    self.receiver.stream.service.config["robot"]["id"])
            if (binding != control.binding or control.clock.boot != binding[1] or
                    packet["stream_sequence"] <= control.packet["stream_sequence"] or
                    packet["capture_monotonic_us"] < control.packet["capture_monotonic_us"]):
                return
            interval = control.clock.capture_interval(packet, now)
            if now - interval[1] > 1:
                return
        except (ValueError, TypeError, AttributeError, KeyError):
            return
        self.peer, self.binding, self.last_seen = addr, binding, now
        self.packets += 1
        packet["host_received_monotonic_s"] = now
        control.observe(packet, interval)
        self.receiver.stream.publish_actuator(packet, interval)

    def active(self):
        control = self.receiver.control
        return (self.peer is not None and self.receiver.actuator_socket is not None
                and control is not None and control.packet is not None and control.binding == self.binding
                and time.monotonic() - self.last_seen <= 3)

    def send_command(self, body):
        if self.active():
            self.transport.sendto(body.encode(), self.peer)
            self.commands += 1
