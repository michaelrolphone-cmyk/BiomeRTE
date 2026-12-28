"""Real independent Chrome child; main-thread solver must not starve pose delivery."""
import http.server,json,os,shutil,subprocess,tempfile,threading,time,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SCRIPT="""import * as T from 'three';
import {publisher,presentationChannel,retainedPresentationDemand} from './web/observer_scene.js';
const event=async(name,extra={})=>fetch('/event',{method:'POST',body:JSON.stringify({name,...extra})});
const wait=ms=>new Promise(ok=>setTimeout(ok,ms));
const hash=new URLSearchParams(location.hash.slice(1));
if(hash.has('presentation')){
 await wait(300);await event('child-ready');
 presentationChannel(hash.get('presentation'),packet=>{
   const demand=retainedPresentationDemand({revision:'r',outfit:'o',portraitDigest:'p',demand:{id:'view',yaw:.25}},{...packet.state,presentationOutfit:'o'},'p');
   void event('pose-delivered',{poseAt:packet.acceptedPose.poseAt,x:packet.pose[0],yaw:demand.yaw});
 },()=>{},true);
}else{
 const mode=new URLSearchParams(location.search).get('mode');
 sessionStorage.setItem('render','neutral');
 const root=new T.Group();root.position.x=1;root.updateMatrixWorld(true);
 const send=publisher(mode==='hosted-awaited'?{resident:true,onDemand:true}:{resident:true,localSession:'neutral'});
 send.publish({root},{roomRevision:'r',clock:10,observer:{id:'view'}},'r',true,undefined,{poseAt:123,poseClock:10});
 await event('published');
 if(mode!=='unawaited'){if(!await send.waitForPose())throw Error('missing actual ack');await event('pose-ack');}
 else await wait(50);
 void event('solve-enter');
 const end=performance.now()+1800;while(performance.now()<end){}
 await event('solve-exit');await wait(700);
}
"""
class ChildHandshake(unittest.TestCase):
 def test_real_child_gets_exact_pose_before_long_solve(self):
  chrome=os.getenv('CHROME') or shutil.which('chromium') or shutil.which('google-chrome') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  if not Path(chrome).is_file():self.skipTest('Chrome unavailable')
  with tempfile.TemporaryDirectory() as folder:
   tmp=Path(folder);bundle=tmp/'bundle.js'
   subprocess.run([str(ROOT/'node_modules/.bin/esbuild'),'--bundle','--format=esm','--target=es2022','--sourcefile=handshake.js','--outfile='+str(bundle)],input=SCRIPT,text=True,cwd=ROOT,check=True,capture_output=True)
   for mode in ('unawaited','awaited','hosted-awaited'):
    events=[];lock=threading.Lock()
    class Handler(http.server.BaseHTTPRequestHandler):
     def log_message(self,*a):pass
     def do_GET(self):
      body=bundle.read_bytes() if self.path=='/bundle.js' else b'<script type="module" src="/bundle.js"></script>';self.send_response(200);self.send_header('Content-Type','text/javascript' if self.path=='/bundle.js' else 'text/html');self.end_headers();self.wfile.write(body)
     def do_POST(self):
      d=json.loads(self.rfile.read(int(self.headers['Content-Length']))); 
      with lock:events.append((time.monotonic(),d))
      self.send_response(200);self.end_headers()
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
    proc=subprocess.Popen([chrome,'--headless=new','--no-first-run','--disable-popup-blocking','--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows','--user-data-dir='+str(tmp/mode),f'http://127.0.0.1:{server.server_port}/?mode={mode}'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
     end=time.monotonic()+20
     while time.monotonic()<end:
      with lock:names=[d['name'] for _,d in events]
      if 'pose-delivered' in names and 'solve-exit' in names:break
      time.sleep(.05)
     with lock:result=list(events)
     names=[d['name'] for _,d in result]
     print(mode,[(round(t-result[0][0],3),d) for t,d in result],flush=True)
     pose=next(d for _,d in result if d['name']=='pose-delivered')
     self.assertEqual(pose,dict(name='pose-delivered',poseAt=123,x=1,yaw=.25))
     if mode=='unawaited':self.assertLess(names.index('child-ready'),names.index('solve-exit'));self.assertLess(names.index('solve-exit'),names.index('pose-delivered'))
     else:self.assertLess(names.index('pose-delivered'),names.index('solve-enter'));self.assertLess(names.index('pose-ack'),names.index('solve-enter'))
    finally:
     proc.terminate();proc.wait(timeout=5);server.shutdown();server.server_close()
