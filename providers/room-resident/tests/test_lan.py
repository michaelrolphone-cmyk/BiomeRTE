"""Exercise the owner HTTPS boundary with disposable credentials and a real room server."""
import hashlib
import http.client
import ipaddress
import json
import re
from pathlib import Path
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch

import lan
import install_mac
import server


class NetworkTests(unittest.TestCase):
    def test_dhcp_renewal_requires_same_network_and_original_pin(self):
        def calls(ip, mac='0:aa:bb:c:d:1', interface='en1', router='192.168.1.1'):
            return [f'gateway: {router}\ninterface: {interface}', ip,
                    f'inet {ip} netmask 0xffffff00', 'Mac-Mini',
                    f'? ({router}) at {mac} on {interface} ifscope [ethernet]']
        with tempfile.TemporaryDirectory() as td:
            data = Path(td)
            (data/'lan').mkdir()
            (data/'lan/identity').write_text('DNS:mac-mini.local,IP:192.168.1.65')
            with patch.object(lan, 'output', side_effect=calls('192.168.1.65')):
                pin = lan.discover()[2]
            for ip in ('192.168.1.55', '192.168.1.45'):
                with patch.object(lan, 'output', side_effect=calls(ip)*2):
                    address, _, current = lan.pinned_network(data, pin)
                    self.assertEqual(str(address.ip), ip)
                    self.assertNotEqual(current, pin)
                (data/'lan/identity').write_text('DNS:mac-mini.local,IP:'+ip)
            for settings in (dict(mac='0:b:c:d:e:f'), dict(interface='en0'),
                             dict(router='192.168.1.2')):
                with patch.object(lan, 'output', side_effect=calls('192.168.1.45', **settings)*2):
                    with self.assertRaises(ValueError):
                        lan.pinned_network(data, pin)
            with patch.object(lan, 'output', side_effect=calls('192.168.2.4', router='192.168.2.1')*2):
                with self.assertRaises(ValueError):
                    lan.pinned_network(data, pin)

    def test_private_subnet_required(self):
        for ip in ['127.0.0.1', '0.0.0.0', '192.0.2.1', '100.64.0.1', '169.254.1.1']:
            with self.assertRaises(ValueError):
                lan.local_interface(ip, '255.255.255.0')
        with self.assertRaises(ValueError):
            lan.local_interface('192.168.1.7', '255.0.0.0')
        self.assertEqual(str(lan.local_interface('192.168.1.7', '255.255.255.0')), '192.168.1.7/24')

    def test_network_identity_changes_when_router_changes(self):
        outputs = ['gateway: 192.168.1.1\ninterface: en1', '192.168.1.7',
                   'inet 192.168.1.7 netmask 0xffffff00', 'Mac-Mini',
                   '? (192.168.1.1) at 0:aa:bb:c:d:1 on en1 ifscope [ethernet]']
        with patch.object(lan, 'output', side_effect=outputs):
            address, host, original = lan.discover('en1')
        self.assertEqual(str(address), '192.168.1.7/24')
        self.assertEqual(host, 'mac-mini.local')
        with patch.object(lan, 'output', side_effect=outputs):
            with self.assertRaises(ValueError):
                lan.discover('en0')
        outputs[-1] = outputs[-1].replace('0:aa', '1:aa')
        with patch.object(lan, 'output', side_effect=outputs):
            self.assertNotEqual(original, lan.discover()[2])


class ProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.data = Path(directory.name)
        (cls.data/'models').mkdir()
        (cls.data/'models/rose.glb').write_bytes(b'private asset')
        (cls.data/'models/portrait.gz').write_bytes(b'private portrait')
        (cls.data/'models/portrait.sha256').write_text(hashlib.sha256(b'private portrait').hexdigest())
        cls.resident = server.Resident(cls.data)
        cls.addClassCleanup(cls.resident.world.db.close)
        cls.local = server.Server(cls.resident, 0)
        address = ipaddress.ip_interface('127.0.0.1/8')
        network = (address, 'test.local', 'test-pin')
        settings = patch.multiple(lan, PORT=0, UPSTREAM=cls.local.server_address,
                                  discover=lambda: network)
        settings.start()
        cls.addClassCleanup(settings.stop)
        cls.proxy = lan.OwnerServer(cls.data, *network)
        for srv in (cls.local, cls.proxy):
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            cls.addClassCleanup(srv.server_close)
            cls.addClassCleanup(srv.shutdown)
        cls.cert = cls.data/'lan/room.crt'
        cls.context = ssl.create_default_context(cafile=str(cls.cert))

    def call(self, path, role='owner', body=None, verb=None, **headers):
        if role:
            headers['Authorization'] = 'Bearer ' + self.resident.keys[role]
        conn = http.client.HTTPSConnection(*self.proxy.server_address, timeout=5, context=self.context)
        try:
            conn.request(verb or ('POST' if body else 'GET'), path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_one_time_pair(self):
        token = lan.invite(self.data)
        def pair(code):
            return self.call('/api/pair', None, json.dumps({'code':code}), **{'Content-Type':'application/json'})
        self.assertEqual(pair('invalid')[0],401)
        status,body=pair(token)
        self.assertEqual(status,200)
        device=json.loads(body)['key']
        self.assertNotEqual(device,self.resident.keys['owner'])
        self.assertEqual(pair(token)[0],401)
        auth={'Authorization':'Bearer '+device}
        self.assertEqual(self.call('/api/state',None,**auth)[0],200)
        self.assertEqual(self.call('/api/phone',None,**auth)[0],404)
        (self.data/'lan'/'paired.json').unlink()
        self.assertEqual(self.call('/api/state',None,**auth)[0],401)

    def test_owner_session_and_private_data(self):
        self.assertEqual(self.call('/', None)[0], 200)
        foreign = {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate'}
        self.assertEqual(self.call('/', None, **foreign)[0], 200)
        self.assertEqual(self.call('/api/state', **foreign), (403, b''))
        self.assertEqual(self.call('/api/state')[0], 200)
        self.assertEqual(self.call('/model/rose.glb'), (200, b'private asset'))
        self.assertEqual(self.call('/model/portrait.gz'), (200, b'private portrait'))
        self.assertTrue(json.loads(self.call('/api/state')[1])['portrait'])
        body = json.dumps({'id': 'test-lan-id', 'text': 'a test message'})
        self.assertEqual(self.call('/api/thread', body=body)[0], 200)
        self.assertEqual(json.loads(self.call('/api/thread')[1])[0]['text'], 'a test message')
        self.assertEqual(self.call('/api/pause', body='{"paused":true}')[0], 200)
        self.assertTrue(json.loads(self.call('/api/state')[1])['paused'])

    def test_private_routes_reject_other_roles(self):
        for role in (None, 'phone', 'renderer'):
            for path in ['/api/state', '/api/thread', '/model/rose.glb', '/model/portrait.gz', '/api/screen.png']:
                self.assertEqual(self.call(path, role), (401, b''))
            self.assertEqual(self.call('/api/pause', role, '{"paused":false}'), (401, b''))

    def test_notebook_and_goal_routes_are_owner_only(self):
        for role in (None,'renderer','phone'):
            for page in ['/api/memory?q=phone','/api/play-terms']:
                self.assertEqual(self.call(page,role)[0],401)
            for page in ['/api/phone-goal','/api/play-setup']:
                self.assertEqual(self.call(page,role,body=b'{}')[0],401)
        self.assertEqual(self.call('/api/memory?q=%23%31'),(200,b'[]'))
        self.assertEqual(self.call('/api/memory?q=abc&x=y')[0],404)
        self.assertEqual(self.call('/api/memory?q='+'Z'*121)[0],409)
        self.assertEqual(self.call('/api/phone-goal',body=b'{}')[0],409)

    def test_only_browser_routes(self):
        for path in ['/api/phone', '/api/eye', '/api/lens', '/api/camera.jpg', '/api/ack',
                     '/api/capture/1', '/model/portrait.sha256', '/api/state?query', '/three/../app.js']:
            self.assertEqual(self.call(path), (404, b''))
        self.assertEqual(self.call('/api/ack', body='{}'), (404, b''))
        self.assertEqual(self.call('/api/handset', body='{}'), (404, b''))
        for route in ['/api/phone-approval','/api/phone-control']:
            self.assertEqual(self.call(route, 'phone', '{}')[0],401)
            self.assertEqual(self.call(route, body='{}')[0],409)
        self.assertEqual(self.call('/api/screen.png', verb='PUT')[0], 501)
        self.assertEqual(self.call('/api/thread', Host='example.invalid'), (403, b''))
        self.assertEqual(self.call('/api/thread', Origin='https://example.invalid'), (403, b''))
        self.assertEqual(self.call('/api/thread', body=b'x'*16385), (413, b''))
        self.assertFalse(self.proxy.verify_request(None, ('192.168.1.2', 5678)))

    def test_browser_imports_through_both_listeners(self):
        def loopback():
            return http.client.HTTPConnection(*self.local.server_address, timeout=5)

        def wifi():
            return http.client.HTTPSConnection(*self.proxy.server_address, timeout=5,
                                               context=self.context)

        # Catch new relative imports omitted from both static route tables.
        for path in lan.PUBLIC:
            if path.endswith('.js'):
                js = (server.HERE/'web'/path[1:]).read_text()
                for module in re.findall(r"""\b(?:from|import)\s*['"]\./([^'"]+)['"]""", js):
                    self.assertIn('/'+module, lan.PUBLIC)
        install_mac.verify_assets(loopback, attempts=1)
        install_mac.verify_assets(wifi, attempts=1)
        # Reproduce a previous LAN process serving the new HTML and app.js
        # while still rejecting a module required before login.
        route = lan.owner_route
        with patch.object(lan, 'owner_route', side_effect=lambda verb, path:
                          None if path == '/gallery.js' else route(verb, path)):
            status, page = self.call('/', role=None)
            self.assertEqual(status, 200)
            self.assertEqual(page, server.owner_page())
            self.assertIn(b'imports:{three:url}', page)
            self.assertIn(b"await import('three')", page)
            self.assertNotRegex(page, rb'<script[^>]*\bsrc=')
            self.assertNotIn(b'href="/room.css"', page)
            self.assertIn(b'<style>', page)
            self.assertIn(b'WebGLRenderer', page)
            with self.assertRaisesRegex(RuntimeError, 'gallery.js.*404'):
                install_mac.verify_assets(wifi, attempts=1)
        install_mac.verify_assets(wifi, attempts=1)

    def test_certificate_reuse_and_private_permissions(self):
        before = hashlib.sha256(self.cert.read_bytes()).digest()
        cert, key = lan.certificate(self.data/'lan', '127.0.0.1', 'test.local')
        self.assertEqual(hashlib.sha256(cert.read_bytes()).digest(), before)
        self.assertEqual(key.stat().st_mode & 0o077, 0)
        with patch.object(lan, 'discover', return_value=(None, None, 'changed-network')):
            with self.assertRaises((OSError, http.client.HTTPException)):
                self.call('/api/state')


if __name__ == '__main__':
    unittest.main()
