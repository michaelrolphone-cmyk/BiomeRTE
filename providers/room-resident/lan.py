"""Optional private Wi-Fi access for the room owner on macOS.

Start the room first. Run python3 lan.py for this session or add --install
to start on login. Use --uninstall to remove only this LaunchAgent.
Installation pins the interface, subnet, router and Bonjour host. The
listener follows DHCP address changes only on that same trusted network.
Browse to https://<Mac Bonjour name>.local:18766 on the same subnet.
The self-signed leaf is in data/lan/room.crt. Check its --fingerprint output
against the Mac over an independent trusted channel before entering the
room's private access key. If the browser cannot verify the fingerprint,
use a trusted local tunnel instead. Recheck after a DHCP or hostname change.
The proxy never installs a CA, opens the firewall, or registers public DNS.
"""
import argparse
import base64
from collections import deque
import json
import secrets
import time
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import os
from pathlib import Path
import plistlib
import re
import select
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading

DATA = Path.home() / '.local/share/biome-room/data'
LABEL = 'org.biomerte.room-lan'
PORT = 18766
UPSTREAM = ('127.0.0.1', 18765)
PRIVATE = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
PUBLIC = {'/native_contact_client.js','/native_fitted_lower.js','/native_fitted_runtime.js','/native_paired_wardrobe.js','/textile_assembly_manifold.js','/textile_bound_contact.js','/textile_chart_refine.js','/textile_contact_patch.js','/textile_dressing_equilibrium.js','/textile_dressing_seam.js','/textile_global_step.js','/textile_initial_placement.js','/textile_intrinsic_contact.js','/textile_kinematic_surface.js','/textile_metric_audit.js','/textile_refined_render.js','/textile_sewn_embedding.js','/textile_static_contact.js','/textile_transition_embedding.js','/textile_contact_metric.js','/', '/app.js','/textile_local_trial.js', '/observer_rtc.js','/observer_scene.js','/compute_contact.js', '/bedroom.js', '/body.js','/articulation.js','/body_tactile.js', '/room.css','/gallery.js','/training.js','/sensenova-ui.js','/room_thread.js','/college_inventory.js','/optics.js',
          '/motion.js','/hands.js','/objects.json','/textile_mesh.js','/textile_physics.js','/textile_async.js','/textile_remote_client.js','/textile_attachment_geometry.js','/wardrobe_textiles.js','/textile_shell.js','/textile_contact.js','/textile_presets.js','/textile_shop.js','/textile_view.js','/room_fabric.js','/room_fabric_rest.json','/garments.js','/portrait_hair.js','/hair_pigment.json','/tool_contact.js','/fit.js','/brush.js','/film.js','/view_capture.js'}
PUBLIC.update({'/physical_recovery.js','/capture_scene.js','/physical_attention.js','/physical_lod.js','/room_textile_lod.js','/physical_sleep.js','/host_checkpoint.js','/capture_material.js','/capture_contact.js','/capture_replay.js','/adaptive_garment.js','/cloud-shorts-pattern.js','/ivory-cloud.js','/ivory-pattern.js','/outfit-audit.js','/pattern-sections.js','/sewn-pattern.js','/solved_geometry.js','/textile_occupancy.js'})
GET = {'/api/physics-device', '/api/play-terms', '/api/personality-instructions', '/model/portrait.gz', '/model/face.png', '/api/state', '/api/thread', '/api/screen.png'}
POST = {'/api/physics-device', '/api/play-setup', '/api/phone-goal', '/api/thread', '/api/pause', '/api/sleep', '/api/phone-control',
        '/api/observer','/api/fabric','/api/textiles','/api/style','/api/memory','/api/personality-instructions'}


def local_interface(ip, mask):
    interface = ipaddress.IPv4Interface((ip, mask))
    if not any(interface.network.subnet_of(n) for n in PRIVATE):
        raise ValueError('Private IPv4 required')
    return interface


def output(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=10, text=True).strip()


