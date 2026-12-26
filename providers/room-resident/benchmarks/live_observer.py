"""Isolated Mac replay. Only GETs a state snapshot and its private Portrait.

Run from the candidate Room root. The working Mac server receives no controls,
appearance samples, camera writes, signaling or other mutations. No frame or
model data is recorded. Set ROOM_SOURCE to the reference checkout for a
pre-change measurement with the same harness.
"""
import argparse
import collections
import gzip
import io
import json
import os
from pathlib import Path
import secrets
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

ROOT = Path(os.environ.get('ROOM_SOURCE', Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from browser_page import owner_page

PROBE = b"""<script>
const send=(p,b)=>fetch(p,{method:'POST',body:JSON.stringify(b)});
let reports=0;
window.addEventListener('webglcontextlost',()=>log('WebGL context lost'),true);
function log(...args){
 if(reports++<4)send('/diagnostic',args.map(v=>String(v).slice(0,160)));
}
window.addEventListener('error',e=>log(e.message));
window.addEventListener('unhandledrejection',e=>log(e.reason));
console.warn=console.error=log;
let busy=false;
setInterval(async()=>{
 if(busy||!globalThis.__roomPerformance)return;
 busy=true;
 try{
   const m=globalThis.__roomPerformance;
   await send('/probe',{...m,gpu:globalThis.__roomComputeStats,media:await m.video?.()});
 }finally{busy=false}
},1000);

</script>"""
WATCH = b"""<!doctype html><div id="world"><img id="observer"><div id="fabric-plane" hidden></div></div>
<script type="module">
import {observerReceiver} from './observer_rtc.js';
let state;
console.warn=(...args)=>fetch('/diagnostic',{method:'POST',body:JSON.stringify(args.map(x=>String(x).slice(0,100)))});
const api=async(p,o)=>{
 const r=await fetch(p,o);
 if(!r.ok)throw Error('Signal '+r.status);
 return r;
};
while(!(state=await (await fetch('/context')).json()).ready)
 await new Promise(r=>setTimeout(r,150));
const world=document.querySelector('#world');
let count=0,last=0,gaps=[],started=0,video,avc;
observerReceiver({api,world,image:document.querySelector('img'),onPresent:data=>{
 if(last)gaps.push(data.time-last);
 count++;last=data.time;avc=data;
},
 controls:()=>({viewer:'e'.repeat(32),lens:state.lens}),current:()=>state,
 state:()=>({roomRevision:state.revision}),outfit:()=>state.outfit,visible:()=>true});
function tick(t,m){
 if(last)gaps.push(t-last);
 if(!started)started=t;
 count++;last=t;
 video.requestVideoFrameCallback(tick);
}
setInterval(()=>{
 const v=world.querySelector('video');
 if(v&&video!==v){video=v;v.requestVideoFrameCallback(tick)}
 if(avc&&!v){
   fetch('/probe',{method:'POST',body:JSON.stringify({role:'receiver',count,frames:avc.decoded,
     dropped:avc.decoded-count,width:avc.width,height:avc.height,transport:'avc',gaps:gaps.splice(0)})});
   return;
 }
 if(!video||!video.videoWidth)return;
 const q=video.getVideoPlaybackQuality();
 fetch('/probe',{method:'POST',body:JSON.stringify({role:'receiver',count,frames:q.totalVideoFrames,
  dropped:q.droppedVideoFrames,width:video.videoWidth,height:video.videoHeight,
  gaps:gaps.splice(0),started,last})});
},1000);
</script>"""


def main():
    options = argparse.ArgumentParser()
    options.add_argument('--lens', choices=['room','follow'], default='room')
    options.add_argument('--seconds', type=int, default=16)
    options.add_argument('--baseline', action='store_true')
    options.add_argument('--jpeg', action='store_true')
    args = options.parse_args()
    data = Path.home()/'.local/share/biome-room/data'
    token = (data/'owner.token').read_text().strip()

    def read(route):
        with urlopen(Request('http://127.0.0.1:18765'+route,
                             headers={'Authorization':'Bearer '+token}),timeout=45) as response:
            return response.read()

    state = json.loads(read('/api/state'))
    assert state.get('silk') and state.get('portraitDigest'), 'No active Silk rig'
    for field in ('brain','messages','appearance','handset','playSetup','observer','recording',
                  'viewCapture','shutter','portraitVersions','notes','motionLearning','conversation'):
        state.pop(field,None)
    state['screen']=False
    nonce=secrets.token_hex(20)
    camera=dict(lens=args.lens,yaw=0,pitch=0,zoom=1,aspect=9/16)
    jpeg_only=args.baseline or args.jpeg
    page=owner_page()
    if not args.baseline:
        page=page.replace(b'</head>',PROBE+b'</head>',1)
    reports=collections.defaultdict(list)
    packets=collections.defaultdict(list)
    errors=[]
    signals=collections.Counter()
    context={'ready':False}
    probes=set()
    dimensions=collections.Counter()
    start=time.monotonic()

    from server import Handler as RoomHandler,Resident
    class Handler(RoomHandler):
        def log_message(self,*args):
            pass

        def send_response(self,code,*args):
            if code!=200 and self.path=='/api/observer' and len(errors)<4:
                errors.append([self.command,self.headers.get('Content-Type'),code])
            super().send_response(code,*args)

        def send_data(self,body,mime='application/json',cookie=False):
            if not isinstance(body,bytes):
                body=json.dumps(body).encode()
            self.send_response(200)
            self.send_header('Content-Type',mime)
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            if cookie:
                self.send_header('Set-Cookie','run='+nonce+'; HttpOnly; SameSite=Strict; Path=/')
            self.end_headers()
            self.wfile.write(body)

        def relay(self,data,role):
            # Exercise the production authorization, packet framing, camera
            # binding, queue and expiry against a throw-away world.
            self.rfile=io.BytesIO(data)
            self.headers.replace_header('Content-Length',str(len(data)))
            del self.headers['Authorization']
            self.headers['Authorization']='Bearer '+resident.keys[role]
            return RoomHandler.do_GET(self)

        def do_GET(self):
            if self.path=='/watch/'+nonce and not jpeg_only:
                return self.send_data(WATCH.replace(b'<script type="module">',b'<base href="/"><script type="module">'),'text/html',True)
            if self.path=='/'+nonce:
                return self.send_data(page,'text/html; charset=utf-8',True)
            if self.headers.get('Cookie')!='run='+nonce:
                return self.send_error(403)
            if self.path=='/':
                return self.send_data(page,'text/html; charset=utf-8')
            if self.path=='/observer_rtc.js' and not jpeg_only:
                return self.send_data((ROOT/'web/observer_rtc.js').read_bytes(),'text/javascript')
            if self.path=='/context':
                return self.send_data(context)
            if self.path=='/api/state':
                with resident.world.lock:
                    observer=view.observer if args.baseline else view.render_request()
                return self.send_data(dict(state,observer=observer,clock=state['clock']+time.monotonic()-start))
            if self.path=='/model/portrait.gz':
                return self.send_data(read(self.path),'application/octet-stream')
            return self.send_error(404)

        def do_PUT(self):
            if self.headers.get('Cookie')!='run='+nonce:
                return self.send_error(403)
            data=self.rfile.read(int(self.headers['Content-Length']))
            if self.path=='/api/observer':
                if self.headers.get('Content-Type')=='application/x-room-rgba':
                    packets['native'].append(time.monotonic())
                    return self.relay(data,'renderer')
                if self.headers.get('Content-Type')=='video/h264':
                    packets['avc'].append(time.monotonic())
                    return self.relay(data,'renderer')
                offset=max(data.find(b'\xff\xc0'),data.find(b'\xff\xc2'))
                if offset>0:
                    dimensions[(int.from_bytes(data[offset+7:offset+9],'big'),int.from_bytes(data[offset+5:offset+7],'big'))]+=1
                context.update(ready=True,id=camera['id'],revision=self.headers['X-Room-Revision'],
                               outfit=self.headers['X-Observer-Outfit'],view='',lens=args.lens)
                packets[self.path].append(time.monotonic())
                return self.relay(data,'renderer')
            elif self.path=='/api/appearance':
                if self.headers.get('Content-Encoding')=='gzip':
                    data=gzip.decompress(data)
                touch=json.loads(data).get('articulation',{}).get('tactile',{})
                probes.add((touch.get('status'),touch.get('surfaces'),len(touch.get('hands',{}))))
            packets[self.path].append(time.monotonic())
            self.send_data({})

        def do_POST(self):
            if self.headers.get('Cookie')!='run='+nonce:
                return self.send_error(403)
            obj=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if self.path=='/probe':
                reports[obj['role']].append((time.monotonic(),obj))
            elif self.path=='/diagnostic':
                if len(errors)<5:
                    errors.append(obj)
            elif self.path=='/api/observer':
                signals[obj['rtc']]+=1
                return self.relay(json.dumps(obj,separators=(',',':')).encode(),
                                  'renderer' if obj['rtc']=='answer' else 'owner')
            self.send_data({})
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server,tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        resident=server.resident=Resident(Path(profile)/'disposable')
        resident.world.s['roomRevision']=state['roomRevision']
        view=resident.viewer('e'*32)
        view.observe(camera,wait=True)
        view.observer_until=time.monotonic()+120+args.seconds
        camera=view.observer
        threading.Thread(target=server.serve_forever,daemon=True).start()
        exe=os.environ.get('CHROME') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
        flags=[exe,'--headless=new','--enable-gpu','--no-first-run','--no-default-browser-check',
              '--disable-background-networking','--disable-popup-blocking','--disable-background-timer-throttling',
              '--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows','--disable-sync',
              '--disable-extensions','--window-size=740,1300']
        def launch(folder,path):
            return subprocess.Popen(flags+['--user-data-dir='+str(Path(profile)/folder),
              f'http://127.0.0.1:{server.server_port}/'+path],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        process=launch('simulation',nonce+'#render=replay')
        viewer=None
        try:
            until=start+72
            since=None
            while time.monotonic()<until and process.poll() is None:
                time.sleep(.25)
                if not jpeg_only and not viewer and any(x.get('draws',0)>=5 for _,x in reports['observer']):
                    viewer=launch('viewer','watch/'+nonce)
                if args.baseline:
                    ready=len(packets['/api/observer'])>=5
                elif args.jpeg:
                    ready=len(reports['observer'])>=6
                else:
                    ready=len(reports['receiver'])>=4 and reports['receiver'][-1][1]['count']>3
                if ready and since is None:
                    since=time.monotonic()
                    until=since+args.seconds
                if not since and time.monotonic()>start+40 and not reports['observer'] and errors:
                    break
            end=time.monotonic()
        finally:
            for proc in (process,viewer):
                if proc:
                    proc.terminate()
                    try:proc.wait(5)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait()
            resident.stop.set()
            server.shutdown()
            resident.world.db.close()
    print('reference',args.baseline,'lens',args.lens,'action',state.get('action'),'host',os.getloadavg())
    print('video uploads',len(packets['avc'])+len(packets['native']))
    print('errors',errors,'dimensions',dimensions,'sensing',probes,'signals',signals)
    for role,samples in reports.items():
        if role=='observer':
            print('display sample maxima',{key:max((s.get(key,0) for _,s in samples),default=0) for key in ('ready','poses','draws','dynamicKB','blendMs','presentationMs')})
        for key in ('updateMs','senseMs','blendMs','presentationMs'):
            values=[s[key] for t,s in samples if (since or start)<=t<end and key in s]
            if values:print(key,round(statistics.median(values),2))
    warmed=bool(since)
    if not since:
        print('WARMUP FAILED, diagnostics only')
        since=start
    print('window',round(end-since,2),'counts',{k:len([t for t in v if since<=t<end]) for k,v in packets.items()})
    for role,series in reports.items():
        rows=[(t,row) for t,row in series if since<=t<end]
        if len(rows)<2:
            print(role,'insufficient',len(rows),series[-1][1] if series else '')
            continue
        a,b=rows[0][1],rows[-1][1]
        dt=rows[-1][0]-rows[0][0]
        print(role,'seconds',round(dt,2),'rates',{k:round((b[k]-a[k])/dt,2) for k in
             ('updates','senses','poses','draws','jpegs','phone','eyes','count','frames','dropped') if k in b})
        print('last', {k:v for k,v in b.items() if k not in ('gaps','started','last')})
        if role=='receiver':
            gaps=[g for _,r in rows for g in r['gaps']]
            if gaps:print('gaps_ms_median_max',statistics.median(gaps),max(gaps))
        if a.get('media') and b.get('media') and all('framesEncoded' in x['media'][0] for x in (a,b)):
            print('encoder_fps',round((b['media'][0]['framesEncoded']-a['media'][0]['framesEncoded'])/dt,2))
    if not warmed:raise SystemExit('No sustained playback')
    if not jpeg_only:
        samples=[r for t,r in reports['receiver'] if since<=t<end]
        if len(samples)<2 or samples[-1]['count']<=samples[0]['count']:
            raise SystemExit('No presentation in measurement window')
        if any((r['width'],r['height'])!=(720,1280) for r in samples):
            raise SystemExit('Playback dimensions changed')

if __name__=='__main__':
    main()
