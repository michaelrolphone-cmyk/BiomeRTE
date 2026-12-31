"""Disposable WebGL test of the production independent display and owner page.

The producer uses a stand-in body, no private portrait or solver substitution.
It stops publishing after a finite sequence. HTTP and the two consumer pages
remain live and owner captures are confined to a temporary database.
"""
import argparse
import contextlib
import json
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from PIL import Image
import server
import world
from copy import deepcopy
from browser_page import BUNDLER
from benchmarks import embodied_live

PRODUCER=b"""
import * as T from 'three';
import {buildBody} from './web/body.js';
import {buildBedroom} from './web/bedroom.js';
import {modelNodes,readPose} from './web/observer_scene.js';
import {freezeScene} from './web/capture_scene.js';
const auth={Authorization:'Bearer '+location.hash.slice(1)};
const scene=new T.Scene(),body=buildBody(scene),room=buildBedroom(scene,{shadowMap:{},domElement:{dataset:{}}},{inventory:false});
const eye=new T.PerspectiveCamera(79,9/16,.045,40),phone=new T.PerspectiveCamera(83,9/16,.012,35);
body.eyes.add(eye);body.phone.add(phone);
const channel=new BroadcastChannel('room-display-'+'a'.repeat(32));
window.events=[];
channel.onmessage=({data})=>{if(!data.alive)window.events.push(data)};
window.publish=async (n,state,materialPending)=>{
 await body.updateAsync(state,state.clock);
 await room.updateAsync(state,state.clock,body.fabricBody,false,()=>{});
 scene.updateMatrixWorld(true);
 const camera=c=>({matrix:c.matrixWorld.toArray(),fov:c.fov,near:c.near,far:c.far});
 const poseAt=Date.now()/1000;
 const doc=await freezeScene({body,room,state,camera:phone,requestId:crypto.randomUUID().replaceAll('-',''),
   lens:'phone',capturedAt:poseAt,focus:2.});
 doc.cameraBases={eyes:camera(eye),phone:camera(phone),room:{},follow:{},eyePosition:eye.matrixWorld.toArray().slice(12,15)};
 doc.eyeBoundary={poseAt,recovered:false,materialPending};
 const compressed=await new Response(new Blob([JSON.stringify(doc)]).stream().pipeThrough(new CompressionStream('gzip'))).blob();
 const r=await fetch('/api/capture-source',{method:'PUT',body:compressed,headers:{...auth,'X-Presentation-Session':'b'.repeat(32)}});
 if(!r.ok)throw Error('archive '+r.status+' '+await r.text());
 const captureSource=await r.json();
 channel.postMessage({...readPose(modelNodes(body.root)),state,identity:'probe',publication:n+1,immediate:true,
   acceptedPose:{poseAt,bodyClock:state.clock,materialPending,captureSource}});
 return {id:captureSource.id,clock:state.clock,poseAt,matrix:camera(eye).matrix};
};
"""


def trajectories(room):
    """Replay ordinary simulation-time samples, never seek or move the live resident."""
    state=deepcopy(room.s)
    start=state['time']
    for i in range(4):
        yield 'idle',world.sample(state,start+(i+1)*.25)
    action=world.motion(state,dict(action='walk',target='vanity'),start+1)
    state['activity']=action
    # Sample the interior of a real straight segment, after the turn.
    at=action['start']
    for _,_,_,duration,travel in action['poses']:
        if travel:
            for i in range(4):
                frame=world.sample(state,at+duration*(i+.5)/4)
                assert frame['moving'] and frame['walkSegment']['travel']>0
                yield 'walking',frame
            break
        at+=duration
    else:
        raise AssertionError('Walking trajectory contained no translation')
    yield 'held',world.sample(state,action['start']+action['duration'])


def delivery(rows):
    elapsed=rows[-1]['readAt']-rows[0]['readAt']
    return dict(samples=len(rows),distinctImages=len({r['pixelSha256'] for r in rows}),
                readbackHz=round((len(rows)-1)/elapsed,3) if elapsed else None,
                medianCaptureToReadMs=embodied_live.median(r['captureToReadMs'] for r in rows),
                medianHttpMs=embodied_live.median(r['httpMs'] for r in rows))


