"""Run on the durable Room source side with its enrolled, verified Mac assets.

One private read transaction freezes the original wardrobe and trajectory.
There is no connection to the live numerical session or renderer grant.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlparse

import world
import performance
import wardrobe_checkpoint
from textile_cpu_local import CATALOG
from textile_cpu_install import stage
from textile_session_service import TextileSessions

ROOT = Path(__file__).resolve().parents[1]


def freeze(data, count):
    with sqlite3.connect((data/'room.sqlite').resolve().as_uri()+'?mode=ro', uri=True) as db:
        db.execute('BEGIN')
        s = json.loads(db.execute('SELECT data FROM state WHERE id=1').fetchone()[0])
        marker = json.loads(db.execute('SELECT marker FROM wardrobe_physical_checkpoint WHERE id=1').fetchone()[0])
        digest = marker['identity']['portraitDigest']
        saved = wardrobe_checkpoint.read(SimpleNamespace(s=s, db=db), digest)
    if not saved:
        raise RuntimeError('No verified current wardrobe checkpoint')
    for folder in [data/'models'/'releases'/digest, data/'models']:
        model = folder/'portrait.gz'
        if model.is_file() and model.with_suffix('.sha256').read_text().strip()==digest and hashlib.sha256(model.read_bytes()).hexdigest()==digest:
            break
    else:
        raise RuntimeError('No matching enrolled portrait')
    a = s.get('activity')
    t = saved['frameElapsed']
    if a and (t is None or not a.get('physicalOrigin')):
        raise RuntimeError('A retained action trajectory is required')
    states = []
    for i in range(count+1):
        elapsed = t+i/45 if a else None
        if a and elapsed>a['duration']:
            break
        state = world.sample(s, a['start']+elapsed if a else s['time']+i/45)
        state['wardrobeItems'] = performance.wardrobe_items(state['outfit'])
        state.update(clock=saved['frameClock']+i/45, physicalElapsed=elapsed, physicalEpoch=s['physicalEpoch'],
                     roomRevision=s['roomRevision'], actionId=a['id'] if a else '', physicalRecoveryReconstructed=i==0)
        if i==0:
            state.update(physicalRecoveryPose=saved['pose'],physicalRecoveryPending=True,
                         physicalRecoveryRestored=True,wardrobeCheckpointDigest=saved['sha256'])
        states.append(state)
    if len(states)<2:
        raise RuntimeError('No additional actual interval')
    return saved, states, model


def measure(data, bundle, saved, states, model, policy):
    manager = TextileSessions(data, ROOT)
    if not manager._cpu_enabled():
        raise RuntimeError('Isolated native catalog required')
    prefix = '/'+secrets.token_hex(24)+'/'
    done = threading.Event()
    result = {}
    states = [dict(s, physicalLOD=policy) for s in states]
    html = ('<!doctype html><script type="importmap">{"imports":{"three":"./three/build/three.module.js",'
            '"three/addons/":"./three/examples/jsm/"}}</script>'
            """<script type="module">import('./entry').catch(e=>fetch('done',{method:'POST',
                body:JSON.stringify({error:String(e)})}));</script>""")
    class Handler(BaseHTTPRequestHandler):
        def reply(self, content, mime='application/json'):
            if not isinstance(content, bytes):
                content = json.dumps(content, allow_nan=False).encode()
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        def do_GET(self):
            path = urlparse(self.path).path
            if not path.startswith(prefix):
                return self.send_error(404)
            name = path[len(prefix):]
            if name=='':
                return self.reply(html.encode(), 'text/html')
            if name=='entry':
                return self.reply(bundle.read_bytes(), 'text/javascript')
            if name=='pack':
                return self.reply(model.read_bytes(), 'application/octet-stream')
            if name=='states':
                return self.reply(states)
            if name=='checkpoint':
                return self.reply(saved['blob'].encode())
            if name.startswith('three/') and name.endswith('.js'):
                p=(ROOT/'node_modules'/name).resolve()
                if p.is_relative_to((ROOT/'node_modules/three').resolve()) and p.is_file():
                    return self.reply(p.read_bytes(), 'text/javascript')
            self.send_error(404)
        def do_POST(self):
            if self.path not in [prefix+x for x in ('physical','progress','done')]:
                return self.send_error(404)
            packet = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if self.path==prefix+'physical':
                def valid(q):
                    owner = q.get('owner', {})
                    return all(owner.get(k)==states[0][k] for k in ('roomRevision','physicalEpoch','actionId'))
                return self.reply(manager.physical.call(packet, valid))
            self.reply({})
            if self.path==prefix+'progress':
                print(json.dumps(dict(policy=policy, interval=packet)), flush=True)
            else:
                result.update(packet)
                done.set()
        def log_message(self, *args):
            pass
    with tempfile.TemporaryDirectory() as profile, ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        t = threading.Thread(target=server.serve_forever,daemon=True)
        t.start()
        chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
        proc = subprocess.Popen([chrome,'--headless=new','--no-first-run','--disable-background-timer-throttling',
            '--disable-renderer-backgrounding','--user-data-dir='+profile,f'http://127.0.0.1:{server.server_port}'+prefix],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic()+1200*len(states)
            while not done.wait(2):
                if time.monotonic()>deadline:
                    raise TimeoutError('Missing browser receipt')
                if proc.poll() is not None:
                    raise RuntimeError('Chrome exited before receipt')
        finally:
            proc.terminate()
            manager.close()
            server.shutdown()
            proc.wait(timeout=30)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--count', type=int, default=4)
    parser.add_argument('--spacing', nargs='+', type=float, default=[.06,.035,.018,0])
    parser.add_argument('--continue-on-rejection', action='store_true',
                        help='Proceed to other policies after a failed numerical start')
    args = parser.parse_args()
    if args.count<2 or any(not (0<=s<float('inf')) for s in args.spacing):
        parser.error('Use two or more intervals and finite nonnegative spacing')
    saved, states, model = freeze(args.data,args.count)
    old = json.loads((args.data/CATALOG/'release.json').read_text())
    os.environ['TEXTILE_NATIVE_HOST_PROFILE']='1'
    with tempfile.TemporaryDirectory() as directory:
        folder=Path(directory)
        bundle=folder/'browser.mjs'
        stage(ROOT,folder/CATALOG,old['memory_bytes'],old['checkpoint_frames'])
        subprocess.run(['node_modules/.bin/esbuild','benchmarks/attention-wardrobe.mjs','--bundle',
            '--format=esm','--external:three','--external:three/*','--outfile='+str(bundle)],cwd=ROOT,check=True)
        for spacing in args.spacing:
            policy = dict(mode='adaptive',spacingM=spacing) if spacing else dict(mode='full')
            print(json.dumps(dict(startingPolicy=policy,availableIntervals=len(states)-1)), flush=True)
            row = measure(folder,bundle,saved,states,model,policy)
            print(json.dumps(dict(checkpoint=saved['sha256'],policy=policy,**row)),flush=True)
            if row.get('error'):
                raise RuntimeError(row['error'])
            if not args.continue_on_rejection and not all(r['accepted'] for r in row['rows']):
                raise RuntimeError('Unaccepted physical interval. Remaining policies were not run.')


if __name__=='__main__':
    main()
