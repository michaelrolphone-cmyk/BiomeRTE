"""Exercise the installed owner page with real Chrome input and an independent viewer.

python3 benchmarks/embodied_live.py --seconds 20 --captures 3
By default only the shutter URLs are intercepted. They use production SQLite
admission against a temporary copy of the relevant source receipts. Nothing
is placed in the gallery. --live-captures uses the live service, creates real
photos and queues local rendering. It refuses an enabled automatic transform
pipeline. Existing gallery settings and jobs are never changed.

Use --checkpoints-only for a read-only archive and durable-clock baseline
without owner credentials, a browser or network access. This mode cannot
measure screen, tactile or in-memory update rates.

Run on the Room host using its Python environment and CHROME if needed.
Reports omit credentials, device images, messages, geometry and body poses.
"""
import argparse
import base64
import contextlib
import hashlib
import http.client
import json
from itertools import groupby
import os
from pathlib import Path
import select
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
clock = time.monotonic


def digest(data):
    return hashlib.sha256(data).hexdigest()


def readonly(data):
    return sqlite3.connect((data/'room.sqlite').resolve().as_uri()+'?mode=ro', uri=True, timeout=2)


def median(values):
    values = [n for n in values if n is not None]
    return round(statistics.median(values), 2) if values else None


def checkpoint(db):
    # Never use the extrapolated wall-time sample from /state as a physical update.
    row = db.execute("""SELECT json_extract(data,'$._wardrobeCheckpoint.sha256'),
        json_extract(data,'$._wardrobeCheckpoint.frameClock'),
        json_extract(data,'$.activity.physicalFrame.clock'),
        json_extract(data,'$.activity.physicalFrame.elapsed'),
        json_extract(data,'$.quiltSurface.materialClock.acceptedSteps'),
        json_extract(data,'$.quiltSurface.materialClock.acceptedAt'),
        json_extract(data,'$.activity.action'), json_extract(data,'$.physicalEpoch')
        FROM state WHERE id=1""").fetchone()
    return dict(zip(('wardrobe','wardrobeClock','motionClock','elapsed','quiltSteps',
                     'quiltAt','activity','epoch'), row))


def durable_window(data, seconds, interval):
    """An idle or blocked writer can yield many identical SQLite reads."""
    rows=[]
    with contextlib.closing(readonly(data)) as db:
        row=db.execute("SELECT receipt FROM owner_capture_sources ORDER BY rowid DESC LIMIT 1").fetchone()
        source=json.loads(row[0]) if row else {}
        # Whitelist only provenance. Never export a pose or image.
        baseline={k:source.get(k) for k in ('id','digest','capturedAt','clock','quiltSeq','poseAt','materialPending')}
        start=clock()
        while True:
            at=time.time()
            elapsed=clock()-start
            rows.append(dict(at=at,physical=checkpoint(db)))
            if elapsed>=seconds:
                break
            time.sleep(min(interval,seconds-elapsed))
    # Repeated reads are evidence about the stored head only. Credit no
    # cross-epoch deltas or absent in-memory counters.
    fields=('wardrobe','wardrobeClock','motionClock','quiltSteps')
    def changes(field):
        values=[r['physical'][field] for r in rows]
        if None in values or len({r['physical']['epoch'] for r in rows})!=1:
            return None
        return sum(a!=b for a,b in zip(values,values[1:]))
    return dict(scope="Read-only durable checkpoints. No display or tactile sampling.",
                firstArchive=baseline,seconds=elapsed,samples=rows,
                observedChanges={k:changes(k) for k in fields})


