"""Exercise the owner HTTPS boundary with disposable credentials and a real room server."""
from contextlib import closing
import hashlib
import http.client
import ipaddress
import json
import re
from pathlib import Path
import ssl
import tempfile
import threading
import time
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

    def local_request(self, method, path, role, body=None, **headers):
        headers['Authorization']='Bearer '+self.resident.keys[role]
        with closing(http.client.HTTPConnection(*self.local.server_address,timeout=5)) as conn:
            conn.request(method,path,body,headers)
            response=conn.getresponse()
            return response.status,response.read()

    def test_saved_inference_provenance_opened_detail_only(self):
        import sqlite3
        from PIL import Image
        import camera_roll as roll
        from test_photo_transform import capture
        from photo_transform import publish
        source="a4"*16
        with self.resident.world.lock:
            db=self.resident.world.db
            capture(db,self.data,source);db.commit()
            jobs=self.resident.photo_jobs
            with patch.object(jobs,"ensure_worker"):
                j=jobs.queue_photo(db,source,dict(requestId="b4"*16,variant="raw"))
            Image.new("RGB",(j["width"],j["height"]),"green").save(jobs.folder(j["id"])/"result.png")
            publish(jobs,j)
        route="/api/roll/"+j["id"]
        status,body=self.call(route);self.assertEqual(status,200)
        info=json.loads(body)["inferenceProvenance"]
        self.assertEqual(info["resultId"],j["id"]);self.assertEqual(info["status"],"frozen")
        self.assertEqual(info["stages"][0]["seed"],j["seed"])
        rows=json.loads(self.call("/api/roll?work=1")[1])["items"]
        self.assertNotIn("inferenceProvenance",next(r for r in rows if r["id"]==j["id"]))
        self.assertNotIn("inferenceProvenance",json.loads(self.call("/api/roll/"+source)[1]))
        for role in (None,"phone","renderer"):self.assertEqual(self.call(route,role)[0],401)
        for role in ("phone","renderer"):self.assertEqual(self.local_request("GET",route,role)[0],403)

    def test_quinn_config_owner_only_cas_and_no_epoch_change(self):
        import quinn_config
        route='/api/personality-instructions';read=json.dumps({'operation':'read-quinn-config'})
        for role in (None,'phone','renderer'):
            self.assertEqual(self.call(route,role,read)[0],401)
        for role in ('phone','renderer'):
            self.assertEqual(self.local_request('POST',route,role,read)[0],403)
        before=self.resident.epoch;status,body=self.call(route,body=read)
        self.assertEqual(status,200);r=json.loads(body);self.assertEqual(r['desired']['generation'],0)
        config=quinn_config.default();config['lanes'][0]['enabled']=False
        save=json.dumps(dict(operation='save-quinn-config',config=config,generation=0))
        status,body=self.call(route,body=save);self.assertEqual(status,200)
        saved=json.loads(body);self.assertEqual(saved['desired']['generation'],1)
        self.assertEqual(saved['desired']['config'],config)
        self.assertEqual(self.call(route,body=save)[0],409)
        self.assertEqual(self.resident.epoch,before)
        self.assertEqual(json.loads(self.call(route,body=read)[1])['desired'],saved['desired'])
    def test_observer_is_owner_demand_and_loopback_renderer_only(self):
        route='/api/observer'
        controls=dict(lens='room',yaw=0,pitch=0,zoom=1,aspect=1.5)
        body=json.dumps(controls)
        for role in (None,'phone','renderer'):
            self.assertEqual(self.call(route,role,body)[0],401)
        for role in ('phone','renderer'):
            self.assertEqual(self.local_request('POST',route,role,body)[0],403)
        for role in ('phone','owner'):
            self.assertEqual(self.local_request('PUT',route,role,b'image')[0],403)
        self.assertIsNone(lan.owner_route('PUT',route))
        self.assertEqual(self.call(route)[0],404)
        self.assertEqual(self.call(route,body=body,Origin='https://foreign.invalid')[0],403)
        for bad in ({},{'lens':'room'},dict(controls,id='forged'),dict(controls,lens='private'),
                    dict(controls,yaw=True),dict(controls,pitch='1'),dict(controls,aspect=None),
                    dict(controls,zoom=float('nan')),dict(controls,yaw=float('inf')),
                    dict(controls,yaw=-3.143),dict(controls,pitch=3.143),dict(controls,zoom=3.01),
                    dict(controls,panX=-4.01),dict(controls,panY=4.01),
                    dict(controls,aspect=.44),dict(controls,aspect=2.51)):
            self.assertEqual(self.call(route,body=json.dumps(bad))[0],409)

    def test_observer_steering_expiry_and_revision(self):
        resident=self.resident
        route='/api/observer'
        controls=dict(lens='room',yaw=0,pitch=0,zoom=1,aspect=1.5)
        image=b'\xff\xd8observer\xff\xd9'
        def demand():
            return json.loads(self.local_request('GET','/api/state','renderer')[1]).get('observer')
        def upload(key,revision='base',jpeg=image):
            return self.local_request('PUT',route,'renderer',jpeg,
                **{'X-Observer':key,'X-View':'','X-Room-Revision':revision})[0]
        with patch.multiple(resident,observer=None,observer_until=0,observer_frame=None), \
             patch.object(server,'time',wraps=time) as clock, \
             closing(http.client.HTTPSConnection(*self.proxy.server_address,timeout=5,context=self.context)) as conn:
            def poll(expected=None):
                conn.request('POST',route,json.dumps(controls),{'Authorization':'Bearer '+resident.keys['owner']})
                response=conn.getresponse()
                data=response.read()
                self.assertEqual(response.status,200)
                self.assertFalse(response.will_close)
                self.assertEqual(response.getheader('Content-Type'),'image/jpeg' if expected else 'application/json')
                self.assertEqual(response.getheader('Cache-Control'),'no-store')
                if expected:self.assertEqual(data,expected)
                else:self.assertEqual(json.loads(data),{'waiting':True})
            clock.monotonic.return_value=10
            self.assertIsNone(demand())
            poll()
            connection=conn.sock
            first=demand()
            key=first.pop('id')
            self.assertEqual(first,dict(controls,panX=0,panY=0))
            self.assertNotIn('observer',json.loads(self.call('/api/state')[1]))
            self.assertNotIn('observer',resident.world.s)
            controls.update(yaw=-3.142,pitch=3.142,zoom=.4,aspect=2.5,panX=-4,panY=4)
            poll()
            self.assertEqual(demand(),dict(controls,id=key))
            self.assertEqual(upload(key,jpeg=b'bad'),409)
            self.assertEqual(upload(key,'previous'),409)
            self.assertEqual(upload(key),200)
            controls.update(yaw=3.142,pitch=-1.5,zoom=3,aspect=.45)
            clock.monotonic.return_value=12
            poll(image)
            self.assertIs(connection,conn.sock)
            clock.monotonic.return_value=12.01
            poll()
            self.assertEqual(upload(key),200)
            with patch.dict(resident.world.s,roomRevision='next'):
                poll()
                self.assertEqual(upload(key),409)
                self.assertEqual(upload(key,'next'),200)
                poll(image)
            for lens in ('follow','phone','eyes','room'):
                controls['lens']=lens
                poll()
                self.assertEqual(upload(key),409)
                key=demand()['id']
                self.assertEqual(upload(key),200)
                poll(image)
            clock.monotonic.return_value=15.02
            self.assertIsNone(demand())
            self.assertIsNone(resident.observer_frame)
            self.assertEqual(upload(key),409)
            poll()
            self.assertNotEqual(key,demand()['id'])
            self.assertIsNone(resident.frame)
            self.assertIsNone(resident.eye)

    def test_observer_rechecks_phone_texture_on_upload_and_delivery(self):
        resident=self.resident
        view='e'*64
        controls=json.dumps(dict(lens='room',yaw=0,pitch=0,zoom=1,aspect=1))
        route='/api/observer'
        image=b'\xff\xd8observer\xff\xd9'
        def poll():return self.call(route,body=controls)[1]
        def upload(texture):
            return self.local_request('PUT',route,'renderer',image,
                **{'X-Observer':resident.observer['id'],'X-Room-Revision':'base','X-View':texture})[0]
        with patch.multiple(resident,observer=None,observer_until=0,observer_frame=None,
                            screen=b'screen',screen_view=view,screen_at=time.time()), \
             patch.object(resident.world.device,'current') as current:
            self.assertEqual(json.loads(poll()),{'waiting':True})
            for invalid in (None,dict(view=view,sensitive=True),dict(view='d'*64,sensitive=False)):
                current.return_value=dict(view=view,sensitive=False)
                self.assertEqual(upload('invalid'),409)
                self.assertEqual(upload('d'*64),409)
                self.assertEqual(upload(view),200)
                self.assertEqual(poll(),image)
                current.return_value=invalid
                self.assertEqual(json.loads(poll()),{'waiting':True})
                self.assertEqual(upload(view),409)
                self.assertEqual(upload(''),200)  # the Android texture was omitted
                self.assertEqual(poll(),image)
            current.return_value=dict(view=view,sensitive=False)
            self.assertEqual(upload(view),200)
            resident.screen_at-=13
            self.assertEqual(json.loads(poll()),{'waiting':True})
            self.assertEqual(upload(view),409)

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

    def test_personality_instructions_over_real_owner_relay(self):
        route='/api/personality-instructions'
        value='My own instructions.\nBe curious. ' * 1000
        body=json.dumps({'instructions':value})
        for role in (None,'phone','renderer','coach'):
            self.assertEqual(self.call(route,role)[0],401)
            self.assertEqual(self.call(route,role,body)[0],401)
        self.assertEqual(self.call(route,body=body,Origin='https://foreign.invalid')[0],403)
        self.assertEqual(self.call(route)[0],200)
        code,data=self.call(route,body=body)
        self.assertEqual(code,200)
        self.assertEqual(json.loads(data),{'instructions':value})
        self.assertEqual(json.loads(self.call(route)[1]),{'instructions':value})
        self.assertEqual(self.call(route,body=json.dumps({'instructions':''}))[0],200)

    def test_full_system_prompt_editor_over_existing_relay(self):
        route='/api/personality-instructions'
        read=json.dumps({'operation':'read-system-prompt'})
        save=json.dumps({'operation':'save-system-prompt','template':'My edited prompt.'})
        for role in (None,'phone','renderer','coach'):
            self.assertEqual(self.call(route,role,read)[0],401)
            self.assertEqual(self.call(route,role,save)[0],401)
        code,data=self.call(route,body=read)
        self.assertEqual(code,200)
        self.assertIn('Room messages reach',json.loads(data)['template'])
        self.assertEqual(self.call(route,body=save,Origin='https://foreign.invalid')[0],403)
        self.assertEqual(json.loads(self.call(route,body=save)[1]),{'template':'My edited prompt.'})
        self.assertEqual(json.loads(self.call(route,body=read)[1]),{'template':'My edited prompt.'})
        (self.data/'system-prompt.txt').unlink()

    def test_owner_memory_write_role_and_revision(self):
        path='/api/memory'
        body=json.dumps(dict(op='save',title='Owner test note',body='Test memory for revision',kind='fact'))
        for role in (None,'phone','renderer'):
            self.assertEqual(self.call(path,role,body)[0],401)
        for role in ('phone','renderer'):
            self.assertEqual(self.local_request('POST',path,role,body)[0],403)
        self.assertEqual(self.call(path,body=body,Origin='https://foreign.invalid')[0],403)
        self.assertEqual(self.call(path,body=body)[0],200)
        note=json.loads(self.call(path+'?q=Owner%20test%20note')[1])[0]
        edit=dict(op='revise',id=note['id'],version=note['version'],title='Owner test note',body='Changed memory body',kind='goal')
        self.assertEqual(self.call(path,body=json.dumps(edit))[0],200)
        self.assertEqual(self.call(path,body=json.dumps(edit))[0],409)
        fresh=json.loads(self.call(path+'?q=Owner%20test%20note')[1])[0]
        self.assertEqual(fresh['note'],'Changed memory body')
        self.assertEqual(self.call(path,body=json.dumps(dict(op='archive',id=fresh['id'],version=fresh['version'])))[0],200)
        self.assertFalse(json.loads(self.call(path+'?q=%23'+str(fresh['id']))[1]))

    def test_editor_relay_feedback(self):
        path='/api/memory'
        def edit(**changes):
            payload=dict(format='editor-v2',op='save',title='Practice',body='In 2026',kind='goal')
            payload.update(changes)
            status,data=self.call(path,body=json.dumps(payload))
            self.assertEqual(status,200)
            return json.loads(data)
        self.assertEqual(edit(title=''),{'error':'invalid'})
        self.assertIn('result',edit(body='PIN label describes the input'))
        self.assertEqual(edit(body='Changed'),{'error':'duplicate'})
        item=json.loads(self.call(path+'?q=Practice')[1])[0]
        changes=dict(op='revise',id=item['id'],version=item['version'],body='Reach 1000 followers')
        self.assertIn('result',edit(**changes))
        self.assertEqual(edit(**changes),{'error':'changed'})
        fresh=json.loads(self.call(path+'?q=Practice')[1])[0]
        self.assertEqual(fresh['note'],changes['body'])
        archive=dict(op='archive',id=fresh['id'],version=fresh['version'],format='editor-v2')
        self.assertIn('result',json.loads(self.call(path,body=json.dumps(archive))[1]))

    def test_cancel_queued_capture_via_owner_proxy(self):
        import camera_roll as roll
        w=self.resident.world
        a='a9'*16;b='b9'*16
        with w.lock,w.db:
            for uid,state in ((a,'queued'),(b,'ready')):
                w.db.execute('INSERT INTO photos VALUES(?,?,?)',(uid,b'neutral preview','renderer'))
                roll.enqueue(w.db,uid,10,roll.exposure(dict(clock=30),dict(action='photo',target='front',seconds=1),None,[]))
                w.db.execute('UPDATE renders SET status=? WHERE id=?',(state,uid))
        try:
            self.assertEqual(self.call('/api/roll/'+a+'/cancel',role='phone',body='{}')[0],401)
            self.assertEqual(self.call('/api/roll/'+a+'/cancel',body='{}')[0],200)
            self.assertEqual(self.call('/api/roll/'+a)[0],404)
            self.assertNotIn(a,[v['id'] for v in json.loads(self.call('/api/roll')[1])])
            self.assertEqual(self.call('/api/roll/'+a+'/cancel',body='{}')[0],200)
            self.assertEqual(self.call('/api/roll/'+b+'/cancel',body='{}')[0],409)
            self.assertEqual(self.call('/api/roll/'+a+'/preview')[0],404)
            self.assertIsNone(w.db.execute('SELECT image FROM photos WHERE id=?',(a,)).fetchone()[0])
            self.assertEqual(self.call('/api/roll/'+b)[0],200)
        finally:
            with w.lock,w.db:
                for uid in (a,b):
                    w.db.execute('DELETE FROM renders WHERE id=?',(uid,))
                    w.db.execute('DELETE FROM photos WHERE id=?',(uid,))

    def test_only_browser_routes(self):
        for path in ['/api/phone', '/api/eye', '/api/lens', '/api/camera.jpg', '/api/ack',
                     '/api/capture/1', '/model/portrait.sha256', '/api/state?query', '/three/../app.js']:
            self.assertEqual(self.call(path), (404, b''))
        self.assertEqual(self.call('/api/ack', body='{}'), (404, b''))
        self.assertEqual(self.call('/api/handset', body='{}'), (404, b''))
        self.assertEqual(self.call('/api/phone-approval', body='{}'), (404, b''))
        for route in ['/api/phone-control']:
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
