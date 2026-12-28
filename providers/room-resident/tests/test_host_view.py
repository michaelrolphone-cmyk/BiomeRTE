"""Run with CHROME=/path/to/chromium PYTHONPATH=.:tests python3 -m unittest test_host_view.

Serve the actual standalone page and fragmented observer wire frames. Only the
renderer is replaced, by synthetic JPEGs produced in the test browser.
"""
import base64
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import struct
import tempfile
import threading
import time
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

PAGE = (Path(__file__).resolve().parents[1] / "web" / "host_view.html").read_bytes()


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/view":
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def do_POST(self):
        if (self.path != "/api/observer" or self.headers.get("Authorization") != "Bearer test-secret"
                or self.headers.get("X-Room-Epoch") != "8"):
            return self.send_error(403)
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        viewer = req["viewer"]
        if req.get("stream"):
            # A disconnected stream may still be waiting on its own queue.
            # It must never consume a newly connected session's packet.
            frames = self.server.frames[viewer] = queue.Queue()
        self.server.controls.put(req)
        self.send_response(200)
        if not req.get("stream"):
            self.end_headers()
            return
        self.send_header("Content-Type", "application/x-room-stream")
        self.end_headers()
        try:
            while not self.server.done.is_set() and self.server.frames[viewer] is frames:
                try:
                    data = frames.get(timeout=.1)
                except queue.Empty:
                    continue
                for fragment in (data[:1], data[1:6], data[6:14], data[14:]):
                    self.wfile.write(fragment)
        except OSError:
            pass


def packet(controls, frame, state, jpeg=b"", **extra):
    meta = dict(epoch=8, inputSequence=controls["inputSequence"], lens=controls["lens"],
                waiting=not jpeg, physicalSequence=state, frameSequence=frame, encodedMs=2.,
                id="test", revision="room-1", acceptedSteps=4, attemptedSteps=7, capturedAt=time.time(), busy=False)
    meta.update(extra)
    head = json.dumps(meta).encode()
    return struct.pack("!II", len(head) + len(jpeg) + 4, len(head)) + head + jpeg