def discover(expected_interface=None, *, original_ip=None):
    route = output('/sbin/route', '-n', 'get', 'default')
    match = re.search(r'^\s*interface:\s*(en[0-9]+)\s*$', route, re.M)
    if not match:
        raise ValueError('No primary Ethernet or Wi-Fi interface')
    interface = match[1]
    if expected_interface and interface != expected_interface:
        raise ValueError('Unexpected default interface')
    ip = output('/usr/sbin/ipconfig', 'getifaddr', interface)
    config = output('/sbin/ifconfig', interface)
    mask = re.search(r'\binet ' + re.escape(ip) + r'\s+netmask (0x[0-9a-fA-F]+)', config)
    if not mask:
        raise ValueError('No netmask')
    name = output('/usr/sbin/scutil', '--get', 'LocalHostName').lower()
    if not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', name):
        raise ValueError('Invalid Bonjour hostname')
    address = local_interface(ip, str(ipaddress.IPv4Address(int(mask[1], 16))))
    gateway = re.search(r'^\s*gateway:\s*([.0-9]+)\s*$', route, re.M)
    if not gateway or ipaddress.IPv4Address(gateway[1]) not in address.network:
        raise ValueError('No local IPv4 gateway')
    arp = output('/usr/sbin/arp', '-n', gateway[1])
    mac = re.search(r' at ((?:[0-9a-f]{1,2}:){5}[0-9a-f]{1,2}) on ' + interface + r'\b', arp, re.I)
    if not mac:
        raise ValueError('No active gateway')
    original = address
    if original_ip is not None:
        original = ipaddress.IPv4Interface((original_ip, address.network.prefixlen))
        if original.network != address.network:
            raise ValueError('Wi-Fi subnet changed')
    identity = f'{interface} {original} {gateway[1]} {mac[1].lower()} {name}'
    return address, name + '.local', hashlib.sha256(identity.encode()).hexdigest()


def pinned_network(data, pin, interface=None):
    """Verify the original pin even after a lease renewal. Never learn a new router."""
    current = discover(interface)
    address, name, active_pin = current
    baseline = data/'lan'/'network.json'
    if active_pin == pin:
        original_ip = str(address.ip)
    else:
        saved = json.loads(baseline.read_bytes()) if baseline.is_file() else {}
        if saved.get('pin') == pin:
            original_ip = saved['ip']
        else:
            # Existing installations recorded the old address in the TLS
            # identity. It is only a candidate. The pinned digest must match.
            identity = (data/'lan'/'identity').read_text()
            if not identity.startswith(f'DNS:{name},IP:'):
                raise ValueError('Wi-Fi hostname changed')
            original_ip = identity.split('IP:', 1)[1]
        check = discover(interface, original_ip=original_ip)
        if check[:2] != current[:2] or not hmac.compare_digest(check[2], pin):
            raise ValueError('Wi-Fi network pin changed')
    # Persist before certificate renewal replaces the previous IP address.
    record = dict(pin=pin, ip=original_ip)
    if not baseline.exists() or json.loads(baseline.read_bytes()) != record:
        save_auth(baseline.parent, baseline.name, record)
    return current


def check_key(data):
    path = data / 'owner.token'
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError('Owner token permissions')
    key = path.read_bytes().strip()
    if not re.fullmatch(rb'[a-zA-Z0-9_-]{24,256}', key):
        raise ValueError('Owner token unavailable')
    return b'Bearer ' + key


