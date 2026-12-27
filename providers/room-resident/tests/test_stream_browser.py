"""Mobile Chrome, the actual viewer bundle, a pinned TLS proxy and an isolated resident.

The test supplies JPEGs in place of running the private model. An image only counts
if the visible observer element has decoded it and its RGB samples have changed.
"""
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from browser_page import owner_page
import lan
import server


PROBE = b"""<script>
(async () => {
  const check = (ok, msg) => {if (!ok) throw Error(msg)};
  const until = async (fn, msg) => {
    const end = performance.now() + 5000;
    while (!fn()) {
      if (performance.now() > end) throw Error(msg);
      await new Promise(resolve => setTimeout(resolve, 25));
    }
  };
  const test = async (op, body) => {
    const r = await fetch('/fixture/'+op, {method:'POST',body});
    check(r.ok, op+' failed');
  };
  const image = document.querySelector('#observer');
  const canvas = document.createElement('canvas');
  canvas.width=36; canvas.height=60;
  const ctx = canvas.getContext('2d',{willReadFrequently:true});
  async function send(op,color,index){
    ctx.fillStyle=color;
    ctx.fillRect(0,0,36,60);
    const jpeg = await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg'));
    ctx.clearRect(0,0,36,60);
    await test(op, jpeg);
    await until(()=>{
      if(image.hidden || !image.complete || !image.naturalWidth || !image.offsetHeight)return false;
      ctx.drawImage(image,0,0);
      const rgb=ctx.getImageData(10,10,1,1).data;
      return rgb[index]>220 && rgb[(index+1)%3]<30 && rgb[(index+2)%3]<30;
    }, op+' missing or stale');
  }
  await until(()=>!document.querySelector('#login').hidden,'login');
  const form=document.querySelector('#unlock');
  form.elements.key.value=__INVITE__;
  form.requestSubmit();
  await until(()=>!document.querySelector('#home').hidden,'pair');
  const preview=()=>document.querySelector('#motion-preview:not([hidden])');
  await until(()=>preview()?.offsetHeight && document.querySelector('#world-status').textContent==='Motion preview','no motion preview');
  check(preview().width<=384 && preview().height<=384,'oversized mobile render');
  await send('room','#ff0000',0);
  check(!preview(),'preview obscures detailed frame');
  const world=document.querySelector('#world');
  const rect=world.getBoundingClientRect(),x=rect.left+rect.width/2,y=rect.top+rect.height/2;
  let captured=0;
  // Synthetic input cannot own browser pointer capture. Observe the real
  // app's chosen target; send subsequent events there across a hidden frame.
  world.setPointerCapture=id=>{captured=id};
  const pointer=(target,type,px,py)=>target.dispatchEvent(new PointerEvent(type,{
    pointerId:17,pointerType:'touch',clientX:px,clientY:py,bubbles:true,cancelable:true,button:0}));
  pointer(image,'pointerdown',x,y);
  check(captured===17,'drag capture did not use stable viewport');
  image.hidden=true;
  pointer(world,'pointermove',x+5,y+5);
  await send('drag','#00ff00',1);
  pointer(world,'pointermove',x+5,y+5000);
  await send('pole','#0000ff',2);
  pointer(world,'pointermove',x+5,y+4995);
  await send('recover','#ff0000',0);
  pointer(world,'pointerup',x+5,y+4995);
  image.dispatchEvent(new WheelEvent('wheel',{deltaY:-100,cancelable:true}));
  await send('zoom','#00ff00',1);
  document.querySelector('[data-view=follow]').click();
  check(image.hidden,'old camera left visible');
  await send('follow','#0000ff',2);
  await test('revision','');
  await until(()=>image.hidden && !image.hasAttribute('src'),'stale room visible');
  await send('fresh','#ff0000',0);
  Object.defineProperty(document,'hidden',{configurable:true,value:true});
  document.dispatchEvent(new Event('visibilitychange'));
  check(image.hidden && !image.hasAttribute('src'),'hidden tab retained pixels');
  await test('result','ok');
})().catch(e=>fetch('/fixture/result',{method:'POST',body:String(e.message).slice(0,120)}));
</script>"""