def read(port, token, path):
    start = clock()
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
    try:
        conn.request('GET', '/api/'+path, headers={'Authorization':'Bearer '+token})
        r = conn.getresponse()
        body = r.read()
        now = time.time()
        result = dict(status=r.status, ms=round((clock()-start)*1000, 2), at=now)
        if path == 'state' and r.status == 200:
            s = json.loads(body)
            work = s.get('physicalWork') or {}
            appearance = s.get('appearance') or {}
            touch = appearance.get('articulation') or {}
            result.update(tactileAt=touch.get('observedAt'), tactileClock=touch.get('clock'),
                          tactileCapturedAt=touch.get('capturedAt'), tactileStatus=touch.get('status'),
                          action=s.get('action'), phase=work.get('phase'), pending=work.get('pending'),
                          fitSamples=appearance.get('fitSamples'), fitSource=appearance.get('source'),
                          independent=s.get('independentView'))
        elif path == 'screen.png':
            stamp = r.getheader('X-Captured-At')
            if r.status == 200 and body and stamp:
                result.update(capturedAt=float(stamp), ageMs=round((now-float(stamp))*1000,2))
            else:
                result['blocked'] = r.getheader('X-Android-Blocked')
        elif path.startswith('camera.jpg'):
            # Older servers may ignore the lens query and give a phone JPEG.
            # Such responses are never counted as eye evidence.
            meta = json.loads(r.getheader('X-Eye-Observation','null'))
            result['identified'] = bool(meta and meta.get('sourceId') and r.status==200
                                        and body.startswith(b'\xff\xd8'))
            if result['identified']:
                result['pixelDigest'] = digest(body)
                result['digestMatched'] = result['pixelDigest']==meta.get('pixelSha256')
                if result['digestMatched']:
                    result.update({k:meta.get(k) for k in ('sourceId','sourceDigest','bodyClock',
                        'capturedAt','renderedAt','receivedAt','materialPending','ageSeconds',
                        'retained','acceptedAt','freshness','sameBodyPose','recovered',
                        'sourceCurrent','physicalEpoch','quiltSequence','shopSequence')})
        return result
    except (OSError, ValueError, http.client.HTTPException) as e:
        return dict(error=type(e).__name__)
    finally:
        conn.close()


def sample(args, token, stop, rows):
    with contextlib.closing(readonly(args.data)) as db:
        while not stop.is_set():
            start = clock()
            row = dict(at=time.time())
            try:
                row['physical'] = checkpoint(db)
            except sqlite3.Error as e:
                row['physicalError'] = type(e).__name__
            for name, path in [('state','state'),('eye','camera.jpg?lens=eyes'),('android','screen.png')]:
                row[name] = read(args.port, token, path)
            rows.append(row)
            stop.wait(max(0, args.interval-(clock()-start)))


def summary(rows):
    if len(rows)<2:
        return dict(samples=len(rows))
    elapsed = rows[-1]['at']-rows[0]['at']
    out = dict(samples=len(rows), seconds=round(elapsed,3),
               pendingSamples=sum(s['state'].get('pending') is True for s in rows))
    for name in ('state','eye','android'):
        out[name+'HttpMsMedian'] = median(r[name].get('ms') for r in rows if r[name].get('status')==200)
    # Count distinct changes after the first observed baseline. Polls can miss
    # intermediate states. Quoting a lower bound avoids interpolating physics.
    for label, field, key in [('body','physical','wardrobeClock'),('motion','physical','motionClock'),
                              ('wardrobe','physical','wardrobe'),('eyeSource','eye','sourceId'),
                              ('tactile','state','tactileAt'),('eyeRender','eye','renderedAt'),('android','android','capturedAt')]:
        values = {r.get(field,{}).get(key) for r in rows}-{None}
        out[label+'Changes'] = len(values)-1 if values else None
        out[label+'HzLowerBound'] = round((len(values)-1)/elapsed,4) if values and elapsed>0 else None
    for label, field, key in [('fit','state','fitSamples'),('quilt','physical','quiltSteps')]:
        counts = [r.get(field,{}).get(key) for r in rows]
        continuous = all(type(v) is int for v in counts) and counts==sorted(counts)
        out[label+'Delta'] = counts[-1]-counts[0] if continuous else None
        out[label+'Hz'] = round(out[label+'Delta']/elapsed,4) if continuous and elapsed>0 else None
    out['androidAgeMsMedian'] = median(r['android'].get('ageMs') for r in rows)
    for label,field,start,end in [('tactileDelivery','state','tactileCapturedAt','tactileAt'),
                                   ('eyeRenderToReceipt','eye','renderedAt','receivedAt'),
                                   ('eyeCaptureToReceipt','eye','capturedAt','receivedAt')]:
        pairs={(r[field].get(start),r[field].get(end)) for r in rows}
        out[label+'MsMedian'] = median((b-a)*1000 for a,b in pairs if a and b and b>=a)
    out['eyeDigestFailures'] = sum(r['eye'].get('digestMatched') is False for r in rows)
    out['eyeVerifiedSamples'] = sum(r['eye'].get('digestMatched') is True for r in rows)
    out['eyeRetainedSamples'] = sum(r['eye'].get('retained') is True for r in rows)
    out['eyeSourceAgeSecondsMedian'] = median(r['eye'].get('ageSeconds') for r in rows)
    return out


def windows(rows):
    # Use observed activity and compute phase. Do not label pending work
    # as executed walking or infer manipulation from a renderer request.
    def scope(r):
        return tuple(r['state'].get(k) for k in ('action','phase','pending'))
    for (action,phase,pending), group in groupby(rows,scope):
        samples=list(group)
        yield dict(action=action,phase=phase,pending=pending,start=samples[0]['at'],
                   end=samples[-1]['at'],summary=summary(samples))