def measure():
    js=subprocess.run([str(BUNDLER),'--bundle','--format=esm','--minify'],input=PRODUCER,
                      check=True,cwd=ROOT,stdout=subprocess.PIPE).stdout
    document=b'<script type=module>'+js+b'</script>'
    original=server.Handler.route
    def route(h):
        if h.path=='/fixture':return h.reply(200,document,'text/html')
        return original(h)
    with tempfile.TemporaryDirectory() as tmp,patch.object(server.Handler,'route',route),contextlib.ExitStack() as stack:
        data=Path(tmp)/'data'
        r=server.Resident(data)
        stack.callback(r.world.db.close)
        stack.callback(r.stop.set)
        r.presentation_session='b'*32
        r.presentation_diagnostics.begin(r.presentation_session)
        httpd=server.Server(r,0)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        stack.callback(httpd.server_close)
        stack.callback(httpd.shutdown)
        root=f'http://127.0.0.1:{httpd.server_port}/'
        c=embodied_live.Chrome(os.environ['CHROME'],Path(tmp)/'profile',None)
        stack.callback(c.close)
        def tab(path):
            c.session=None
            target=c.call('Target.createTarget',url='about:blank')
            c.session=c.call('Target.attachToTarget',targetId=target['targetId'],flatten=True)['sessionId']
            c.call('Page.enable')
            c.call('Page.navigate',url=root+path+r.keys['renderer'])
            return c.session
        producer=tab('fixture#')
        assert c.until('!!window.publish',15),'no stand-in producer'
        child=tab('#presentation='+'a'*32+'&resident=1&localPresentationSession='+r.presentation_session+'&render=')
        c.session=producer
        if not c.until("window.events.some(v=>v.ready)",30):
            raise RuntimeError(r.presentation_diagnostics.snapshot())
        rows=[]
        for i,(mode,state) in enumerate(trajectories(r.world)):
            held=mode=='held'
            if held:r.renderer_progress.heartbeat(1,'simulation',time.time())
            state['portraitDigest']=None
            expression=f'publish({i},{json.dumps(state,allow_nan=False)},{json.dumps(held)})'
            result=c.call('Runtime.evaluate',expression=expression,awaitPromise=True,returnByValue=True)
            if 'exceptionDetails' in result:raise RuntimeError(result['exceptionDetails'])
            ref=result['result']['value']
            stop=time.monotonic()+25
            while (getattr(r,'eye_material',None) or {}).get('sourceId')!=ref['id']:
                if time.monotonic()>stop:
                    raise RuntimeError([r.presentation_diagnostics.snapshot(),c.evaluate('window.events.slice(-3)')])
                time.sleep(.02)
            meta=r.eye_material
            assert meta['camera']['matrix']==ref['matrix'] and meta['bodyClock']==ref['clock']
            reply=embodied_live.read(httpd.server_port,r.keys['owner'],'camera.jpg?lens=eyes')
            assert reply['digestMatched'] and reply['sourceId']==ref['id']
            assert reply['pixelDigest']==meta['pixelSha256'] and meta['bodyClock']==state['clock']
            assert reply['retained']==held,reply
            row={key:meta[key] for key in ('sourceId','sourceDigest','bodyClock','acceptedAt','renderedAt','receivedAt','pixelSha256')}
            rows.append(dict(row,mode=mode,readAt=reply['at'],httpMs=reply['ms'],
                       captureToReadMs=round((reply['at']-ref['poseAt'])*1000,2),
                       retained=reply['retained'],cameraMatched=True))
            assert not r.viewers and not r.observer
        assert len(set(x['sourceId'] for x in rows))==len(rows)
        groups={name:delivery([x for x in rows if x['mode']==name]) for name in ('idle','walking','held')}
        assert groups['walking']['distinctImages']==4
        c.session=child
        args=argparse.Namespace(port=httpd.server_port,data=data,seconds=5,captures=3,live_captures=True,timeout=15,interval=.4)
        # With no enrolled portrait the desktop owner would otherwise
        # start its own preview. Exercise the standard mobile observer UI.
        mobile="Object.defineProperty(navigator,'userAgentData',{value:{mobile:true}});"
        with r.renderer_progress.request(),patch.object(embodied_live,'HOOK',mobile+embodied_live.HOOK):
            report=embodied_live.run(args)
        if not report['owner'].get('reconnected'):
            raise RuntimeError([report['owner'],r.presentation_diagnostics.snapshot()])
        ui=report['owner']
        assert ui['distinctIds']==3 and ui['sourceCount']==1 and ui['clockCount']==1,ui
        assert len(ui['controls'])==4 and all(x.get('matched') for x in ui['controls']),ui
        assert all(x.get('sourceId')==rows[-1]['sourceId'] and x['observedAfterReload']
                   and x['persistedExactly'] and x['displayMatched'] for x in ui['captures']),ui
        assert all(s['eye'].get('retained') and s['eye']['sourceId']==rows[-1]['sourceId']
                   and s['eye']['digestMatched'] for s in report['samples'])
        report['eyes']=rows
        report['delivery']=groups
        report['scope']='Disposable stand-in trajectory replay. Sequential HTTP eye readbacks. Owner burst while publication held. No enrolled solver rate.'
        report['samples']=[report['samples'][0],report['samples'][-1]]
        assert r.eye_material['receivedAt']==rows[-1]['receivedAt']
        assert not getattr(r.world,'articulation_observation',None)
        assert not r.world.s.get('fabricHold') and not r.world.s['activity']
        # Lose the entire presentation process and volatile eye cache while
        # the producer is silent. Only the immutable archive can repopulate it.
        def rgb(data):
            with Image.open(io.BytesIO(data)) as im:
                assert im.mode=='RGB' and im.size==(360,640)
                return im.tobytes()
        before=rgb(r.eye)
        c.session=child
        c.call('Page.navigate',url='about:blank')
        with r.world.lock:
            r.eye,r.eye_material,r.eye_at,r.eye_revision=None,None,0,None
            r.presentation_session='c'*32
            r.presentation_diagnostics.begin(r.presentation_session)
        with r.renderer_progress.request():
            start=time.monotonic()
            tab('#presentation='+'d'*32+'&resident=1&localPresentationSession='+r.presentation_session+'&render=')
            while not r.eye:
                detail=r.presentation_diagnostics.snapshot()
                if time.monotonic()-start>25 or 'cold-source-unavailable' in detail.get('child',{}):
                    raise RuntimeError(detail)
                time.sleep(.02)
            reply=embodied_live.read(httpd.server_port,r.keys['owner'],'camera.jpg?lens=eyes')
            assert reply['retained'] and reply['digestMatched'] and reply['sourceId']==rows[-1]['sourceId']
            assert reply['sourceDigest']==rows[-1]['sourceDigest'] and reply['acceptedAt']==rows[-1]['acceptedAt']
            assert r.eye_material['camera']['matrix']==ref['matrix']
            assert not getattr(r.world,'articulation_observation',None)
            elapsedMs=round((time.monotonic()-start)*1000,2)
            # Shader warmup and JPEG rounding can vary across contexts.
            # Record decoded differences separately from exact identity.
            after=rgb(r.eye)
            delta=[abs(x-y) for x,y in zip(before,after)]
            report['coldRecovery']=dict(elapsedMs=elapsedMs,meanChannelDelta=sum(delta)/len(delta),
                maxChannelDelta=max(delta),
                originalSource=True,cameraMatched=True,receivedAt=reply['receivedAt'],
                originalAcceptedAt=reply['acceptedAt'],retained=reply['retained'],pixelDigest=reply['pixelDigest'])
        return report


if __name__=='__main__':
    print(json.dumps(measure(),indent=2))