class MobileStream(unittest.TestCase):
    def test_frame_changes_steering_and_invalidation_on_one_socket(self):
        self.exercise(False)

    def test_layout_restores_live_camera(self):
        self.exercise(True)

    def test_android_pixels_and_private_clear(self):
        self.exercise(False,android=True)

    def exercise(self, switch, android=False):
        chrome = (os.getenv('CHROME') or shutil.which('chromium') or shutil.which('google-chrome')
                  or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
        if not Path(chrome).is_file():
            self.skipTest('Chrome is unavailable')
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        resident = server.Resident(root/'data')
        self.addCleanup(resident.world.db.close)
        self.addCleanup(resident.stop.set)
        local = server.Server(resident, 0)
        network = (ipaddress.ip_interface('127.0.0.1/8'), 'test.local', 'pin')
        settings = patch.multiple(lan, PORT=0, UPSTREAM=local.server_address, discover=lambda: network)
        settings.start()
        self.addCleanup(settings.stop)
        proxy = lan.OwnerServer(resident.data, *network)
        code = lan.invite(resident.data)
        probe = PROBE.replace(b'__INVITE__',json.dumps(code).encode())
        if android:
            probe=probe.replace(b"  Object.defineProperty(document,'hidden'", b'''
  document.querySelector('[data-tab=display]').click();
  const phone=document.querySelector('#screen');
  for(const index of [0,1]){
    ctx.fillStyle=index?'#00ff00':'#ff0000';ctx.fillRect(0,0,36,60);
    await test('phone',await new Promise(resolve=>canvas.toBlob(resolve,index?'image/jpeg':'image/png')));
    await until(()=>{
      if(phone.hidden||!phone.complete||!phone.naturalWidth)return false;
      ctx.drawImage(phone,0,0);
      return ctx.getImageData(10,10,1,1).data[index]>220;
    },'missing Android pixels');
  }
  await test('private','');
  await until(()=>phone.hidden&&!phone.hasAttribute('src'),'private screen retained');
  await test('manual',await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg')));
  const owner=document.querySelector('#owner-display');
  await until(()=>!owner.hidden&&owner.naturalWidth&&owner.offsetHeight,'missing manual Android');
  check(phone.hidden&&!phone.hasAttribute('src'),'shared display got owner pixels');
  await test('resume','');
  await until(()=>owner.hidden&&!owner.hasAttribute('src'),'retained owner frame');
  Object.defineProperty(document,'hidden' ''')
        if switch:
            anchor = b"  Object.defineProperty(document,'hidden'"
            probe = probe.replace(anchor, b"""
  const layout = m=>document.querySelector('#room-layout [data-layout='+m+']').click();
  layout('tools');
  check(image.hidden && !image.hasAttribute('src'),'tools retained pixels');
  await new Promise(resolve=>setTimeout(resolve,650));
  layout('scene');
  await until(()=>preview()?.offsetHeight,'no resumed preview');
  await send('resumed','#00ff00',1);
  layout('split');
  check(!image.hidden,'split lost frame');
""" + anchor)
        page = owner_page().replace(b'</body>',probe+b'</body>')
        bundle = patch.object(server,'owner_page',return_value=page)
        bundle.start()
        self.addCleanup(bundle.stop)
        reports = queue.Queue()
        paths = []
        pole_pitch=[0.]

        class Fixture(lan.Handler):
            def live(self):
                paths.append('ws')
                return super().live()

            def do_POST(self):
                if self.path == '/api/observer':
                    paths.append('http')
                if not self.path.startswith('/fixture/'):
                    return super().do_POST()
                body = self.rfile.read(int(self.headers.get('Content-Length',0)))
                op = self.path.split('/')[-1]
                if op == 'result':
                    reports.put(body.decode())
                elif op in ('manual','resume'):
                    with resident.world.lock:
                        resident.world.s['paused']=op=='manual'
                        resident.world.s['pauseTime']=time.time()
                        resident.world.device.ui['blocked']='authentication'
                        resident.world.device.seen=time.time()
                    if op=='manual':
                        for _ in range(100):
                            with resident.world.lock:
                                owner=resident.owner_touch
                                if owner.ticket:
                                    owner.publish(resident.world,owner.ticket,body)
                                    break
                            time.sleep(.035)
                elif op in ('phone','private'):
                    with resident.world.lock:
                        dev=resident.world.device
                        dev.seen=resident.screen_at=time.time()
                        resident.screen_view=hashlib.sha256(body).hexdigest()
                        dev.ui=dict(view=resident.screen_view,sensitive=op=='private',package='app',
                                    device='play',apps=[],nodes=[],physical=False,blocked='')
                        resident.screen=body
                        resident.phone_ready.set()
                        resident.phone_ready=threading.Event()
                elif op == 'revision':
                    with resident.world.lock:
                        resident.world.s['roomRevision'] = 'next'
                else:
                    if not (body.startswith(b'\xff\xd8') and body.endswith(b'\xff\xd9')):
                        return self.send_error(400)
                    deadline = time.monotonic()+4
                    while time.monotonic()<deadline:
                        with resident.world.lock:
                            demand = resident.render_demand()
                            lens = 'room' if op in ('room','zoom','drag','pole','recover') else 'follow'
                            valid=demand and demand['lens']==lens and (op!='zoom' or demand['zoom']>1)
                            if valid and op=='drag':valid=-.25<demand['yaw']<0 and 0<demand['pitch']<.25
                            if valid and op=='pole':valid=demand['pitch']>1
                            if valid and op=='recover':valid=1<demand['pitch']<pole_pitch[0]-.005
                            if valid:
                                if op=='pole':pole_pitch[0]=demand['pitch']
                                camera = resident.camera_for(demand['id'])
                                camera.accept_observer(demand['id'],resident.world.s['roomRevision'],'',
                                                       body,json.dumps(server.camera_pose(demand)))
                                break
                        time.sleep(.025)
                    else:
                        return self.send_error(409)
                self.send_response(204)
                self.end_headers()

        proxy.RequestHandlerClass = Fixture
        for srv in (local,proxy):
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
        # Trust only the temporary proxy certificate in a fresh browser profile.
        pub = subprocess.check_output(['/usr/bin/openssl','x509','-in',resident.data/'lan/room.crt',
                                       '-pubkey','-noout'])
        der = subprocess.check_output(['/usr/bin/openssl','pkey','-pubin','-outform','DER'], input=pub)
        pin = base64.b64encode(hashlib.sha256(der).digest()).decode()
        with subprocess.Popen([chrome, '--headless=new', '--enable-unsafe-swiftshader', '--disable-extensions','--no-first-run',
                '--disable-sync','--user-data-dir='+str(root/'chrome'),
                '--ignore-certificate-errors-spki-list='+pin, '--window-size=400,760',
                '--user-agent=Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130 Mobile Safari/537.36',
                f'https://127.0.0.1:{proxy.server_port}/'],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as browser:
            try:
                try:
                    result = reports.get(timeout=30)
                except queue.Empty:
                    self.fail(f'Browser did not finish, observed transports {paths}')
                self.assertEqual(result,'ok',paths)
                self.assertEqual(paths,['ws'] * (2 if switch or android else 1))
            finally:
                browser.terminate()
                try:
                    browser.wait(5)
                except subprocess.TimeoutExpired:
                    browser.kill()