def certificate(directory, ip, name):
    """Issue a server-only leaf for this address and keep its key private."""
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_mode & 0o077:
        raise ValueError('Private directory required')
    cert, key = directory/'room.crt', directory/'room.key'
    identity = f'DNS:{name},IP:{ip}'
    record = directory/'identity'
    openssl = '/usr/bin/openssl'
    if (cert.is_file() and key.is_file() and record.is_file()
            and record.read_text() == identity and not key.stat().st_mode & 0o077
            and subprocess.run([openssl, 'x509', '-in', cert, '-noout', '-checkend', '86400'],
                               capture_output=True, timeout=10).returncode == 0):
        return cert, key
    with tempfile.TemporaryDirectory(dir=directory) as td:
        tmp = Path(td)
        config = tmp/'tls.cnf'
        config.write_text(f"""[req]
distinguished_name=dn
prompt=no
x509_extensions=server
[dn]
CN=Biome room owner
[server]
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName={identity}
""")
        subprocess.run([openssl, 'req', '-x509', '-sha256', '-newkey', 'rsa:2048',
                        '-nodes', '-days', '365', '-config', config, '-out', tmp/cert.name,
                        '-keyout', tmp/key.name], capture_output=True, check=True, timeout=30)
        (tmp/key.name).chmod(0o600)
        (tmp/record.name).write_text(identity)
        for path in (key, cert, record):
            os.replace(tmp/path.name, path)
    return cert, key


PAIR_LOCK = threading.Lock()


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def save_auth(directory, name, value):
    fd, path = tempfile.mkstemp(dir=directory)
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream)
    os.replace(path, directory / name)


def invite(data):
    """Single-use pairing code. Only its digest is stored."""
    code = secrets.token_hex(8)
    save_auth(data / 'lan', 'invite.json', dict(hash=digest(code), until=time.time() + 48*3600))
    return code


def exchange(data, code):
    folder = data / 'lan'
    with PAIR_LOCK:
        invitation = folder / 'invite.json'
        if not invitation.is_file(): return None
        grant = json.loads(invitation.read_bytes())
        if time.time() > grant['until'] or not hmac.compare_digest(grant['hash'], digest(code)):
            return None
        invitation.unlink()
        device = secrets.token_urlsafe(32)
        save_auth(folder, 'paired.json', dict(hash=digest(device)))
        return device


def paired(data, value):
    device = data / 'lan' / 'paired.json'
    if not device.is_file() or not value.startswith('Bearer '): return False
    return hmac.compare_digest(json.loads(device.read_bytes())['hash'], digest(value[7:]))


def owner_route(verb, path):
    """An explicit allowlist. A new loopback route always starts private."""
    if verb == 'GET':
        if re.fullmatch(r'/api/view-capture/[a-f0-9]{32}',path):return 'owner'
        if path in ('/api/sensenova/rented','/api/sensenova/android') or re.fullmatch(r'/api/sensenova/(?:android/)?command/[a-f0-9]{32}',path):return 'owner'
        if path in ('/api/training','/api/training/compute','/api/training/rented-captions') or re.fullmatch(r'/api/training/(?:preview/[a-f0-9]{32}/[0-9]+|run/[a-f0-9]{32}/adapter)',path): return 'owner'
        if path in ('/api/roll?work=1','/api/lora','/api/lora/settings','/api/image-prompt','/api/scene-description-prompt'): return 'owner'
        if re.fullmatch(r'/api/roll(?:/[a-f0-9]{32}(?:/(?:preview|master|controls|raw))?)?',path):
            return 'owner'
        if path in PUBLIC or re.fullmatch(r'/three/(?:[\w-]+/)*[\w-]+(?:\.[\w-]+)*\.js', path, re.ASCII):
            return 'static'
        if re.fullmatch(r'/api/memory(?:\?q=(?:[a-zA-Z0-9_.~+!*()-]|%[0-9a-fA-F]{2}){0,480})?',path):
            return 'owner'
        if path=='/api/training/caption-prompt' or path in GET or re.fullmatch(r'/api/image/[1-9][0-9]{0,18}|/model/(rose|sage|indigo)\.glb', path):
            return 'owner'
    if verb=='POST' and (path=='/api/training/groups' or re.fullmatch(r'/api/training/groups/[a-f0-9]{32}(?:/members)?',path)):return 'owner'
    if verb=='POST' and path in ('/api/sensenova/shadow','/api/sensenova/command','/api/sensenova/android/command'):return 'owner'
    if verb=='POST' and (path in ('/api/training/start','/api/training/prepare','/api/training/train','/api/training/compute','/api/training/caption-prompt','/api/training/recaption-all','/api/training/rented-captions') or re.fullmatch(r'/api/training/(?:chunk|frame)/[a-f0-9]{32}/[0-9]+|/api/training/(?:retry|describe|context|caption-control|caption-priority)/[a-f0-9]{32}|/api/training/run/[a-f0-9]{32}/(?:stop|resume|cuda-runtime)',path)): return 'owner'
    if verb == 'POST' and path in ('/api/lora/browse','/api/lora/import','/api/lora/settings','/api/model-work-priority','/api/image-prompt','/api/scene-description-prompt'): return 'owner'
    if verb == 'POST' and path == '/api/pair': return 'pair'
    if verb == 'POST' and (path=='/api/view-capture' or path in POST or re.fullmatch(r'/api/roll/[a-f0-9]{32}/(?:retry|cancel|transform|transform-rent|transform-local|delete|prompt|prioritize)',path)):
        return 'owner'
    return None


