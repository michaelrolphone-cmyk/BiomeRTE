"""macOS recovery for incomplete ARP entries on a paired rover LAN.

Only ask the configured peer itself, using this interface's current addresses.
Never add entries, override a conflict or discover other hosts. The kernel
processes replies and existing authenticated transports retain their checks.
"""
import ctypes
import ipaddress
import json
import re
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path


def mac(value):
    if not re.fullmatch(r'(?:[0-9a-fA-F]{1,2}:){5}[0-9a-fA-F]{1,2}', value):
        raise ValueError('invalid hardware address')
    result = bytes(int(part, 16) for part in value.split(':'))
    if result[0] & 1 or not any(result):
        raise ValueError('expected a unicast address')
    return result


def targets(config, interface, table):
    name = config['interface']
    hardware = re.search(r'\bether (\S+)', interface)
    address = re.search(r'\binet ([0-9.]+) netmask (0x[0-9a-f]+)', interface)
    if not hardware or not address or 'status: active' not in interface:
        return []
    local = mac(hardware[1])
    if local != mac(config['interface_mac']):
        return []
    ip = ipaddress.IPv4Address(address[1])
    net = ipaddress.IPv4Network(config['network'])
    if ip not in net or int(net.netmask) != int(address[2], 16):
        return []
    entries = {}
    for line in table.splitlines():
        row = re.search(r'\(([0-9.]+)\) at (\S+) on (\S+)', line)
        if row and row[3] == name:
            entries[row[1]] = row[2]
    output = []
    for host, identity in config['devices'].items():
        peer = ipaddress.IPv4Address(host)
        dest = mac(identity)
        if (peer not in net or peer in (ip, net.broadcast_address, net.network_address)
                or local == dest or entries.get(host) != '(incomplete)'):
            continue
        # A DHCP move learned by macOS takes precedence over the saved IP.
        if any(key != host and value != '(incomplete)' and
               re.fullmatch(r'(?:[0-9a-fA-F]{1,2}:){5}[0-9a-fA-F]{1,2}', value)
               and bytes(int(v, 16) for v in value.split(':')) == dest
               for key, value in entries.items()):
            continue
        output.append((peer, dest, ip, local))
    return output


def request(peer, dest, ip, local):
    # Ethernet/IPv4 ARP request with unknown target hardware, never a reply.
    return (dest + local + struct.pack('!HHHBBH', 0x806, 1, 0x800, 6, 4, 1)
            + local + ip.packed + bytes(6) + peer.packed)


def send(name, pending):
    lib = ctypes.CDLL('/usr/lib/libpcap.A.dylib')
    lib.pcap_open_live.restype = ctypes.c_void_p
    lib.pcap_sendpacket.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.pcap_close.argtypes = [ctypes.c_void_p]
    error = ctypes.create_string_buffer(256)
    handle = lib.pcap_open_live(name.encode(), 1, 0, 100, error)
    if not handle:
        raise OSError(error.value)
    try:
        for item in pending:
            payload = request(*item)
            if lib.pcap_sendpacket(handle, payload, len(payload)) != 0:
                raise OSError('ARP refresh failed')
    finally:
        lib.pcap_close(handle)


def check(config):
    table = subprocess.check_output(['/usr/sbin/arp', '-an'], text=True, timeout=3)
    if '(incomplete)' not in table:
        return
    interface = subprocess.check_output(['/sbin/ifconfig', config['interface']], text=True, timeout=3)
    pending = targets(config, interface, table)
    if pending:
        send(config['interface'], pending)


def main():
    config = json.loads(Path(sys.argv[1]).read_text())
    if sys.platform != 'darwin' or not re.fullmatch(r'en[0-9]+', config['interface']):
        raise ValueError('expected a paired macOS interface')
    if not 1 <= len(config['devices']) <= 2:
        raise ValueError('expected a paired rover')
    while True:
        try:
            check(config)
        except (OSError, subprocess.SubprocessError) as exc:
            if '--once' in sys.argv:
                raise
            print(type(exc).__name__, file=sys.stderr)
            time.sleep(25)
        if '--once' in sys.argv:
            return
        time.sleep(5)


if __name__ == '__main__':
    main()