# Keep all timing in the page, including the control event and the displayed
# image's load event. Pair decoded blobs with their own HTTP response headers.
HOOK = r"""
(()=>{
let display;
const stats=window.__ownerProbe={frames:[],clicks:[],reads:[],drags:[]};
const blob=Response.prototype.blob,create=URL.createObjectURL,urls=new Map(),metadata=new WeakMap();
Response.prototype.blob=async function(){
 const b=await blob.call(this);
 const value=this.headers.get('X-Accepted-Presentation');
 if(value&&this.url.endsWith('/api/observer')){
  const m=JSON.parse(value),s=m?.captureSource;
  const pose=JSON.parse(this.headers.get('X-Observer-Pose')||'null');
  metadata.set(b,{display:s?.display,matched:JSON.stringify(this.requested)===JSON.stringify(pose),pose,
    sourceId:s?.id,clock:s?.clock,acceptedAt:s?.capturedAt,materialPending:m?.materialPending});
 }
 return b;
};
URL.createObjectURL=function(b){
 const url=create.call(URL,b);if(metadata.has(b))urls.set(url,metadata.get(b));return url;
};
document.addEventListener('load',e=>{
 const img=e.target,m=urls.get(img.src);
 if(img.id!=='observer'||!m||img.hidden||!img.naturalWidth)return;
 display=m.display;delete m.display;
 stats.frames.push({...m,ms:performance.now(),at:Date.now()/1000});urls.delete(img.src);
},true);
document.addEventListener('pointermove',e=>{
 if(e.buttons===1)stats.drags.push(performance.now());
},true);
const original=window.fetch;
window.fetch=async function(path,opts){
 if(path==='/api/observer'){
  const c=JSON.parse(opts.body),r=await original(path,opts);
  r.requested=[c.yaw,c.pitch,c.zoom,c.aspect];return r;
 }
 if(!String(path).startsWith('/api/view-capture'))return original(path,opts);
 const post=opts?.method==='POST',t=performance.now();
 const log=post?{spec:JSON.parse(opts.body),shown:stats.frames.at(-1)?.sourceId,ms:t}:{id:path.split('/').pop()};
 if(post&&display)log.displayMatched=Object.keys(display).every(k=>JSON.stringify(log.spec[k])===JSON.stringify(display[k]));
 (post?stats.clicks:stats.reads).push(log);
 const r=await original(path,opts);
 log.status=r.status;log.latencyMs=performance.now()-t;
 return r;
};
})();
"""