def ws_send(sock, opcode, data):
    n = len(data)
    size = (bytes([n]) if n < 126 else
            b'\x7e' + struct.pack('!H', n) if n <= 65535 else b'\x7f' + struct.pack('!Q', n))
    sock.sendall(bytes([128 | opcode]) + size + data)


def ws_message(sock):
    """One masked, bounded browser message. No compression or continuation frames."""
    end = time.monotonic() + 5

    def read(n):
        data = bytearray()
        while len(data) < n:
            if time.monotonic() >= end:
                raise TimeoutError
            chunk = sock.recv(n - len(data))
            if not chunk:
                raise EOFError
            data.extend(chunk)
        return data

    kind, length = read(2)
    if kind not in (0x81, 0x88, 0x89, 0x8a) or not length & 128:
        raise ValueError
    n = length & 127
    if n == 127 or (kind != 0x81 and n > 125):
        raise ValueError
    if n == 126:
        n = int.from_bytes(read(2), 'big')
        if not 126 <= n <= 4096:
            raise ValueError
    mask = read(4)
    data = bytes(b ^ mask[i % 4] for i, b in enumerate(read(n)))
    if kind == 0x88:
        raise EOFError
    if kind == 0x89:
        ws_send(sock, 10, data)
    if kind == 0x81:
        value = json.loads(data.decode('utf-8'))
        if not isinstance(value, dict):
            raise ValueError
        return value
    return None


