"""Exercise real browser capture and restore without a private enrolled asset.

The stand-in has a skeleton, no enrolled cloth. A successful readback must
still fail refinement, without authorizing any ray geometry.
"""
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

import capture_refinement
import studio


PROBE=studio.PAGE.split(b'try{',1)[0]+b"""
const report={};
try{
 const T=await import('three');
 const {buildBody}=await import('/body.js');
 const {buildBedroom}=await import('/bedroom.js');
 const {freezeScene,storeScene}=await import('/capture_scene.js');
 const {verificationFields,capturePhysical}=await import('/host_checkpoint.js');
 const {createStudio}=await import('/film.js');
 const job=await (await api('/job')).json(),state=job.state;
 const scene=new T.Scene(),room=buildBedroom(scene,{shadowMap:{},domElement:{dataset:{}}},{inventory:false});
 const body=buildBody(scene),cam=new T.PerspectiveCamera(83,9/16,.012,35);
 body.eyes.add(new T.PerspectiveCamera(79,1,.045,40));
 body.phone.add(cam);cam.position.set(-.023,.057,-.008);
 await body.updateAsync(state,state.clock);
 await room.updateAsync(state,state.clock,body.fabricBody,false,()=>{});
 scene.updateMatrixWorld(true);
 const source={body,room,state};
 const shot=freezeScene({...source,camera:cam,requestId:state.actionId,lens:job.lens,capturedAt:61,focus:2.});
 // Advance the original *test fixture* before the asynchronous upload.
 state.clock+=1;state.yaw+=.1;
 await body.updateAsync(state,state.clock);
 const read=async()=>JSON.stringify(verificationFields((await capturePhysical(source)).payload));
 const before=await read();
 const receipt=await storeScene(api,shot);
 report.captured=receipt.clock;
 const request=await (await api('/job')).json();
 const studio=await createStudio(request,async path=>(await api(path)).arrayBuffer());
 try{await studio.frame(0);report.published=true}
 catch(error){report.rejection=String(error.message)}
 report.unchanged=before===await read()&&state.clock===24.4;
}catch(error){report.error=String(error.stack||error)}
await api('/result',{method:'POST',body:JSON.stringify(report)});
</script>"""


class Probe(studio.FrameFeed):
    def authenticated(self):
        return (self.headers.get('Authorization')=='Bearer '+self.server.key and
                self.headers.get('Host')=='127.0.0.1:'+str(self.server.server_port))

    def do_PUT(self):
        if not self.authenticated() or self.path!='/api/capture-physical':return self.reply(403)
        s=self.server
        data=self.rfile.read(int(self.headers['Content-Length']))
        with contextlib.closing(sqlite3.connect(':memory:')) as db:
            capture_refinement.init(db)
            state=s.plan['state']
            action=dict(id=state['actionId'],action='photo',target=s.plan['lens'])
            world=types.SimpleNamespace(db=db,lock=threading.Lock(),
                s=dict(roomRevision=state['roomRevision'],activity=action))
            row=capture_refinement.save(world,s.data,data)
            manifest=capture_refinement.manifest(db,action['id'],60.,s.plan)
            s.plan['capturePhysical']=manifest
            s.physical_digests[row['digest']]=row['bytes']
        return self.reply(200,json.dumps(row).encode(),'application/json')

    def do_POST(self):
        if not self.authenticated() or self.path!='/result':return self.reply(403)
        self.server.result=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.reply(204)
        self.server.ready.set()


class Readback(unittest.TestCase):
    @unittest.skipUnless(os.getenv('ROOM_TEST_CAPTURE_BROWSER')=='1','Requires Chromium and Three.js')
    def test_accepted_state_survives_async_upload_then_native_gap_is_reported(self):
        state=dict(x=.24,z=.32,yaw=.1,phoneHeld=True,posture='standing',clock=23.4,outfit='rose',
                   hour=14,lamp=True,room=dict(daylight=0,ceiling=35),objects={},action='photo',
                   progress=1,actionId='1'*32,roomRevision='abc',portraitDigest=None)
        plan=dict(kind='photo',lens='rear',frames=1,fps=24,width=72,height=128,
                  portraitDigest=None,models=[],state=state)
        chrome=studio.command('chromium',[os.getenv('CHROME'),studio.CHROME])
        with tempfile.TemporaryDirectory() as folder,patch.object(studio,'PAGE',PROBE):
            data=Path(folder)
            with studio.feed(data,plan,data/'models',handler=Probe,data=data) as channel:
                cmd=[chrome,'--headless=new','--no-first-run','--disable-gpu','--disable-background-networking',
                     '--user-data-dir='+str(data/'profile'),f'http://127.0.0.1:{channel.server_port}/#'+channel.key]
                with (data/'browser.log').open('wb') as log,studio.child(cmd,log):
                    self.assertTrue(channel.ready.wait(45),'Capture readback did not return')
                    result=channel.result
                self.assertNotIn('error',result)
                self.assertEqual(result['captured'],23.4)
                self.assertTrue(result['unchanged'])
                self.assertNotIn('published',result)
                self.assertIn('Missing private physical boundary',result['rejection'])
                self.assertFalse((data/'0.bin').exists())
