"""One private immutable source mount for independently bound owner shutters."""
import contextlib
import hmac
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import studio
import capture_refinement
import capture_proof
from video_transform import RawFeed

PAGE=studio.PAGE.replace(
    b"{retainStill:job.stillRefinementDeadline",b"{warmOwner:true,retainStill:job.stillRefinementDeadline").replace(
    b" for(let i=0;i<(job.rawEnd??job.frames);i++){\n  while((await api('/capacity')).status===202)await new Promise(r=>setTimeout(r,500));\n  await api('/frame/'+i,{method:'POST',body:await scene.frame(i)});\n }",
    b""" await scene.warm();
 await api('/warm-ready',{method:'POST'});
 for(;;){
   const r=await api('/warm-next');
   if(r.status===204)continue;
   const task=await r.json();
   await api('/warm-frame/'+task.token,{method:'POST',body:await scene.ownerFrame(task.plan)});
 }""")

class WarmFeed(RawFeed):
    def authenticated(self):
        s=self.server
        return self.headers.get('Host')=='127.0.0.1:'+str(s.server_port) and hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+s.key)
    def do_GET(self):
        s=self.server
        if self.path=='/':
            if self.headers.get('Host')!='127.0.0.1:'+str(s.server_port):return self.reply(403)
            return self.reply(200,PAGE,'text/html')
        if self.path=='/warm-next':
            if not self.authenticated():return self.reply(403)
            with s.warm_condition:
                s.warm_condition.wait_for(lambda:s.warm_task is not None or s.warm_closed,timeout=25)
                task=s.warm_task
                if task is None:
                    with contextlib.suppress(BrokenPipeError,ConnectionResetError):return self.reply(204)
                    return
                if s.warm_delivered:return self.reply(409)
                s.warm_delivered=True
            return self.reply(200,json.dumps(task,allow_nan=False).encode(),'application/json')
        return super().do_GET()
    def do_POST(self):
        s=self.server
        if self.path=='/warm-ready':
            if not self.authenticated():return self.reply(403)
            s.ready.set();return self.reply(204)
        if self.path.startswith('/warm-frame/'):
            if not self.authenticated():return self.reply(403)
            with s.warm_condition:
                task=s.warm_task
                if task is None or not s.warm_delivered or self.path!='/warm-frame/'+task['token']:
                    return self.reply(409)
            # The existing verified one-pass receiver checks bound exposure
            # proof and writes the raw/ray packet before advancing its index.
            self.path='/frame/0'
            super().do_POST()
            with s.warm_condition:
                s.warm_task=None;s.warm_condition.notify_all()
            return
        return super().do_POST()

class WarmOwnerRenderer:
    def __init__(self,data,stop):
        self.data=Path(data);self.stop=stop;self.stack=None;self.source=None;self.document=None
    def close(self):
        if self.stack is not None:
            if getattr(self,'server',None):
                with self.server.warm_condition:
                    self.server.warm_closed=True;self.server.warm_condition.notify_all()
            self.stack.close()
        self.stack=None;self.source=None;self.server=None;self.document=None
    def __enter__(self):return self
    def __exit__(self,*args):self.close()
    def mount(self,source,deadline):
        if self.source==source and self.stack is not None and self.browser.poll() is None and not self.server.failed.is_set():return False
        self.close()
        # Read canonical source, not a camera-specific overlay. The hash
        # and bytes are independently verified again in captureReplay.
        begin=time.monotonic()
        raw,materialized_digest,doc=capture_refinement.materialized_source(self.data,source)
        if not source.get('wardrobeReference') and len(raw)!=source['bytes']:raise ValueError('Warm source size differs')
        key,camera,state=capture_refinement._validate(doc)
        if key!=source['id'] or state['clock']!=source['clock'] or doc['capturedAt']!=source['capturedAt']:
            raise ValueError('Warm source identity differs')
        ref=dict(frame=0,sourceFrame=0,digest=materialized_digest,bytes=len(raw),**{k:source[k] for k in ('clock','capturedAt','portraitDigest','roomRevision')},camera=camera)
        plan=dict(kind='photo',variant='view-capture',frames=1,fps=24,lens=camera['lens'],width=720,height=1280,
                  state=state,portraitDigest=source['portraitDigest'],models=[],rawReplay=True,rawStart=0,rawEnd=1,
                  traceIndices=[0],capturePhysical=dict(version=1,status='queued',requestId=key,created=source['capturedAt'],frames=[ref],indices=[0]))
        self.stack=contextlib.ExitStack()
        try:
            folder=Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix='room-warm-owner-')))
            models=studio.capture_models(self.data/'models',plan['portraitDigest'])
            s=self.server=self.stack.enter_context(studio.feed(folder,plan,models,handler=WarmFeed,data=self.data))
            s.warm_condition=threading.Condition();s.warm_task=None;s.warm_delivered=False;s.warm_closed=False
            profile=self.stack.enter_context(tempfile.TemporaryDirectory(dir=folder,ignore_cleanup_errors=True))
            log=self.stack.enter_context((folder/'warm.log').open('ab'))
            chrome=studio.command('chromium',[os.getenv('CHROME'),studio.CHROME,shutil.which('google-chrome')])
            cmd=[chrome,'--headless=new','--enable-logging=stderr','--no-first-run','--disable-extensions','--no-default-browser-check','--disable-sync','--disable-background-networking','--disable-background-timer-throttling','--disable-renderer-backgrounding','--enable-unsafe-swiftshader','--user-data-dir='+profile,f'http://127.0.0.1:{s.server_port}/#{s.key}']
            self.browser=self.stack.enter_context(studio.child(cmd,log))
            while not s.ready.wait(.1):
                if self.stop.is_set() or time.time()>=deadline or s.failed.is_set() or self.browser.poll() is not None:raise RuntimeError('Warm owner mount unavailable')
            self.source=source;self.document=doc;self.mount_seconds=time.monotonic()-begin
            return True
        except Exception:
            self.close();raise
    def expose(self,source,plan,folder,stopped):
        self.mount(source,plan['stillRefinementDeadline'])
        if stopped():raise RuntimeError('Warm owner exposure stopped')
        s=self.server
        replay=dict(plan,rawReplay=True,rawStart=0,rawEnd=1,controlData='union-v1',
                    traceIndices=[0],preserveOwnerRaster=True,retainOwnerRay=True,ownerSourceDigest=source['digest'])
        with s.warm_condition:
            if s.warm_task is not None:raise RuntimeError('Warm owner exposure already active')
            s.folder=folder;s.plan=replay;s.index=0;s.failed.clear()
            s.physical_frames=capture_proof.schedule(replay)
            # Canonical archive alone was authorized for browser mount; no
            # additional source or model becomes accessible between shots.
            s.warm_delivered=False
            s.warm_task=dict(token=plan['capturePhysical']['requestId'],plan=replay)
            s.warm_condition.notify_all()
        try:
            with s.warm_condition:
                while s.warm_task is not None:
                    if stopped() or s.failed.is_set() or self.browser.poll() is not None:raise RuntimeError('Warm owner exposure unavailable')
                    s.warm_condition.wait(.1)
            if s.index!=1 or s.failed.is_set():raise RuntimeError('Warm owner exposure rejected')
        except Exception:self.close();raise