def camera_post(auth, controls, *, stream):
    android=stream and controls=={'android':True}
    base={'viewer', 'lens', 'yaw', 'pitch', 'zoom', 'aspect'}
    if not android:
        # The first painted frame adds an ACK to every subsequent control,
        # including the first message after reconnect. Keep it and the exact
        # outstanding source IDs together through the WebSocket transport.
        if not isinstance(controls,dict):raise ValueError
        pins={'captureAck','capturePending'}
        if set(controls)&pins:
            if not pins<=controls.keys() or not isinstance(controls['capturePending'],list):
                raise ValueError
            if not all(isinstance(v,str) and re.fullmatch('[a-f0-9]{32}',v)
                       for v in [controls['captureAck'],*controls['capturePending']]):
                raise ValueError
        if (set(controls)-pins not in (base,base|{'panX','panY'})
                or not isinstance(controls['viewer'],str)
                or not re.fullmatch('[a-f0-9]{32}',controls['viewer'])):
            raise ValueError
    body = dict(controls) if android else dict(controls, waitForFrame=True)
    body['stream' if stream else 'control'] = True
    conn = http.client.HTTPConnection(*UPSTREAM, timeout=10 if stream else 2)
    try:
        conn.request('POST', '/api/observer', json.dumps(body),
                     {'Authorization': auth, 'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200 or (stream and
                response.headers.get_content_type() != 'application/x-room-stream'):
            response.close()
            raise OSError('Observer unavailable')
        return response
    finally:
        # The HTTP/1.0 response owns its file object until the reader closes it.
        conn.close()


def camera_records(response):
    with response:
        while True:
            header = response.read(4)
            size = int.from_bytes(header, 'big')
            if len(header) != 4 or not 6 <= size <= 4504100:
                return
            body = response.read(size)
            if len(body) != size or not 2 <= int.from_bytes(body[:4], 'big') <= min(size-4, 4096):
                return
            yield header + body


def verify_camera(server, bearer, auth):
    if (server.moved or not hmac.compare_digest(check_key(server.data), auth)
            or not (hmac.compare_digest(bearer.encode('ascii'), auth) or paired(server.data, bearer))):
        raise ValueError


def relay_camera(sock, server, hello):
    """Only the TLS thread touches the browser socket. Never queue old pictures."""
    if set(hello) != {'auth', 'controls'} or not isinstance(hello['auth'], str):
        raise ValueError
    bearer = hello['auth']
    auth = check_key(server.data)
    verify_camera(server, bearer, auth)
    response = camera_post(auth, hello['controls'], stream=True)
    viewer = hello['controls'].get('viewer')
    latest = deque(maxlen=1)
    ready, done = threading.Event(), threading.Event()

    def receive():
        try:
            for record in camera_records(response):
                if done.is_set():
                    break
                latest.append(record)
                ready.set()
        except (OSError, http.client.HTTPException):
            pass
        finally:
            done.set()
            ready.set()

    threading.Thread(target=receive, daemon=True).start()
    pending, next_update = None, 0
    try:
        while not done.is_set() or latest:
            for _ in range(8):
                if not sock.pending() and not select.select([sock], [], [], 0)[0]:
                    break
                message = ws_message(sock)
                if message is None:
                    continue
                if viewer and set(message) == {'controls'} and isinstance(message['controls'], dict):
                    pending = message['controls']
                    if pending.get('viewer') != viewer:
                        raise ValueError
                elif set(message) != {'ack'} or type(message['ack']) is not int:
                    raise ValueError
            if pending is not None and time.monotonic() >= next_update:
                verify_camera(server, bearer, auth)
                camera_post(auth, pending, stream=False).close()
                pending = None
                next_update = time.monotonic() + .06
            if ready.wait(.005):
                ready.clear()
                if latest:
                    verify_camera(server, bearer, auth)
                    ws_send(sock, 2, latest.pop())
    finally:
        done.set()


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def send_error(self, code, *args):
        self.close_connection = True
        self.send_response_only(code)
        self.send_header('Connection', 'close')
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        # Rejected POSTs can still have unread TLS body bytes. Finish the
        # response before the socket closes, so clients get the status code.
        self.connection.shutdown(socket.SHUT_WR)

    def handle_expect_100(self):
        self.send_error(417)
        return False

    def live(self):
        h = self.headers
        key = h.get('Sec-WebSocket-Key', '')
        if (self.request_version != 'HTTP/1.1' or len(h.get_all('Origin', [])) != 1
                or h.get('Upgrade', '').lower() != 'websocket'
                or 'upgrade' not in {t.strip().lower() for t in h.get('Connection', '').split(',')}
                or h.get_all('Sec-WebSocket-Version') != ['13']
                or h.get_all('Sec-WebSocket-Key') != [key]
                or not re.fullmatch('[A-Za-z0-9+/]{22}==', key)
                or 'Content-Length' in h or 'Transfer-Encoding' in h):
            return self.send_error(400)
        self.close_connection = True
        digest = hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()
        self.send_response_only(101)
        self.send_header('Upgrade', 'websocket')
        self.send_header('Connection', 'Upgrade')
        self.send_header('Sec-WebSocket-Accept', base64.b64encode(digest).decode())
        self.end_headers()
        sock = self.connection
        sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        sock.settimeout(3)
        code = 1000
        try:
            relay_camera(sock, self.server, ws_message(sock))
        except EOFError:
            pass
        except (ValueError, TypeError, RecursionError):
            code = 1008
        except (OSError, http.client.HTTPException):
            code = 1011
        ws_send(sock, 8, struct.pack('!H', code))

    def do_GET(self):
        h = self.headers
        host = h.get('Host', '').lower()
        # A link from another app may navigate to the public login shell.
        landing = self.command == 'GET' and self.path == '/' and h.get('Sec-Fetch-Mode') == 'navigate'
        if (len(h.get_all('Host', [])) != 1 or host not in self.server.authorities
                or any(origin.lower() != 'https://' + host for origin in h.get_all('Origin', []))
                or (not landing and h.get('Sec-Fetch-Site') == 'cross-site')):
            return self.send_error(403)
        if self.command == 'GET' and self.requestline.split()[1] == self.path == '/api/live':
            return self.live()
        route = owner_route(self.command, self.path)
        if route is None or self.requestline.split()[1] != self.path:
            return self.send_error(404)
        headers = {}
        if route == 'owner':
            try:
                auth = check_key(self.server.data)
            except (OSError, ValueError):
                return self.send_error(503)
            if (len(h.get_all('Authorization', [])) != 1
                    or not (hmac.compare_digest(h['Authorization'].encode('latin-1'), auth)
                            or paired(self.server.data, h['Authorization']))):
                return self.send_error(401)
            headers['Authorization'] = auth
        size = h.get('Content-Length', '0')
        if ('Transfer-Encoding' in h or len(h.get_all('Content-Length', [])) > 1
                or not re.fullmatch('[0-9]{1,5}', size)):
            return self.send_error(400)
        size = int(size)
        if self.command == 'POST':
            if not 0 < size <= (131072 if self.path=='/api/personality-instructions' else 65536 if self.path=='/api/style' or self.path.startswith('/api/training/chunk/') else 16384):
                return self.send_error(413)
            headers['Content-Type'] = 'application/json'
        elif size:
            return self.send_error(400)
        body = self.rfile.read(size) if size else None
        if size and len(body) != size:
            return self.send_error(400)
        if route == 'pair':
            if size > 100 or h.get('Content-Type') != 'application/json': return self.send_error(400)
            try: code = json.loads(body)['code']
            except (TypeError, KeyError, ValueError): return self.send_error(400)
            if not isinstance(code, str): return self.send_error(400)
            device = exchange(self.server.data, code)
            if not device: return self.send_error(401)
            result = json.dumps(dict(key=device)).encode()
            self.send_response_only(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(result)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(result)
            return
        if self.path=='/model/portrait.gz' or self.path.endswith('/master'):
            self.connection.settimeout(90)
        upstream = http.client.HTTPConnection(*UPSTREAM, timeout=10)
        started = False
        try:
            upstream.request(self.command, self.path, body, headers)
            response = upstream.getresponse()
            missing_screen=self.path=='/api/screen.png' and response.status==404
            if response.status != 200 and not missing_screen:
                return self.send_error(response.status if response.status in (401, 403, 404, 409, 503) else 502)
            streaming = (self.command == 'POST' and self.path == '/api/observer'
                         and response.headers.get_content_type() == 'application/x-room-stream')
            if response.length is None and not streaming:
                return self.send_error(502)
            self.send_response_only(response.status)
            started = True
            for name in ('Content-Type', 'Content-Length', 'Content-Security-Policy', 'X-View',
                         'X-Observer','X-Observer-Pose','X-Accepted-Presentation',
                         'X-Captured-At','X-Display-Width','X-Display-Height','X-Rotation',
                         'X-Android-Valid-For','X-Android-Blocked'):
                if name in response.headers:
                    self.send_header(name, response.headers[name])
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Cache-Control', 'no-store')
            if streaming:
                # A browser may allow the enrolled HTTPS leaf but reject WSS.
                # Forward immediately, without copyfileobj's 64 KiB buffering.
                self.close_connection = True
                self.connection.settimeout(3)
                self.send_header('Connection', 'close')
                self.end_headers()
                for record in camera_records(response):
                    verify_camera(self.server, h['Authorization'], auth)
                    self.wfile.write(record)
                return
            self.end_headers()
            shutil.copyfileobj(response, self.wfile)
            if response.length:
                self.close_connection = True
        except (OSError, http.client.HTTPException):
            if not started:
                return self.send_error(502)
            self.close_connection = True
        finally:
            upstream.close()

    do_POST = do_GET


class OwnerServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32
    last_check = 0
    moved = False

    def service_actions(self):
        # launchd restarts the enrolled listener on a new lease. Existing
        # per-connection checks still reject a changed network immediately.
        if not self.network.is_private or self.network.is_loopback:
            return
        now = time.monotonic()
        if now - self.last_check < 10:
            return
        self.last_check = now
        try:
            if discover()[2] != self.pin and not self.moved:
                self.moved = True
                threading.Thread(target=self.shutdown, daemon=True).start()
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    def __init__(self, data, interface, name, pin):
        check_key(data)
        self.pin = pin
        self.data = data
        self.network = interface.network
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(*certificate(data/'lan', interface.ip, name))
        self.capacity = threading.BoundedSemaphore(24)
        super().__init__((str(interface.ip), PORT), Handler)
        self.authorities = {f'{interface.ip}:{self.server_port}', f'{name}:{self.server_port}'}

    def verify_request(self, request, address):
        return ipaddress.IPv4Address(address[0]) in self.network and self.capacity.acquire(False)

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(10)
            with self.context.wrap_socket(request, server_side=True) as tls:
                # Recheck on each new connection even if the same LAN IP is reused.
                if discover()[2] != self.pin:
                    return
                self.finish_request(tls, client_address)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            request.close()
            self.capacity.release()

    def handle_error(self, *args):
        pass


def launch_agent(remove, interface):
    plist = Path.home()/'Library/LaunchAgents'/(LABEL + '.plist')
    domain = f'gui/{os.getuid()}'
    if remove:
        if subprocess.run(['/bin/launchctl', 'print', domain + '/' + LABEL], capture_output=True).returncode == 0:
            subprocess.run(['/bin/launchctl', 'bootout', domain + '/' + LABEL], check=True, capture_output=True)
        plist.unlink(missing_ok=True)
        return
    check_key(DATA)
    address, name, pin = discover(interface)
    certificate(DATA/'lan', address.ip, name)
    plist.parent.mkdir(parents=True, exist_ok=True)
    with plist.open('xb') as f:
        plistlib.dump(dict(Label=LABEL, RunAtLoad=True, KeepAlive=True, ThrottleInterval=30,
                           ProgramArguments=[sys.executable, str(Path(__file__).resolve()), '--pin', pin]), f)
    try:
        subprocess.run(['/bin/launchctl', 'bootstrap', domain, plist], check=True, capture_output=True)
    except Exception:
        plist.unlink()
        raise


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--invite', action='store_true')
    mode.add_argument('--revoke', action='store_true')
    mode.add_argument('--install', action='store_true')
    mode.add_argument('--uninstall', action='store_true')
    mode.add_argument('--fingerprint', action='store_true')
    mode.add_argument('--pin', help=argparse.SUPPRESS)
    parser.add_argument('--interface', help='require this Ethernet or Wi-Fi interface to own the default route')
    args = parser.parse_args()
    if args.invite:
        print(invite(DATA))
        return
    if args.revoke:
        for name in ['invite.json', 'paired.json']:
            (DATA/'lan'/name).unlink(missing_ok=True)
        return
    if args.fingerprint:
        der = ssl.PEM_cert_to_DER_cert((DATA/'lan/room.crt').read_text())
        print(hashlib.sha256(der).digest().hex(':').upper())
        return
    if args.install or args.uninstall:
        launch_agent(args.uninstall, args.interface)
        return
    address, name, pin = (pinned_network(DATA, args.pin, args.interface)
                          if args.pin else discover(args.interface))
    with OwnerServer(DATA, address, name, pin) as server:
        server.serve_forever()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception:
        sys.exit('Owner HTTPS unavailable. Check the local room, Wi-Fi, permissions and port availability.')