@unittest.skipUnless(sync_playwright, "Playwright required for real browser tests")
class HostViewTests(unittest.TestCase):
    def setUp(self):
        self.http = http = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        http.done = threading.Event()
        self.addCleanup(http.done.set)
        http.frames, http.controls = {}, queue.Queue()
        threading.Thread(target=http.serve_forever, daemon=True).start()
        driver = sync_playwright().start()
        self.addCleanup(driver.stop)
        exe = os.environ.get("CHROME", driver.chromium.executable_path)
        if not Path(exe).is_file():
            self.skipTest("Set CHROME to an installed Chromium executable")
        self.browser = driver.chromium.launch(executable_path=exe, headless=True)
        self.addCleanup(self.browser.close)
        self.url = f"http://127.0.0.1:{http.server_port}/view#key=test-secret&epoch=8"
        self.errors = []

    def view(self, width=360, height=760):
        page = self.browser.new_page(viewport=dict(width=width, height=height), is_mobile=True, has_touch=True)
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.set_default_timeout(5000)
        page.goto(self.url)
        initial = self.http.controls.get(timeout=5)
        self.assertTrue(initial["stream"] and initial["waitForFrame"])
        self.assertRegex(initial["viewer"], r"^[a-f0-9]{32}$")
        self.assertEqual(initial["inputSequence"], 1)
        self.assertNotIn("test-secret", page.url)
        self.assertTrue(page.evaluate("document.body.scrollWidth<=innerWidth&&document.body.scrollHeight<=innerHeight"))
        return page, initial, self.http.frames[initial["viewer"]]

    @staticmethod
    def jpeg(page, color):
        return base64.b64decode(page.evaluate("""color=>{
            const c=document.createElement('canvas'),ctx=c.getContext('2d');
            c.width=c.height=24;ctx.fillStyle=color;ctx.fillRect(0,0,24,24);
            return c.toDataURL('image/jpeg').split(',')[1]
        }""", color))

    def test_mobile_stream_controls_and_fencing(self):
        page, initial, frames = self.view(320, 680)
        red, blue = self.jpeg(page, "red"), self.jpeg(page, "blue")
        frames.put(packet(initial, 5, 11, red))
        page.wait_for_function("__roomViewMetrics.presentedFrames===1")
        self.assertTrue(page.evaluate("document.querySelector('canvas').getContext('2d').getImageData(3,3,1,1).data[0]>220"))
        frames.put(packet(initial, 5, 11, blue) + packet(initial, 6, 10, blue) +
                   packet(initial, 5, 11, busy=True, attemptedSteps=9))
        page.wait_for_function("__roomViewMetrics.busy&&__roomViewMetrics.droppedFrames===2")
        self.assertIn("9 attempted", page.locator("#progress").inner_text())
        self.assertEqual(page.evaluate("__roomViewMetrics.presentedFrames"), 1)
        page.locator("#in").click()
        zoom = self.http.controls.get(timeout=5)
        self.assertTrue(zoom["control"])
        self.assertEqual(zoom["inputSequence"], 2)
        self.assertGreater(zoom["zoom"], 1)
        frames.put(packet(initial, 7, 12, red) + packet(zoom, 8, 12, blue))
        page.wait_for_function("__roomViewMetrics.frameSequence===8")
        result = page.evaluate("__roomViewMetrics")
        self.assertEqual(result["droppedFrames"], 3)
        self.assertEqual(result["presentedFrames"], 2)
        self.assertEqual(result["distinctFrames"], 2)
        self.assertEqual(result["physicalFrames"], 2)
        self.assertEqual(result["acceptedFrames"], 1)
        self.assertGreater(result["wireBytes"], len(red) + len(blue))
        self.assertGreater(result["firstPresentedMs"], 0)
        self.assertGreater(result["inputToVisibleMs"], 0)
        frames.put(packet(zoom, 9, 12, blue))
        page.wait_for_function("__roomViewMetrics.presentedFrames===3")
        self.assertEqual(page.evaluate("__roomViewMetrics.distinctFrames"), 2)
        self.assertEqual(page.evaluate("__roomViewMetrics.physicalFrames"), 2)
        page.mouse.move(120, 180)
        page.mouse.down()
        page.mouse.move(143, 196)
        page.mouse.up()
        drag = self.http.controls.get(timeout=5)
        self.assertNotEqual(drag["yaw"], 0)
        self.assertNotEqual(drag["pitch"], 0)
        page.locator("#pan").click()
        page.mouse.move(152, 200)
        page.mouse.down()
        page.mouse.move(145, 212)
        page.mouse.up()
        pan = self.http.controls.get(timeout=5)
        self.assertNotEqual(pan["panX"], 0)
        self.assertNotEqual(pan["panY"], 0)
        page.locator('[data-lens="eyes"]').click()
        eyes = self.http.controls.get(timeout=5)
        self.assertEqual(eyes["lens"], "eyes")
        self.assertEqual(eyes["inputSequence"], 5)
        self.assertFalse(page.locator("canvas").is_visible())
        self.assertTrue(page.locator("#in").is_disabled())
        frames.put(packet(eyes, 10, 12, red))
        page.wait_for_function("__roomViewMetrics.frameSequence===10")
        frames.put(packet(eyes, 10, 12, revision="room-2"))
        page.wait_for_function("document.querySelector('canvas').hidden")
        frames.put(packet(eyes, 11, 13, blue, epoch=7))
        page.wait_for_function("document.querySelector('#status').textContent==='View closed'")
        self.assertFalse(page.locator("canvas").is_visible())
        self.assertEqual(page.evaluate("__roomViewMetrics.frameSequence"), 10)
        self.assertEqual(self.errors, [])

    def test_pinch_and_hidden_tab_abort(self):
        page, first, frames = self.view()
        frames.put(packet(first, 1, 12, self.jpeg(page, "red")))
        page.wait_for_function("__roomViewMetrics.frameSequence===1")
        cdp = page.context.new_cdp_session(page)
        for kind, xs in [("touchStart", [80, 200]), ("touchMove", [65, 240]), ("touchEnd", [])]:
            cdp.send("Input.dispatchTouchEvent", dict(type=kind, touchPoints=[
                dict(x=x, y=240, id=i+1) for i, x in enumerate(xs)]))
        page.wait_for_function("__roomViewMetrics.sentSequence>1")
        controls = self.http.controls.get(timeout=5)
        self.assertGreater(controls["zoom"], 1)
        self.assertNotEqual(controls["panX"], 0)
        page.evaluate("""()=>{
            Object.defineProperty(document,'hidden',{configurable:true,value:true});
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        self.assertFalse(page.locator("canvas").is_visible())
        page.evaluate("""()=>{
            delete document.hidden;
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        renewed = self.http.controls.get(timeout=5)
        self.assertTrue(renewed["stream"])
        self.assertEqual(renewed["viewer"], first["viewer"])
        self.assertGreater(renewed["inputSequence"], controls["inputSequence"])
        new = self.http.frames[first["viewer"]]
        new.put(packet(renewed, 2, 13, self.jpeg(page, "blue"), acceptedSteps=5))
        page.wait_for_function("__roomViewMetrics.frameSequence===2")
        self.assertEqual(page.evaluate("__roomViewMetrics.acceptedFrames"), 2)
        self.assertEqual(self.errors, [])

    def test_independent_viewers(self):
        one, first, a = self.view(740, 360)
        two, second, b = self.view(1280, 720)
        self.assertNotEqual(first["viewer"], second["viewer"])
        one.locator('[data-lens="follow"]').click()
        follow = self.http.controls.get(timeout=5)
        self.assertEqual(follow["viewer"], first["viewer"])
        self.assertEqual(follow["lens"], "follow")
        a.put(packet(follow, 17, 22, self.jpeg(one, "blue")))
        b.put(packet(second, 21, 22, self.jpeg(two, "red")))
        one.wait_for_function("__roomViewMetrics.frameSequence===17")
        two.wait_for_function("__roomViewMetrics.frameSequence===21")
        self.assertEqual(two.evaluate("__roomViewMetrics.inputSequence"), 1)
        self.assertEqual(self.errors, [])

    def test_real_host_observer_route_and_controls(self):
        import execution_host as h
        if not (h.ROOT / "node_modules/.bin/esbuild").is_file():
            self.skipTest("Run npm ci for the full host page")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        room = h.Room(root, dict(host_id="isolated", key="x"*36), 3)
        room.deadline = time.monotonic() + 60
        room.world = h.World(root / "test.sqlite")
        room.ready = room.prepared = True
        server = h.HostServer(room)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(room.stop.set)
        page = self.browser.new_page(viewport=dict(width=390, height=780), is_mobile=True, has_touch=True)
        self.addCleanup(page.close)
        page.set_default_timeout(6000)
        page.goto(f"http://127.0.0.1:{room.port}/view#key={room.view_key}&epoch=3")
        def wait_for(f):
            end = time.monotonic() + 5
            while time.monotonic() < end:
                if f():
                    return
                time.sleep(.01)
            self.fail(f"Observer timeout {page.evaluate('__roomViewMetrics')}")
        wait_for(lambda: page.evaluate("__roomViewMetrics.connected"))
        for seq, color in enumerate(("red", "green", "blue"), 1):
            if seq == 2:
                page.locator("#in").click()
            if seq == 3:
                page.locator('[data-lens="follow"]').click()
            wait_for(lambda: seq in room.inputs.values())
            with room.world.lock:
                room.step_id = seq
                demand = room.render_demand()
            self.assertEqual(demand["lens"], "follow" if seq == 3 else "room")
            frame = self.jpeg(page, color)
            meta = dict(inputSequence=seq, renderFrame=seq, capturedAt=time.time(), encodedMs=3.)
            conn = HTTPConnection("127.0.0.1", room.port, timeout=5)
            try:
                conn.request("PUT", "/api/observer", frame, {
                    "Authorization": "Bearer " + room.keys["renderer"], "X-Observer": demand["id"],
                    "X-Room-Revision": room.world.s["roomRevision"], "X-Rendered-Meta": json.dumps(meta),
                    "X-Observer-Pose": json.dumps(h.server.camera_pose(demand))})
                response = conn.getresponse()
                self.assertEqual(response.status, 200, response.read())
            finally:
                conn.close()
            wait_for(lambda: page.evaluate("__roomViewMetrics.frameSequence") == seq)
        metrics = page.evaluate("__roomViewMetrics")
        self.assertEqual(metrics["distinctFrames"], 3)
        self.assertGreater(metrics["inputToVisibleMs"], 0)
        self.assertEqual(metrics["inputSequence"], 3)

    def test_dashboard_uses_hosted_pixels_and_rejects_legacy_writers(self):
        import contextlib
        from unittest.mock import patch
        from execution_authority import ExecutionAuthority
        from execution_gateway import ViewGateway
        from execution_director import Channel,local,host
        if not (host.ROOT / "node_modules/.bin/esbuild").is_file():
            self.skipTest("Run npm ci for the full host page")
        with contextlib.ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            authority = stack.enter_context(ExecutionAuthority(tmp/'journal'))
            service = host.server.Resident(tmp/'mac')
            stack.callback(service.world.db.close)
            authority.seed(host.seed(service.world.s,source='test'))
            gateway = service.execution_gateway = ViewGateway(authority)
            front = host.server.Server(service,0)
            stack.callback(front.server_close)
            threading.Thread(target=front.serve_forever,daemon=True).start()
            stack.callback(front.shutdown)
            url = 'http://127.0.0.1:%d'%front.server_port
            def call(path,role='owner',data=None,headers=None):
                conn=HTTPConnection(*front.server_address,timeout=5)
                try:
                    auth={} if role is None else {'Authorization':'Bearer '+service.keys[role]}
                    conn.request('POST' if data else 'GET',path,json.dumps(data) if data else None,
                                 {**auth,**(headers or {})})
                    response=conn.getresponse()
                    return response.status,response.read()
                finally:
                    conn.close()
            stack.enter_context(patch.object(host.Room,'launch'))
            self.assertEqual(call('/view/epoch')[0],503)
            self.assertEqual(call('/view/epoch',None)[0],401)
            self.assertEqual(call('/view/epoch','phone')[0],403)
            self.assertEqual(call('/api/state','renderer')[0],409)
            for path in ('/api/fabric','/api/style','/api/textiles','/api/pause','/api/view-capture'):
                self.assertEqual(call(path,data={'action':'ignored'})[0],409)
            self.assertEqual(call('/model/portrait.gz')[0],409)
            state=json.loads(call('/api/state')[1])
            self.assertTrue(state['executionView'])
            self.assertNotIn('quiltSurface',state)
            self.assertNotIn('textiles',state)
            epoch=authority.acquire('host',ttl=35)
            config=dict(host_id='host',key='a'*34,view_key='b'*34,source='test')
            endpoint,room=stack.enter_context(local(config,epoch))
            ch=Channel(endpoint,config,epoch,authority)
            ch.pulse(35)
            ch.call('start',authority.restore('host',epoch)['snapshot'])
            gateway.bind(ch)
            self.assertEqual(json.loads(call('/view/epoch')[1]),{'epoch':epoch})
            controls=dict(viewer='a'*32,stream=True,waitForFrame=True,inputSequence=1,
                          lens='room',zoom=1,yaw=0,pitch=0,aspect=1,executionEpoch=epoch)
            self.assertEqual(call('/api/observer',data=controls,headers={'X-Room-Epoch':'3'})[0],409)
            self.assertEqual(call('/api/observer',data=dict(controls,executionEpoch=3))[0],409)
            self.assertFalse(room.viewers)
            page=self.browser.new_page(viewport=dict(width=390,height=780),is_mobile=True,has_touch=True)
            stack.callback(page.close)
            page.set_default_timeout(8000)
            errors=[]
            page.on('pageerror',lambda err:errors.append(str(err)))
            page.goto(url+'/#owner='+service.keys['owner'])
            def wait_metric(target,field,value):
                deadline=time.monotonic()+6
                while time.monotonic()<deadline:
                    if target.evaluate('field=>window.__roomViewMetrics?.[field]',field)==value:
                        return
                    page.wait_for_timeout(20)
                self.fail((field,value,target.evaluate('window.__roomViewMetrics'),errors))
            frame=page.frame_locator('iframe[title="Room camera"]')
            frame.locator('#in').wait_for()
            sibling=next(f for f in page.frames if f!=page.main_frame)
            wait_metric(sibling,'connected',True)
            self.assertNotIn(service.keys['owner'],page.url+page.locator('iframe').get_attribute('src'))
            self.assertNotIn(config['view_key'],page.content())
            for seq in (1,2):
                if seq==2:frame.locator('#in').click()
                until=time.monotonic()+4
                while seq not in room.inputs.values() and time.monotonic()<until:
                    time.sleep(.01)
                with room.world.lock:
                    demand=room.presentation_demand()
                    self.assertEqual(demand['inputSequence'],seq)
                    room.step_id=7
                with contextlib.closing(HTTPConnection('127.0.0.1',room.port,timeout=4)) as conn:
                    conn.request('PUT','/api/observer',self.jpeg(page,'blue' if seq==1 else 'red'),{
                        'Authorization':'Bearer '+room.keys['renderer'],'X-Observer':demand['id'],
                        'X-Room-Revision':room.world.s['roomRevision'],
                        'X-Rendered-Meta':json.dumps(dict(inputSequence=seq,renderFrame=7,capturedAt=time.time())),
                        'X-Observer-Pose':json.dumps(host.server.camera_pose(demand))})
                    response=conn.getresponse()
                    self.assertEqual(response.status,200,response.read())
                wait_metric(sibling,'inputSequence',seq)
            self.assertEqual(sibling.evaluate('__roomViewMetrics.distinctFrames'),2)
            self.assertEqual(sibling.evaluate('__roomViewMetrics.physicalFrames'),1)
            page.locator('[data-layout="tools"]').click()
            self.assertEqual(page.locator('iframe[title="Room camera"]').count(),0)
            page.goto(url+'/view#owner='+service.keys['owner'])
            wait_metric(page,'connected',True)
            self.assertNotIn(service.keys['owner'],page.url)
            self.assertFalse(errors,errors)

    def test_gateway_keeps_open_view_across_retirement_and_recovery(self):
        import contextlib
        from unittest.mock import patch
        from execution_authority import ExecutionAuthority, Fenced
        from execution_gateway import ViewGateway
        from execution_director import Channel,local,host
        with contextlib.ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            authority = stack.enter_context(ExecutionAuthority(tmp/'journal'))
            origin = host.World(tmp/'origin')
            authority.seed(host.seed(origin.s,source='test'))
            origin.db.close()
            stack.enter_context(patch.object(host.Room,'launch'))
            stack.enter_context(patch.object(host.server,'owner_page',return_value=b'fixture'))
            gateway = ViewGateway(authority)
            url = stack.enter_context(gateway.listen())
            page = self.browser.new_page()
            stack.callback(page.close)
            page.set_default_timeout(6500)
            for i in (1,2):
                name = 'owner-'+str(i)
                epoch = authority.acquire(name,ttl=30)
                config = dict(host_id=name,key='a'*34,view_key='b'*34,source='test')
                endpoint,room = stack.enter_context(local(config,epoch))
                ch = Channel(endpoint,config,epoch,authority)
                ch.pulse(30)
                ch.call('start',authority.restore(name,epoch)['snapshot'])
                gateway.bind(ch)
                if i==1:
                    retired = ch
                    page.goto(url)
                else:
                    with self.assertRaises(Fenced):
                        gateway.bind(retired)
                page.wait_for_function(f'__roomViewMetrics.epoch==={i} && __roomViewMetrics.connected')
                with room.world.lock:
                    key,seq = next(iter(room.inputs.items()))
                    demand = room.render_demand()
                    room.step_id = 8 if i==1 else 5
                frame = self.jpeg(page,'blue' if i==1 else 'green')
                conn = HTTPConnection('127.0.0.1',room.port,timeout=5)
                try:
                    conn.request('PUT','/api/observer',frame,{
                        'Authorization':'Bearer '+room.keys['renderer'],'X-Observer':demand['id'],
                        'X-Room-Revision':room.world.s['roomRevision'],
                        'X-Rendered-Meta':json.dumps(dict(inputSequence=seq,renderFrame=room.step_id,
                                                          capturedAt=time.time(),encodedMs=3.)),
                        'X-Observer-Pose':json.dumps(host.server.camera_pose(demand))})
                    r = conn.getresponse()
                    self.assertEqual(r.status,200,r.read())
                finally:
                    conn.close()
                page.wait_for_function(f'__roomViewMetrics.physicalSequence==={room.step_id}')
                if i==1:
                    first_key = key
                else:
                    self.assertEqual(first_key,key)
                # Even if the old service continues sending heartbeats, Mac
                # ingress loses the right to forward them immediately.
                authority.release(name,epoch)
                self.assertIsNone(gateway.active())
