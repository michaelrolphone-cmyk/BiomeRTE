"""In a real Chrome viewer, no encoded output must not hide the JPEG fallback."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

ROOT=Path(__file__).resolve().parents[1]
PAGE=b"""<!doctype html><meta charset=utf-8>
<div id="world" style="position:relative;width:360px;height:640px">
<img id="observer" style="width:100%;height:100%"><div id="fabric-plane" hidden></div></div>
<script type="module">
import {observerReceiver} from './observer_rtc.js';
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const image=document.querySelector('#observer'), world=document.querySelector('#world');
const native=document.createElement('canvas');native.width=720;native.height=1280;
const ctx=native.getContext('2d');let jpeg=0, bad=0, received=0, failed=0, samples=0, retries=[];
const paint=async()=>{ctx.fillStyle=jpeg%2?'#2266bb':'#3266bb';ctx.fillRect(0,0,720,1280);
  const source=native.toDataURL('image/jpeg',.90),next=new Image();next.src=source;
  await next.decode();image.src=source;jpeg++;};
await paint();
const timer=setInterval(paint,200);
const original=globalThis.VideoDecoder;
if(!original)throw Error('Chrome WebCodecs unavailable');
const api=async(p,{body,signal})=>{
 const message=JSON.parse(body);retries.push(message.rtc);
 if(message.rtc==='config')return {json:async()=>({ice:[],avc:true,native:false})};
 if(message.rtc==='avc'){
  received++;
  // A real admitted transport with silent encoder, as observed on the Mac.
  return new Response(new ReadableStream({start(controller){signal.addEventListener('abort',()=>{failed++;controller.close()})}}),
   {headers:{'Content-Type':'application/x-room-stream'}});
 }
 if(message.rtc==='offer')throw Error('No media route');
 return {json:async()=>({})};
};
const receiver=observerReceiver({api,world,image,controls:()=>({lens:'room',viewer:'a'.repeat(32)}),
 current:()=>({id:'b'.repeat(32),view:'',revision:'r'}),state:()=>({roomRevision:'r'}),outfit:()=> 'top',visible:()=>true});
const check=setInterval(()=>{samples++;
 const overlay=world.querySelector('#observer-video');
 if(image.hidden||!image.complete||!image.naturalWidth||overlay&&!overlay.hidden)bad++;
},80);
try{
  await wait(7300); 
  if(received!==1||failed!==1||!retries.includes('offer')||bad||jpeg<10||image.naturalWidth!==720||image.naturalHeight!==1280)
   throw Error(JSON.stringify({received,failed,retries,bad,jpeg,samples}));
  await fetch('/result',{method:'POST',body:JSON.stringify({ok:true,received,failed,retries,bad,jpeg,samples})});
}catch(e){await fetch('/result',{method:'POST',body:JSON.stringify({error:String(e)})})}
finally{clearInterval(timer);clearInterval(check);receiver.close()}
</script>"""

class ObserverFallback(unittest.TestCase):
    def test_silent_encoder_does_not_blank_real_jpeg_view(self):
        chrome=os.getenv('CHROME') or shutil.which('chromium') or shutil.which('google-chrome') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
        if not Path(chrome).is_file(): self.skipTest('Chrome unavailable')
        result={};done=threading.Event()
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                if self.path=='/':body,mime=PAGE,'text/html'
                elif self.path=='/observer_rtc.js':body,mime=(ROOT/'web/observer_rtc.js').read_bytes(),'text/javascript'
                else:return self.send_error(404)
                self.send_response(200);self.send_header('Content-Type',mime);self.end_headers();self.wfile.write(body)
            def do_POST(self):
                if self.path!='/result':return self.send_error(404)
                result.update(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(204);self.end_headers();done.set()
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server,tempfile.TemporaryDirectory() as profile:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            process=subprocess.Popen([chrome,'--headless=new','--enable-gpu','--no-first-run','--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows','--window-size=390,844','--user-data-dir='+profile,'http://127.0.0.1:%d/'%server.server_port],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(done.wait(25),'no browser receipt')
                self.assertTrue(result.get('ok'),result)
                print('JPEG visibility and codec fallback',result)
            finally:
                process.terminate()
                try:process.wait(5)
                except subprocess.TimeoutExpired:process.kill();process.wait()
                server.shutdown()
