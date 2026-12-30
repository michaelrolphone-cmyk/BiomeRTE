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
   if(task.mount){
     await scene.remount(task.mount);
     await api('/warm-mounted/'+task.token,{method:'POST'});
   }else{
     if(task.refine)await scene.refineOwner(task.plan.ownerSourceDigest);
     await api('/warm-frame/'+task.token,{method:'POST',body:await scene.ownerFrame(task.plan)});
   }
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
        if self.path.startswith('/physical/'):
            if not self.authenticated():return self.reply(403)
            with s.warm_condition:
                if self.path!='/physical/'+s.warm_digest:return self.reply(404)
                raw=s.warm_raw
            if raw is not None:return self.reply(200,raw,'application/json')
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
        if self.path.startswith('/warm-mounted/'):
            if not self.authenticated():return self.reply(403)
            with s.warm_condition:
                task=s.warm_task
                if not task or not task.get('mount') or not s.warm_delivered or self.path!='/warm-mounted/'+task['token']:
                    return self.reply(409)
                s.warm_task=None;s.warm_condition.notify_all()
            return self.reply(204)
        if self.path.startswith('/warm-frame/'):
            if not self.authenticated():return self.reply(403)
            with s.warm_condition:
                task=s.warm_task
                if task is None or task.get('mount') or not s.warm_delivered or self.path!='/warm-frame/'+task['token']:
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
        self.rejected_digest=None
    def close(self):
        if self.stack is not None:
            if getattr(self,'server',None):
                with self.server.warm_condition:
                    self.server.warm_closed=True;self.server.warm_condition.notify_all()
            self.stack.close()
        self.stack=None;self.source=None;self.server=None;self.document=None;self.refined=False
    def __enter__(self):return self
    def __exit__(self,*args):self.close()
    def mount(self,source,deadline):
        if self.source==source and self.stack is not None and self.browser.poll() is None and not self.server.failed.is_set():return False
        # Read canonical source, not a camera-specific overlay. The hash
        # and bytes are independently verified again in captureReplay.
        begin=time.monotonic()
        raw,materialized_digest,doc=capture_refinement.materialized_source(self.data,source)
        if not source.get('wardrobeReference') and len(raw)!=source['bytes']:raise ValueError('Warm source size differs')
        key,camera,state=capture_refinement._validate(doc)
        if key!=source['id'] or state['clock']!=source['clock'] or doc['capturedAt']!=source['capturedAt']:
            raise ValueError('Warm source identity differs')
        ref=dict(frame=0,sourceFrame=0,digest=materialized_digest,canonicalDigest=source["digest"],bytes=len(raw),**{k:source[k] for k in ('clock','capturedAt','portraitDigest','roomRevision')},camera=camera)
        plan=dict(kind='photo',variant='view-capture',frames=1,fps=24,lens=camera['lens'],width=720,height=1280,
                  state=state,portraitDigest=source['portraitDigest'],models=[],rawReplay=True,rawStart=0,rawEnd=1,
                  traceIndices=[0],capturePhysical=dict(version=1,status='queued',requestId=key,created=source['capturedAt'],frames=[ref],indices=[0]))
        # A compatible release keeps its loaded portrait, room, module graph,
        # native sparse worker and WebGL context. Replay still verifies and
        # restores every dynamic field on a new content digest.
        rig=(source['portraitDigest'],state.get('roomRevision'),state.get('objects') is not None,
             state.get('roomInventoryVersion'),state.get('physicalEpoch'))
        if (self.stack is not None and self.rig==rig and self.browser.poll() is None
                and not self.server.failed.is_set()):
            s=self.server
            try:
                with s.warm_condition:
                    s.warm_raw=raw;s.warm_digest=materialized_digest
                    s.physical_digests={materialized_digest:len(raw)}
                self._dispatch(dict(token=key,mount=plan['capturePhysical']),
                               lambda:self.stop.is_set() or time.time()>=deadline)
                self._mounted(source,doc,begin,'rig')
                return True
            except Exception:
                self.close()
                if self.stop.is_set() or time.time()>=deadline:raise
        self.close()
        self.rig=rig
        self.stack=contextlib.ExitStack()
        try:
            folder=Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix='room-warm-owner-')))
            models=studio.capture_models(self.data/'models',plan['portraitDigest'])
            s=self.server=self.stack.enter_context(studio.feed(folder,plan,models,handler=WarmFeed,data=self.data))
            s.warm_condition=threading.Condition();s.warm_task=None;s.warm_delivered=False;s.warm_closed=False
            s.warm_raw=raw;s.warm_digest=materialized_digest
            profile=self.stack.enter_context(tempfile.TemporaryDirectory(dir=folder,ignore_cleanup_errors=True))
            log=self.stack.enter_context((folder/'warm.log').open('ab'))
            chrome=studio.command('chromium',[os.getenv('CHROME'),studio.CHROME,shutil.which('google-chrome')])
            cmd=[chrome,'--headless=new','--enable-logging=stderr','--no-first-run','--disable-extensions','--no-default-browser-check','--disable-sync','--disable-background-networking','--disable-background-timer-throttling','--disable-renderer-backgrounding','--enable-unsafe-swiftshader','--user-data-dir='+profile,f'http://127.0.0.1:{s.server_port}/#{s.key}']
            self.browser=self.stack.enter_context(studio.child(cmd,log))
            while not s.ready.wait(.1):
                if self.stop.is_set() or time.time()>=deadline or s.failed.is_set() or self.browser.poll() is not None:raise RuntimeError('Warm owner mount unavailable')
            self._mounted(source,doc,begin,'cold')
            return True
        except Exception:
            self.close();raise
    def _mounted(self,source,doc,begin,mode):
        self.source=source
        self.server.warm_raw=None
        self.document=capture_refinement.MountedSource(source,doc)
        self.mount_seconds=time.monotonic()-begin
        self.mount_mode=mode;self.refined=False

    def _dispatch(self,task,stopped):
        s=self.server
        with s.warm_condition:
            if s.warm_task is not None:raise RuntimeError('Warm owner exposure already active')
            s.warm_delivered=False
            s.warm_task=task
            s.warm_condition.notify_all()
            while s.warm_task is not None:
                if stopped() or s.failed.is_set() or self.browser.poll() is not None:
                    raise RuntimeError('Warm owner exposure unavailable')
                s.warm_condition.wait(.05)
        if s.failed.is_set():raise RuntimeError('Warm owner exposure rejected')

    def expose(self,source,plan,folder,stopped):
        self.mount(source,plan['stillRefinementDeadline'])
        if stopped():raise RuntimeError('Warm owner exposure stopped')
        s=self.server
        replay=dict(plan,rawReplay=True,rawStart=0,rawEnd=1,controlData='union-v1',
                    traceIndices=[0],preserveOwnerRaster=True,retainOwnerRay=True,ownerSourceDigest=source['digest'])
        def render(target,refine,stop):
            target.mkdir(exist_ok=True)
            s.folder=target;s.plan=replay;s.index=0;s.failed.clear()
            s.physical_frames=capture_proof.schedule(replay)
            self._dispatch(dict(token=plan['capturePhysical']['requestId']+('-solve' if refine else ''),
                                plan=replay,refine=refine),stop)
            if s.index!=1:raise RuntimeError('Missing owner packet')
        try:
            # Keep an independently verified fallback before attempting the
            # nonlinear solve. Once resolved every angle is camera-only.
            render(folder,False,stopped)
        except Exception:
            self.close();raise
        if self.refined:return 'reused'
        if self.rejected_digest==source['digest']:return 'rejected'
        until=min(plan['stillRefinementDeadline'],plan['stillRefinementPreferRayAt'])
        remaining=until-time.time()
        if remaining<=0:return 'ray-reserve'
        end=time.monotonic()+remaining
        try:
            render(folder/'refined',True,lambda:stopped() or time.monotonic()>=end)
            self.refined=True
            return 'resolved'
        except Exception:
            # Never expose a partially mutated rig to the next angle.
            failed=s.failed.is_set()
            if failed:self.rejected_digest=source['digest']
            self.close()
            return 'rejected' if failed else 'ray-reserve'
