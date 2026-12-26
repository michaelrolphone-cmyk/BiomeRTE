"""Decode a real canvas stream with two Chrome peers and no external services."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

ROOM = Path(__file__).resolve().parents[1]
PAGE = b"""<!doctype html><meta charset=utf-8>
<div id="world"><img id="observer"><div id="fabric-plane" hidden></div></div>
<script type="module">
import {observerReceiver,observerSender} from './observer_rtc.js';
const report = data => fetch('/result',{method:'POST',body:JSON.stringify(data)});
const wait = ms => new Promise(resolve => setTimeout(resolve,ms));
const assert = (ok,text) => {if (!ok) throw Error(text)};
const world = document.querySelector('#world'), image = document.querySelector('#observer');
const c = {viewer:'f'.repeat(32),lens:'room'}, meta = {revision:'r',outfit:'top',view:''};
const current = {id:'a'.repeat(32),revision:meta.revision,view:''};
const demand = {id:current.id,lens:'room'};
let answer, sent = 0, calls = [];
const api = async (path,{body}) => {
  const p = JSON.parse(body);
  calls.push(p.rtc);
  assert(path === '/api/observer' && p.id === demand.id, 'wrong camera');
  if (p.rtc === 'offer') {
    demand.rtc = {key:p.key,offer:p.sdp,revision:p.revision,outfit:p.outfit};
  }
  if (p.rtc === 'answer') {
    assert(p.key === demand.rtc.key, 'wrong answer');
    answer = p.sdp;
    delete demand.rtc.offer;
  }
  return {json:async()=>({ice:[],answer})};
};
const canvas = document.createElement('canvas');
canvas.width=720;canvas.height=1280;
const ctx = canvas.getContext('2d');
const sender = observerSender(api);
const receiver = observerReceiver({api,world,image,controls:()=>c,current:()=>current,
  visible:()=>true,state:()=>({roomRevision:'r'}),outfit:()=>meta.outfit});
const timer = setInterval(()=>{
  ctx.fillStyle = 'rgb(12,87,163)';ctx.fillRect(0,0,720,1280);
  ctx.fillStyle = '#fff';ctx.fillRect((performance.now()/2)%700,0,20,100);
  if(sender.push(canvas,demand,meta))sent++;
  // The next draw on the same canvas belongs to a different camera.
  ctx.fillStyle = '#ff0000';ctx.fillRect(0,0,720,1280);
},33);
try {
  let video = null;
  for(let i=0;i<130;i++){
    await wait(100);
    video = document.querySelector('video');
    if (video && !video.hidden && video.videoWidth && sent>12)break;
  }
  assert(video && !video.hidden && video.videoWidth, 'no video');
  assert(video.videoWidth === 720 && video.videoHeight === 1280,'unexpected size');
  const probe = document.createElement('canvas').getContext('2d');
  probe.drawImage(video,320,600,1,1,0,0,1,1);
  const [r,g,b] = probe.getImageData(0,0,1,1).data;
  assert(b>120 && g>55 && r<60,'wrong pixels');
  let summary;
  if (location.search === '?benchmark') {
    await wait(1500);
    const [base] = await sender.stats(), t0 = performance.now(), n0 = sent;
    let presented = 0, id;
    const count = () => {presented++;id=video.requestVideoFrameCallback(count)};
    id=video.requestVideoFrameCallback(count);
    await wait(10000);
    video.cancelVideoFrameCallback(id);
    const [end] = await sender.stats(), secs = (performance.now()-t0)/1000;
    summary = {seconds:secs,submittedFPS:(sent-n0)/secs,
      encodedFPS:(end.framesEncoded-base.framesEncoded)/secs,
      presentedFPS:presented/secs,bitrate:8*(end.bytesSent-base.bytesSent)/secs};
  }
  const stats=await sender.stats();
  assert(stats[0].framesEncoded>1, 'encoder did not run');
  assert(!sender.push(canvas,demand,{...meta,view:'private-phone'}),'phone view published');
  assert((await sender.stats()).length===0,'old sender retained');
  current.view = 'private-phone';
  image.hidden = true;
  await wait(50);
  assert(!document.querySelector('video'),'overlay retained');
  assert(!sender.push(canvas,demand,{...meta,revision:'other'}),'expired frame accepted');
  assert(!sender.push(canvas,demand,{...meta,outfit:'changed'}),'old outfit published');
  assert(!sender.push(canvas,{...demand,lens:'eyes'},meta),'private eye camera exposed');
  await report({ok:true,sent,stats,calls,summary});
} catch(e) {await report({error:String(e),calls,sent})}
finally {clearInterval(timer);receiver.close();sender.close()}
</script>"""


class ObserverVideo(unittest.TestCase):
    def test_peer_decode_and_privacy(self):
        chrome = (os.getenv('CHROME') or shutil.which('chromium') or shutil.which('google-chrome')
                  or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
        if not Path(chrome).is_file():
            self.skipTest('Chrome unavailable')
        result = {}
        done = threading.Event()

        class TestHandler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def do_GET(self):
                if self.path in ('/', '/?benchmark'):
                    body, mime = PAGE, 'text/html'
                elif self.path == '/observer_rtc.js':
                    body, mime = (ROOM/'web/observer_rtc.js').read_bytes(), 'text/javascript'
                else:
                    return self.send_error(404)
                self.send_response(200)
                self.send_header('Content-Type', mime)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if self.path != '/result':
                    return self.send_error(404)
                result.update(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(204)
                self.end_headers()
                done.set()

        with ThreadingHTTPServer(('127.0.0.1',0),TestHandler) as httpd, tempfile.TemporaryDirectory() as profile:
            threading.Thread(target=httpd.serve_forever,daemon=True).start()
            mode='?benchmark' if os.getenv('ROOM_RTC_BENCHMARK') else ''
            cmd=[chrome,'--headless=new','--enable-gpu','--no-first-run','--no-default-browser-check',
                 '--disable-background-timer-throttling','--disable-background-networking',
                 '--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows',
                 '--user-data-dir='+profile,'http://127.0.0.1:%s/'%httpd.server_port+mode]
            process = subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                for _ in range(350):
                    if done.wait(.1) or process.poll() is not None:break
                self.assertTrue(result.get('ok'), (result,process.poll()))
                if mode:print(json.dumps(result,sort_keys=True))
            finally:
                process.terminate()
                try:process.wait(5)
                except subprocess.TimeoutExpired:process.kill();process.wait()
                httpd.shutdown()


if __name__ == '__main__':
    unittest.main()