class Chrome:
    """Isolated Chromium debugging pipe. No token in argv or listening debug port."""
    def __init__(self, path, profile, intercept):
        self.intercept = intercept
        self.serial = 0
        self.pending = b''
        self.process = subprocess.Popen(['/bin/sh','-c','exec "$@" 3<&0 4>&1 </dev/null >/dev/null',
            'room-probe',str(path),'--headless=new','--no-first-run','--disable-extensions',
            '--disable-background-networking','--disable-sync','--window-size=900,780',
            '--remote-debugging-pipe','--user-data-dir='+str(profile),'about:blank'],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        self.session = None

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()

    def send(self, method, **params):
        self.serial += 1
        doc = dict(method=method, params=params, id=self.serial)
        if self.session:
            doc['sessionId'] = self.session
        self.process.stdin.write(json.dumps(doc).encode()+b'\0')
        self.process.stdin.flush()
        return self.serial

    def call(self, method, **params):
        serial = self.send(method, **params)
        deadline = clock()+12
        while True:
            if b'\0' not in self.pending:
                if not select.select([self.process.stdout],[],[],max(0,deadline-clock()))[0]:
                    raise TimeoutError(method)
                part = os.read(self.process.stdout.fileno(),65536)
                if not part:
                    raise RuntimeError('Chrome pipe closed')
                self.pending += part
                continue
            msg, _, self.pending = self.pending.partition(b'\0')
            event = json.loads(msg)
            if event.get('method')=='Fetch.requestPaused':
                p = event['params']
                status, data = self.intercept(p['request'])
                self.send('Fetch.fulfillRequest',requestId=p['requestId'],responseCode=status,
                          responseHeaders=[dict(name='Content-Type',value='application/json')],
                          body=base64.b64encode(json.dumps(data).encode()).decode())
            if event.get('id')==serial:
                if 'error' in event:
                    raise RuntimeError('Chrome command failed: '+method)
                return event['result']

    def evaluate(self, expression):
        result = self.call('Runtime.evaluate',expression=expression,returnByValue=True)
        if 'exceptionDetails' in result:
            raise RuntimeError('Owner page probe failed')
        return result['result'].get('value')

    def until(self, expression, seconds):
        end = clock()+seconds
        while clock()<end:
            result = self.evaluate(expression)
            if result:
                return result
            time.sleep(.05)
        return None

    def start(self, url, token):
        tab = self.call('Target.createTarget',url='about:blank')
        self.session = self.call('Target.attachToTarget',targetId=tab['targetId'],flatten=True)['sessionId']
        self.call('Page.enable')
        self.call('Page.addScriptToEvaluateOnNewDocument',source=HOOK)
        if self.intercept:
            self.call('Fetch.enable',patterns=[dict(urlPattern=url+'api/view-capture*')])
        self.call('Page.navigate',url=url+'#owner='+token)

    def drag(self, delta, timeout):
        # Only dispatch when the actual observer image is the pointer target.
        xy = self.evaluate("""(()=>{
          const img=document.querySelector('#observer'), b=img.getBoundingClientRect();
          const x=b.x+b.width/2,y=b.y+b.height/2;
          return document.elementFromPoint(x,y)===img?[x,y]:null;
        })()""")
        if not xy:
            return dict(error='observer not visible')
        x,y=xy
        before = self.evaluate('window.__ownerProbe.frames.at(-1).pose[0]')
        for event,dx in [('mousePressed',0),('mouseMoved',delta),('mouseReleased',delta)]:
            self.call('Input.dispatchMouseEvent',type=event,x=x+dx,y=y,button='left',
                      buttons=int(event!='mouseReleased'),clickCount=1)
        # Match delivered pose to the actual outbound control, never just a
        # successful HTTP request, or an older frame received during the drag.
        hit = self.until(f"""(()=>{{
          const p=window.__ownerProbe,t=p.drags.at(-1);
          return p.frames.find(f=>f.ms>=t&&f.pose&&f.pose[0]!=={before}&&f.matched&&f.sourceId);
        }})()""",timeout)
        if not hit:
            return dict(error='no matching decoded pose')
        hit['controlToImageMs'] = round(hit['ms']-self.evaluate('window.__ownerProbe.drags.at(-1)'),2)
        return hit


def isolated_requests(db, archive):
    """Route only shutter requests to production queue code. No service workers."""
    import view_capture
    view_capture.init(archive)
    archive.commit()

    def intercept(req):
        try:
            with archive:
                if req['method']=='POST':
                    spec=json.loads(req['postData'])
                    source=db.execute('SELECT id,receipt FROM owner_capture_sources WHERE id=?',
                                      (spec.get('sourceId'),)).fetchone()
                    if source:
                        archive.execute('INSERT OR IGNORE INTO owner_capture_sources VALUES(?,?)',source)
                    return 200,view_capture.request(archive,spec,retained_required=True)
                receipt=view_capture.status(archive,req['url'].split('/')[-1])
                return (200,receipt) if receipt else (404,{})
        except ValueError:
            return 400,{}
    return intercept


def verify(db, clicks, reads):
    recovered={r['id'] for r in reads if r.get('status')==200}
    results=[]
    for click in clicks:
        spec=click['spec']
        uid=spec['id']
        row=db.execute('SELECT request,status,created FROM owner_view_captures WHERE id=?',(uid,)).fetchone()
        stored=json.loads(row[0]) if row else {}
        result=dict(id=uid,sourceId=spec.get('sourceId'),clock=spec.get('sourceClock'),
                    requestedAt=spec.get('requestedAt'),admittedAt=row[2] if row else None,
                    status=row[1] if row else None,ackMs=click.get('latencyMs'),
                    observedAfterReload=uid in recovered,displayMatched=click.get('displayMatched'),
                    sourceMatched=bool(click.get('shown') and spec.get('sourceId')==click['shown']),
                    persistedExactly=bool(row and stored==spec))
        results.append(result)
    return results


def exercise(browser, args, token, db):
    browser.start(f'http://127.0.0.1:{args.port}/', token)
    ready='window.__ownerProbe?.frames.some(f=>f.sourceId&&f.matched)'
    begin=clock()
    if not browser.until(ready,args.timeout):
        time.sleep(max(0,begin+args.seconds-clock()))
        return dict(error='no decoded source-bearing observer frame',ownerFrames=0)
    first=browser.evaluate('window.__ownerProbe.frames.find(f=>f.sourceId&&f.matched)')
    controls=[]
    for delta in (42,-75,49):
        controls.append(browser.drag(delta,args.timeout))
    if args.captures and 'error' not in controls[-1]:
        browser.evaluate(f"""(()=>{{
            const b=document.getElementById('view-capture');
            if(!b||b.disabled||!b.getClientRects().length)return false;
            for(let i=0;i<{args.captures};i++)b.click();
            return true;
        }})()""")
        browser.until(f'window.__ownerProbe.clicks.filter(x=>x.status).length>={args.captures}',args.timeout)
    prior=browser.evaluate('window.__ownerProbe')
    origin=browser.evaluate('performance.timeOrigin')
    browser.call('Page.reload',ignoreCache=True)
    back=browser.until(f'performance.timeOrigin!=={origin}&&'+ready,args.timeout)
    if back:
        controls.append(browser.drag(-48,args.timeout))
    until=begin+args.seconds
    while clock()<until:
        # Also handle isolated Fetch events while the actual UI polls receipts.
        browser.evaluate('1')
        time.sleep(.05)
    after=browser.evaluate(f'performance.timeOrigin!=={origin}&&window.__ownerProbe') or dict(frames=[],reads=[])
    elapsed=clock()-begin
    clicks=prior['clicks']
    frames=prior['frames']+after['frames']
    receipts=verify(db,clicks,after['reads'])
    return dict(firstMs=round(first['ms'],2),reconnected=bool(back),
                reconnectMs=round(after['frames'][0]['ms'],2) if back else None,
                elapsedSeconds=round(elapsed,3),ownerFrames=len(frames),
                deliveryHz=round(len(frames)/elapsed,4),
                sourceCount=len({f['sourceId'] for f in frames if f.get('sourceId')}),
                clockCount=len({f['clock'] for f in frames if f.get('clock') is not None}),
                first=first,last=frames[-1],controls=controls,
                controlToImageMsMedian=median(c.get('controlToImageMs') for c in controls),
                captures=receipts,distinctIds=len({r['id'] for r in receipts}))


def run(args):
    token=(args.data/'owner.token').read_text().strip()
    chrome=os.getenv('CHROME') or ('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
            if sys.platform=='darwin' else shutil.which('chromium') or shutil.which('google-chrome'))
    if not chrome or not Path(chrome).is_file():
        raise RuntimeError('Provide CHROME pointing to Chrome or Chromium')
    with tempfile.TemporaryDirectory() as tmp,contextlib.closing(readonly(args.data)) as db, \
            contextlib.closing(sqlite3.connect(Path(tmp)/'probe.sqlite')) as archive:
        if args.live_captures:
            import auto_media_pipeline
            if auto_media_pipeline.settings(db)['enabled']:
                raise RuntimeError('Automatic media enabled. Use the default isolated shutter queue.')
            intercept=None
        else:
            intercept=isolated_requests(db,archive)
        rows=[]
        stop=threading.Event()
        thread=threading.Thread(target=sample,args=(args,token,stop,rows))
        with contextlib.closing(Chrome(chrome,Path(tmp)/'profile',intercept)) as browser:
            version=browser.call('Browser.getVersion')['product']
            thread.start()
            try:
                owner=exercise(browser,args,token,db if args.live_captures else archive)
            finally:
                stop.set()
                thread.join()
        return dict(chrome=version,shutter='live' if args.live_captures else 'isolated SQLite admission',
                    requested=args.captures,owner=owner,summary=summary(rows),
                    windows=list(windows(rows)),samples=rows)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=Path.home()/'.local/share/biome-room/data')
    parser.add_argument('--port',type=int,default=18765)
    parser.add_argument('--seconds',type=float,default=15,help='minimum observation window')
    parser.add_argument('--timeout',type=float,default=12,help='seconds per browser action')
    parser.add_argument('--interval',type=float,default=1,help='seconds between sensor polls')
    parser.add_argument('--captures',type=int,default=3)
    parser.add_argument('--live-captures',action='store_true',help='create permanent gallery jobs instead of isolated queue')
    parser.add_argument('--checkpoints-only',action='store_true',help='only inspect the local durable state, without a browser')
    args=parser.parse_args()
    if args.checkpoints_only and args.live_captures:
        parser.error('A read-only checkpoint run cannot create live captures')
    if args.captures<0 or min(args.seconds,args.interval,args.timeout)<=0:
        parser.error('Positive durations and nonnegative burst size required')
    result=durable_window(args.data,args.seconds,args.interval) if args.checkpoints_only else run(args)
    print(json.dumps(result,separators=(',',':')))
