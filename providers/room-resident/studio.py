"""Offline capture worker. Chrome supplies current 3D geometry, Cycles integrates
the selected exposures. Only the winning attempt may publish the master.
"""
import contextlib
import fcntl
from fractions import Fraction
import hashlib
import hmac
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

import camera_roll as roll
import capture_proof
from cycles_batch import frame_extension

HERE=Path(__file__).resolve().parent
CHROME=Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
BLENDER=Path('Blender.app/Contents/MacOS/Blender')
LIMIT=128*1024*1024
PACKETS=3
PAGE=b"""<!doctype html><meta charset=utf-8>
<script type=importmap>{"imports":{"three":"/three/build/three.module.js","three/addons/":"/three/examples/jsm/"}}</script>
<script type=module>
const key=location.hash.slice(1);
history.replaceState(null,'','/');
async function api(path,opts={}) {
 const res=await fetch(path,{...opts,headers:{Authorization:'Bearer '+key}});
 if(!res.ok)throw Error('studio transport');
 return res;
}
try{
 const {createStudio}=await import('/film.js');
 const job=await (await api('/job')).json();
 const scene=await createStudio(job,async path=>(await api(path)).arrayBuffer(),{retainStill:job.stillRefinementDeadline&&!job.rawReplay?packet=>api('/fallback/0',{method:'POST',body:packet}):null});
 for(let i=0;i<(job.rawEnd??job.frames);i++){
  while((await api('/capacity')).status===202)await new Promise(r=>setTimeout(r,500));
  await api('/frame/'+i,{method:'POST',body:await scene.frame(i)});
 }
}catch(e){console.error('Studio replay failed:',e);await api('/failed',{method:'POST',body:'failure'})}
</script>"""

# The isolated replay imports the same garment and contact modules as the
# live renderer. This list contains no owner/admin scripts or API routes.
REPLAY_ASSETS=frozenset("""
    film.js physical_sleep.js physical_attention.js physical_lod.js room_textile_lod.js native_contact_client.js optics.js bedroom.js textile_mesh.js
    textile_physics.js textile_shell.js textile_contact.js textile_presets.js
    textile_shop.js textile_view.js room_fabric.js room_fabric_rest.json
    tool_contact.js college_inventory.js body.js articulation.js body_tactile.js
    compute_contact.js motion.js hands.js objects.json garments.js wardrobe_textiles.js
    portrait_hair.js hair_pigment.json view_capture.js adaptive_garment.js
    cloud-shorts-pattern.js ivory-cloud.js ivory-pattern.js outfit-audit.js
    pattern-sections.js sewn-pattern.js solved_geometry.js textile_async.js
    textile_attachment_geometry.js textile_kinematic_surface.js textile_occupancy.js
    textile_remote_client.js textile_local_trial.js textile_device_solver.js
    textile_global_step.js textile_bound_contact.js textile_contact_metric.js
    textile_static_contact.js capture_material.js capture_contact.js capture_replay.js capture_scene.js host_checkpoint.js
""".split())

class FrameFeed(BaseHTTPRequestHandler):
    """Short-lived loopback endpoint. Has no routes to chat, phone input or account data."""
    def log_message(self,*args): pass
    def full(self):
        # Cycles consumes packets in order and unlinks each after use.
        s=self.server
        return s.index>=PACKETS and (s.folder/f'{s.index-PACKETS}.bin').exists()
    def reply(self,status=200,body=b'',mime='application/octet-stream'):
        self.send_response(status)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Content-Type',mime)
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'self'; connect-src 'self' blob: data:; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; img-src 'self' blob: data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)
    def static(self,root,name):
        path=(root/name).resolve()
        if root.resolve() not in path.parents or not path.is_file():return self.reply(404)
        return self.reply(200,path.read_bytes(),'application/json' if path.suffix=='.json' else 'text/javascript')
    def do_GET(self):
        s=self.server
        self.connection.settimeout(60)
        p=self.path
        if self.headers.get('Host')!='127.0.0.1:'+str(s.server_port):return self.reply(403)
        if self.command=='GET':
            if p=='/':return self.reply(200,PAGE,'text/html')
            if p.startswith('/') and p[1:] in REPLAY_ASSETS:
                return self.static(HERE/'web',p[1:])
            if re.fullmatch(r'/three/[a-zA-Z0-9._/-]+\.js',p):
                return self.static(HERE/'node_modules'/'three',p[7:])
        if not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+s.key):
            return self.reply(403)
        if self.command=='GET':
            if p=='/job':return self.reply(200,json.dumps(s.plan).encode(),'application/json')
            if p.startswith('/physical/'):
                digest=p[len('/physical/'):]
                if digest not in s.physical_digests:return self.reply(404)
                from capture_refinement import read_snapshot
                try:
                    body=read_snapshot(s.data,digest)
                    if len(body)!=s.physical_digests[digest]:
                        raise ValueError('Snapshot identity differs')
                except (OSError,ValueError):
                    s.failed.set()
                    return self.reply(409)
                return self.reply(200,body,'application/json')
            if p=='/capacity':return self.reply(202 if self.full() else 204)
            if p=='/model/portrait.gz' and s.plan['portraitDigest']:
                return self.reply(200,(s.models/'portrait.gz').read_bytes())
            if p.startswith('/model/') and p[7:] in [x+'.glb' for x in s.plan['models']]:
                return self.reply(200,(s.models/p[7:]).read_bytes())
        elif p=='/native-contact':
            if capture_proof.retained_allowed(s.plan) and refinement_expired(s):return self.reply(409)
            from native_contact_sparse import SparseUnavailable,read_packet
            try:
                packet=read_packet(self.rfile,int(self.headers.get('Content-Length','-1')))
                result,_=s.native_contact.solve(packet)
            except ValueError:return self.reply(409)
            except SparseUnavailable:return self.reply(503)
            return self.reply(200,result)
        elif p=='/failed':s.failed.set();return self.reply(204)
        elif p=='/fallback/0' and capture_proof.retained_allowed(s.plan):
            size=int(self.headers.get('Content-Length',-1))
            if not 4<size<=LIMIT:return self.reply(413)
            with s.lock:
                if s.index or refinement_expired(s):return self.reply(409)
                tmp=s.folder/'receiving-retained'
                try:
                    with tmp.open('wb') as out:
                        while size:
                            chunk=self.rfile.read(min(size,512*1024))
                            if not chunk:raise IOError('Partial retained geometry')
                            out.write(chunk);size-=len(chunk)
                        out.flush();os.fsync(out.fileno())
                    # Complete before the refinement worker is allowed to proceed.
                    capture_proof.admit(s.plan,s.physical_frames,tmp,0,0,retained=True,
                                        stamp_path=s.folder/'retained.physical.json')
                    if refinement_expired(s):return self.reply(409)
                    tmp.replace(s.folder/'retained.bin')
                    fsync_directory(s.folder)
                except (OSError,ValueError):return self.reply(409)
                finally:tmp.unlink(missing_ok=True)
            return self.reply(204)
        elif p=='/frame/'+str(s.index) and s.index<s.plan['frames']:
            size=int(self.headers.get('Content-Length',-1))
            if not 4<size<=LIMIT:return self.reply(413)
            with s.lock:
                if p!='/frame/'+str(s.index) or self.full():return self.reply(409)
                if capture_proof.retained_allowed(s.plan) and refinement_expired(s):return self.reply(409)
                tmp=s.folder/'receiving'
                with tmp.open('wb') as out:
                    while size:
                        chunk=self.rfile.read(min(size,512*1024))
                        if not chunk:raise IOError('Partial geometry')
                        out.write(chunk)
                        size-=len(chunk)
                try:
                    capture_proof.admit(s.plan,s.physical_frames,tmp,s.index,s.index)
                except ValueError:
                    tmp.unlink(missing_ok=True)
                    s.failed.set()
                    return self.reply(409)
                if capture_proof.retained_allowed(s.plan) and refinement_expired(s):
                    tmp.unlink(missing_ok=True);return self.reply(409)
                tmp.replace(s.folder/f'{s.index}.bin')
                s.index+=1
                if s.index==1:s.ready.set()
            return self.reply(204)
        return self.reply(404)
    do_POST=do_GET


@contextlib.contextmanager
def feed(folder,plan,models,handler=FrameFeed,*,data=None):
    with ThreadingHTTPServer(('127.0.0.1',0),handler) as server:
        server.key=secrets.token_urlsafe(32)
        server.index=0
        server.failed=threading.Event()
        server.ready=threading.Event()
        server.lock=threading.Lock()
        server.folder,server.plan,server.models=folder,plan,models
        server.refinement_until=time.monotonic()+max(0.,plan['stillRefinementDeadline']-time.time()) if capture_proof.retained_allowed(plan) else None
        server.refinement_preferred_until=time.monotonic()+max(0.,plan.get('stillRefinementPreferRayAt',plan.get('stillRefinementDeadline',time.time()))-time.time()) if capture_proof.retained_allowed(plan) else None
        server.data=Path(data) if data is not None else Path(models).parent
        server.physical_frames=capture_proof.schedule(plan)
        server.physical_digests={r['digest']:r['bytes'] for r in
                                 capture_proof.schedule(plan,all_frames=True).values()}
        from native_contact_sparse import NativeSparse
        server.native_contact=NativeSparse(Path(models).resolve().parent/'native-contact-cache')
        threading.Thread(target=server.serve_forever,args=(.05,),daemon=True).start()
        try:yield server
        finally:
            server.shutdown()
            server.native_contact.close()


class Interrupted(Exception):pass

class CameraError(Exception):
    """User-facing error, never include private file paths or input data."""


def capture_models(models,digest):
    """A queued exposure keeps the private model it had at the shutter."""
    if digest is None:
        return models
    if isinstance(digest,str) and re.fullmatch('[0-9a-f]{64}',digest):
        for folder in (models,models/'releases'/digest):
            cast=folder/'portrait.gz'
            if cast.is_file() and hmac.compare_digest(hashlib.sha256(cast.read_bytes()).hexdigest(),digest):
                return folder
    raise CameraError('The original 3D model release is unavailable. Restore that release to retry.')


@contextlib.contextmanager
def child(argv,log):
    proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    try:
        # Give the interactive renderer precedence over studio export.
        if hasattr(os,'setpriority') and hasattr(os,'PRIO_PROCESS'):
            with contextlib.suppress(OSError):
                os.setpriority(os.PRIO_PROCESS,proc.pid, max(10,os.getpriority(os.PRIO_PROCESS,proc.pid)))
        yield proc
    finally:
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):os.killpg(proc.pid,signal.SIGTERM)
            try:proc.wait(3)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):os.killpg(proc.pid,signal.SIGKILL)
                proc.wait()


def command(name,paths=()):
    for candidate in paths:
        if candidate and Path(candidate).is_file() and os.access(candidate,os.X_OK):return str(candidate)
    exe=shutil.which(name)
    if not exe and os.path.basename(name)==name:
        # launchd intentionally provides a minimal PATH. Discover installed
        # Homebrew/system executables without changing the service environment.
        for directory in ('/opt/homebrew/bin','/usr/local/bin'):
            candidate=Path(directory)/name
            if candidate.is_file() and os.access(candidate,os.X_OK):
                exe=str(candidate);break
    if not exe:raise CameraError('Missing '+name+' on the rendering host.')
    return exe


def encode(folder,plan):
    """Encode display-referred sRGB and verify the stream before publication."""
    run=lambda args,limit:subprocess.run(args,capture_output=True,check=True,timeout=limit).stdout
    ff=command('ffmpeg')
    base=[ff,'-nostdin','-v','error','-y','-threads','2','-filter_threads','2']
    video=plan['frames']>1
    ext=frame_extension(folder,plan['frames'])
    if progress_count(folder,ext=ext)!=plan['frames']:
        raise CameraError('Incomplete frame set.')
    # PNG is full-range RGB. Legacy Blender JPEGs use full-range JFIF
    # coefficients. Decode those to RGB before applying the HD video matrix.
    # libswscale is bundled with FFmpeg and does not need the zscale plugin.
    rgb=('scale=in_color_matrix=bt601:in_range=full:out_range=full,format=rgb24,'
         if ext=='.jpg' else '')
    master=folder/('movie.mp4' if video else '000000.jpg')
    if video:
        # Convert the matrix and range, retaining the sRGB transfer of the
        # rendered image. Signalling a BT.709 transfer here shifts shadows.
        convert=(rgb+'scale=in_range=full:out_range=limited:out_color_matrix=bt709:flags=bicubic+accurate_rnd,'
                 'format=yuv420p,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=iec61966-2-1')
        run([*base,'-framerate',str(plan['fps']),'-start_number','0','-i',str(folder/('%06d'+ext)),
             '-vf',convert,'-color_primaries','bt709','-colorspace','bt709',
             '-color_trc','iec61966-2-1','-color_range','tv',
             '-frames:v',str(plan['frames']),'-an','-c:v','libx264','-preset','medium','-crf','16',
             '-threads','3','-pix_fmt','yuv420p','-movflags','+faststart',str(master)],1200)
    stream=json.loads(run([command('ffprobe'),'-v','error','-count_frames','-select_streams','v:0',
        '-show_entries','stream=width,height,codec_name,nb_read_frames,duration,avg_frame_rate,'
                        'pix_fmt,color_range,color_space,color_primaries,color_transfer',
        '-of','json',str(master)],180))['streams'][0]
    if (stream['width']!=plan['width'] or stream['height']!=plan['height'] or
        int(stream['nb_read_frames'])!=plan['frames'] or stream['codec_name']!=('h264' if video else 'mjpeg')
        or video and (abs(float(stream['duration'])-plan['frames']/plan['fps'])>.5/plan['fps']
                      or Fraction(stream['avg_frame_rate'])!=plan['fps']
                      or stream.get('pix_fmt')!='yuv420p' or stream.get('color_range')!='tv'
                      or stream.get('color_space')!='bt709' or stream.get('color_primaries')!='bt709'
                      or stream.get('color_transfer')!='iec61966-2-1')):
        raise CameraError('Output validation failed. The phone preview is still available.')
    poster=folder/'poster.jpg'
    # Produce the poster directly from the first render, never from the MP4.
    thumbnail=rgb+r'scale=min(540\,iw):-2:in_range=full:out_range=full:out_color_matrix=bt601:flags=lanczos+accurate_rnd'
    run([*base,'-i',str(folder/('000000'+ext)),'-frames:v','1','-vf',thumbnail,
         '-pix_fmt','yuvj444p','-color_range','pc','-q:v','2',str(poster)],45)
    return master,poster


def progress_count(work,i=0,ext=None):
    if ext is None:
        ext=frame_extension(work)
    while (work/f'{i:06d}{ext}').is_file():i+=1
    return i


def render_owner_packet(data,plan,work,stop,progress):
    # This is the exact evaluated scene from the user's capture. Do not
    # reconstruct it from a later world state or from a raster image.
    import view_capture
    original=view_capture.packet_path(data,plan["ownerViewPacket"])
    if not original.is_file():raise CameraError("Original captured scene geometry is unavailable.")
    if progress_count(work,ext=".jpg")==1:return True
    if stop.wait(0):raise Interrupted()
    packet=work/"0.bin";packet.unlink(missing_ok=True);os.link(original,packet)
    (work/"plan.json").write_text(json.dumps(dict(plan,resume=0,device=os.environ.get("ROOM_STUDIO_DEVICE","AUTO"))))
    blender=command("blender",[os.getenv("ROOM_BLENDER"),data.parent/"studio"/BLENDER,Path("/Applications")/BLENDER])
    trace=[blender,"--background","--factory-startup","--disable-autoexec","-t","3","--python-exit-code","9","--python",str(HERE/"cycles_batch.py"),"--",str(work)]
    with (work/"render.log").open("wb") as log,child(trace,log) as process:
        while process.poll() is None:
            if stop.wait(.5):raise Interrupted()
        if process.returncode or progress_count(work,ext=".jpg")!=1:raise CameraError("Ray-tracing the captured scene did not finish.")
    progress(1)
    return True

def sparse_progress(work,plan):
    """Count frames with both their preview and any required ray exposure."""
    raster=progress_count(work,ext='.png')
    indices=plan.get('rayKeyframes',[])
    traced=progress_count(work/'rays',ext='.png')
    return raster-sum(i<raster for i in indices[traced:])


def render_keyframes(data,plan,work,stop,progress,blender):
    """Solve one continuous timeline, then trace only the compact Cycles stream."""
    import video_transform
    from native_video_test import validate_ray_keyframes
    indices=plan['rayKeyframes']
    n=plan['frames']
    try:
        if not plan.get('controlData') or not plan.get('wanWindowPolicy'):raise ValueError()
        validate_ray_keyframes(n,plan['wanWindowPolicy'],indices)
    except ValueError as exc:
        raise CameraError('Invalid camera keyframe schedule.') from exc
    rays=work/'rays';rays.mkdir(exist_ok=True)
    done=progress_count(rays,ext='.png')
    replay=progress_count(work,ext='.png')!=n or not all((rays/f'{i}.bin').exists() for i in range(len(indices)))
    if replay:
        def stopped():
            if stop.wait(0):raise Interrupted()
            return False
        try:
            video_transform.raw_frames(data,plan,work,0,n,plan['width'],plan['height'],stopped,
                trace_indices=indices,progress=lambda i:progress(i-sum(k<i for k in indices[done:])))
        except ValueError as exc:
            if 'capturePhysical' in plan:
                raise CameraError('Physical keyframe refinement unresolved. Original recording preserved.') from exc
            raise CameraError('Could not replay the shutter for video motion and keyframes.') from exc
    if not replay and 'capturePhysical' in plan:
        # A resumed sparse render bypasses the browser. Revalidate all retained
        # deltas, including every packet that Cycles replays before resume.
        snapshots=capture_proof.schedule(plan)
        try:
            for ordinal,frame in enumerate(indices):
                capture_proof.admit(plan,snapshots,rays/f'{ordinal}.bin',ordinal,frame)
        except (OSError,ValueError) as exc:
            raise CameraError('Saved physical keyframe geometry is missing or changed.') from exc
    if stop.wait(0):raise Interrupted()
    if done==len(indices):return True
    # Keep the sparse geometry for priority yields and restarts. On resume
    # Cycles reapplies the saved deltas without re-rendering finished PNGs.
    settings=dict(plan,frames=len(indices),resume=done,controlData=None,retainPackets=True,
                  forcePNG=True,device=os.environ.get('ROOM_STUDIO_DEVICE','AUTO'))
    (rays/'plan.json').write_text(json.dumps(settings))
    (rays/'yield').unlink(missing_ok=True)
    trace=[blender,'--background','--factory-startup','--disable-autoexec','-t','3',
           '--python-exit-code','9','--python',str(HERE/'cycles_batch.py'),'--',str(rays)]
    with (work/'render.log').open('ab') as log,child(trace,log) as process:
        deadline=time.monotonic()+3600
        yielding=False
        while process.poll() is None:
            if stop.wait(.2):raise Interrupted()
            new=progress_count(rays,done,ext='.png')
            if new>done:
                done=new;deadline=time.monotonic()+3600
                if progress(n-len(indices)+done) and done<len(indices):
                    (rays/'yield').touch()
                    yielding=True
            if time.monotonic()>deadline:raise CameraError('Keyframe ray tracing timed out.')
        if process.returncode:raise CameraError('Cycles stopped before finishing the video keyframes.')
    done=progress_count(rays,ext='.png')
    if done!=len(indices) and not yielding:raise CameraError('Incomplete ray keyframes.')
    progress(n-len(indices)+done)
    return done==len(indices)


def fsync_directory(path):
    fd=os.open(path,os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)


def physical_budget_seconds(environ=None):
    try:seconds=float((os.environ if environ is None else environ).get('ROOM_CAPTURE_SOLVER_SECONDS','60'))
    except (TypeError,ValueError):seconds=60.
    return min(60.,seconds) if math.isfinite(seconds) and seconds>0 else 60.


def start_still_refinement(world,row,plan,now=None):
    """One durable wall-clock window per shutter, including retries/requeues."""
    if plan.get('kind')!='photo' or plan.get('frames')!=1 or 'capturePhysical' not in plan:return plan
    if capture_proof.retained_allowed(plan):return plan
    started=time.time() if now is None else now
    budget=physical_budget_seconds()
    plan=dict(plan,stillRefinementStartedAt=started,stillRefinementDeadline=started+budget,
              stillRefinementPreferRayAt=started+min(20.,budget))
    with world.lock,world.db:
        changed=world.db.execute("UPDATE renders SET recipe=? WHERE id=? AND attempt=? AND status='rendering'",
            (json.dumps(plan,allow_nan=False,separators=(',',':')),row['id'],row['attempt']))
        if not changed.rowcount:raise Interrupted()
    return plan


def refinement_expired(channel):
    return (time.time()>=channel.plan['stillRefinementDeadline']
            or time.monotonic()>=channel.refinement_until)


def reserve_due(channel):
    # The measured eight-sample ray pass plus setup took ~28–35s. Prefer
    # lighting the genuine retained shutter when the result is available
    # after 20s. A cold restore may use the full 60s physical window.
    prefer=channel.plan.get('stillRefinementPreferRayAt')
    if prefer is None or not (channel.folder/'retained.bin').is_file() or not (channel.folder/'retained.physical.json').is_file():return False
    if time.time()>=prefer or time.monotonic()>=channel.refinement_preferred_until:return True
    # Raw and rays already share an exact verified packet. Never spend the
    # remaining preferred window on a second cold restore which cannot fit.
    measured=channel.plan.get('retainedPreparation') or {}
    if measured.get('attempt') in ('rejected','ray-reserve'):return True
    restore_ms=measured.get('restoreMs')
    return isinstance(restore_ms,(int,float)) and math.isfinite(restore_ms) and restore_ms>=1000*max(0.,prefer-time.time())


def stop_still_producer(workers,channel):
    # This is a per-capture feed with its own child, never the resident's
    # solver. Interrupt the browser before waiting on its packet lock.
    workers.close()
    proc=getattr(channel.native_contact,'proc',None)
    if proc is not None and proc.poll() is None:
        with contextlib.suppress(ProcessLookupError):proc.kill()


def select_retained_still(channel,reason):
    """Promote only a complete source-verified packet, never partial solver state."""
    if not capture_proof.retained_allowed(channel.plan):return False
    with channel.lock:
        if channel.index:return True
        work=channel.folder;source=work/'retained.bin';stamp=work/'retained.physical.json'
        if not source.is_file() or not stamp.is_file():return False
        capture_proof.admit(channel.plan,channel.physical_frames,source,0,0,retained=True,stamp_path=stamp)
        # The reason is not part of frozen geometry. Commit it alongside
        # the validated packet before exposing anything to Cycles.
        marker=work/'retained-selection.json'
        if marker.exists():
            saved=json.loads(marker.read_bytes())
            if saved.get('reason') not in ('deadline','refinement-rejected','ray-reserve'):raise ValueError('Invalid retained selection')
        else:
            tmp=marker.with_suffix('.tmp')
            with tmp.open('w') as out:
                json.dump(dict(reason=reason,deadline=channel.plan['stillRefinementDeadline'],selectedAt=time.time()),out);out.flush();os.fsync(out.fileno())
            tmp.replace(marker)
        tmp=work/'selected.physical.tmp'
        with tmp.open('wb') as out:
            out.write(stamp.read_bytes());out.flush();os.fsync(out.fileno())
        tmp.replace(work/'0.physical.json')
        packet=work/'0.bin';packet.unlink(missing_ok=True);os.link(source,packet)
        fsync_directory(work)
        channel.index=1;channel.ready.set()
        return True


def render(data,plan,work,stop,progress):
    try:
        done=_render(data,plan,work,stop,progress)
        if done and 'capturePhysical' in plan:
            plan['physicalReceipt']=capture_proof.receipt(work,plan)
        return done
    except (OSError,KeyError,TypeError,ValueError) as exc:
        if 'capturePhysical' not in plan:raise
        raise CameraError('Physical capture verification failed. Original shutter preserved.') from exc


def _render(data,plan,work,stop,progress):
    """Replay the real solver on a fixed timebase. Hold at most three packets
    ahead. A resumed movie rebuilds the cloth solver without retracing frames."""
    work.mkdir(parents=True,exist_ok=True,mode=0o700)
    if 'capturePhysical' in plan:
        try:capture_proof.schedule(plan)
        except ValueError as exc:raise CameraError('Unresolved physical capture. Check the accepted shutter snapshots.') from exc
    elif plan.get('ownerViewPacket'):return render_owner_packet(data,plan,work,stop,progress)
    chrome=command('chromium',[os.getenv('CHROME'),CHROME,shutil.which('google-chrome')])
    blender=command('blender',[os.getenv('ROOM_BLENDER'),data.parent/'studio'/BLENDER,Path('/Applications')/BLENDER])
    for name in ('ffmpeg','ffprobe'):command(name)
    models=capture_models(data/'models',plan.get('portraitDigest'))
    ext=frame_extension(work,plan['frames'])
    count=progress_count(work,ext=ext)
    if plan.get('controlData'):
        import capture_control
        for i in range(count):
            if not all(f.is_file() for f in capture_control.frame_files(work/'controls',i)):
                raise CameraError('Completed frame lacks matching control data.')
    if count==plan['frames'] and 'rayKeyframes' not in plan:return True
    frame_bytes=plan['width']*plan['height']*3+65536 if ext=='.png' else 3_000_000
    if plan.get('controlData'):
        # Account for the metric-depth sidecars in the existing disk-space check.
        frame_bytes+=plan['width']*plan['height']*3
    extra=len(plan.get('rayKeyframes',[]))*(plan['width']*plan['height']*3+65536)
    if shutil.disk_usage(work).free < 500_000_000 + extra + frame_bytes*(plan['frames']-count):
        raise CameraError('Free some space on the Mac before retrying.')
    if 'rayKeyframes' in plan:return render_keyframes(data,plan,work,stop,progress,blender)
    prepared=work/'0.bin'
    prepared_still=False
    if capture_proof.retained_allowed(plan) and prepared.is_file() and (work/'0.physical.json').is_file():
        stamp=json.loads((work/'0.physical.json').read_bytes())
        capture_proof.admit(plan,capture_proof.schedule(plan),prepared,0,0,retained=stamp.get('status')=='incomplete')
        prepared_still=True
    for old in work.glob('*.bin'):
        if old.name!='retained.bin' and not (prepared_still and old==prepared):old.unlink()
    (work/'yield').unlink(missing_ok=True)
    settings=dict(plan,resume=count,device=os.environ.get('ROOM_STUDIO_DEVICE','AUTO'))
    (work/'plan.json').write_text(json.dumps(settings))
    with feed(work,plan,models,data=data) as channel, tempfile.TemporaryDirectory(dir=work,ignore_cleanup_errors=True) as profile, \
         (work/'render.log').open('wb') as log:
        web=[chrome,'--headless=new','--no-first-run','--disable-extensions','--disable-gpu','--disable-accelerated-2d-canvas','--disable-software-rasterizer',
             '--no-default-browser-check','--disable-sync','--disable-background-networking',
             '--disable-background-timer-throttling','--disable-renderer-backgrounding',
             '--user-data-dir='+profile,f'http://127.0.0.1:{channel.server_port}/#'+channel.key]
        trace=[blender,'--background','--factory-startup','--disable-autoexec','-t','3',
               '--python-exit-code','9','--python',str(HERE/'cycles_batch.py'),'--',str(work)]
        with contextlib.ExitStack() as workers:
            still=capture_proof.retained_allowed(plan)
            retained_selected=still and ((work/'retained-selection.json').exists() or refinement_expired(channel) or reserve_due(channel))
            browser=None
            if prepared_still:
                channel.index=1;channel.ready.set()
            elif retained_selected:
                reason='refinement-rejected' if (plan.get('retainedPreparation') or {}).get('attempt')=='rejected' else 'ray-reserve'
                if not select_retained_still(channel,'deadline' if refinement_expired(channel) else reason):
                    raise CameraError('Physical refinement deadline reached; original shutter preserved, no verified ray geometry available.')
            else:browser=workers.enter_context(child(web,log))
            # Frame zero is a complete scene. Start the one Cycles worker
            # as soon as it is committed, overlapping import and tracing
            # with the next two solves. Still captures release Chrome first.
            while True:
                ready=channel.ready.wait(.1)
                if stop.wait(0):raise Interrupted()
                if ready:break
                expired=still and refinement_expired(channel)
                reserve=still and reserve_due(channel)
                failed=channel.failed.is_set() or (browser is not None and browser.poll() is not None and channel.index<plan['frames'])
                if expired or failed or reserve:
                    if still:stop_still_producer(workers,channel)
                    if still and select_retained_still(channel,'deadline' if expired else 'refinement-rejected' if failed else 'ray-reserve'):
                        retained_selected=True;break
                    raise CameraError('Physical refinement deadline reached; original shutter preserved, no verified ray geometry available.' if expired else
                        ('Physical refinement unresolved. Original shutter preserved.' if 'capturePhysical' in plan else 'Could not reconstruct the captured scene.'))
            if channel.index==plan['frames']:
                workers.close()
            process=workers.enter_context(child(trace,log))
            ray_deadline=None
            yielding=False
            while process.poll() is None:
                if stop.wait(.5): raise Interrupted()
                if channel.index==plan["frames"] and browser is not None and browser.poll() is None:browser.terminate()
                if channel.index < plan['frames'] and (channel.failed.is_set() or (browser is not None and browser.poll() is not None)):
                    raise CameraError('Physical refinement unresolved. Original shutter preserved.' if 'capturePhysical' in plan else 'Could not reconstruct the captured scene.')
                new=progress_count(work,count,ext)
                if new!=count:
                    ray_deadline=None
                    count=new
                    if progress(count) and count<plan['frames']:
                        (work/'yield').touch()
                        yielding=True
                # Keep the existing ray-trace watchdog only while its next
                # actual input has been delivered. Reconstruction has no age
                # deadline, including between later frames.
                if channel.index>count:
                    now=time.monotonic()
                    if ray_deadline is None:ray_deadline=now+3600
                    elif now>ray_deadline:raise CameraError('This frame timed out. Retry after checking the renderer.')
                else:ray_deadline=None
            if process.returncode:
                raise CameraError('Cycles stopped before finishing. Check the local render log and retry.')
            done=progress_count(work,ext=ext)
            progress(done)
            if done!=plan['frames'] and not yielding:raise CameraError('Incomplete frame set.')
            return done==plan['frames']


def claim(world,capture_ids=None):
    rows=world.db.execute("""SELECT * FROM renders WHERE status='queued'
                 ORDER BY priority DESC,CASE WHEN json_extract(recipe,'$.frames')=1 THEN 0 ELSE 1 END, created,rowid""")
    import capture_refinement
    row=next((row for row in rows if (capture_ids is None or row['id'] in capture_ids)
              and not capture_refinement.pending(world.db,row['id'])),None)
    if row:
        world.db.execute("UPDATE renders SET status='rendering' WHERE id=?",(row['id'],))
    return row


def publish(world,data,row,master,poster,controls=None,*,physical=None):
    """Caller holds lock and transaction. Never replace the preview or change
    the active photo pointer. Promote matching outputs together or neither."""
    uid=row['id']
    if not world.db.execute("""SELECT 1 FROM renders JOIN photos USING(id)
                            WHERE id=? AND attempt=? AND status='rendering'""",
                            (uid,row['attempt'])).fetchone():return False
    item=roll.describe(row)
    if physical is not None:
        timing=json.loads(row['recipe']).get('retainedPreparation')
        if timing and isinstance(timing.get('admittedAt'),(int,float)):
            physical=dict(physical,ownerPipeline=dict(
                mount=timing.get('mount'),preparedMs=1000*(timing['preparedAt']-timing['admittedAt']),
                shutterToPublishMs=1000*(time.time()-timing['admittedAt'])))
        world.db.execute("UPDATE renders SET recipe=json_set(recipe,'$.physicalReceipt',json(?)) WHERE id=?",
                         (json.dumps(physical,separators=(',',':'),allow_nan=False),uid))
    if item.get('controlData'):
        if not controls or not controls.is_file():raise CameraError('Missing matching control archive.')
        controls.replace(roll.control_path(data,item))
    poster.replace(roll.path(data,item,True))
    master.replace(roll.path(data,item))
    if json.loads(row['recipe']).get('timeline'):
        image=roll.path(data,item,True).read_bytes()
        world.db.execute('UPDATE photos SET image=? WHERE id=?',(image,uid))
        last=world.db.execute("SELECT id FROM renders WHERE status!='cancelled' ORDER BY created DESC,rowid DESC LIMIT 1").fetchone()
        if last and last[0]==uid:
            world.s.update(photoId=uid,photoSource='renderer')
            world.persist()
    world.db.execute("UPDATE renders SET status='ready',completed=?,error='' WHERE id=?",
                     (item['frames'],uid))
    return True


def develop(world,data,row,stop):
    uid,attempt=row['id'],row['attempt']
    stop=CaptureStop(stop,world,uid)
    plan=json.loads(row['recipe'])
    work=roll.gallery(data)/'.frames'/uid
    def completed():
        return sparse_progress(work,plan) if 'rayKeyframes' in plan else progress_count(work)
    def update(number,status='rendering',error=''):
        with world.lock,world.db:
            changed=world.db.execute("""UPDATE renders SET completed=?,status=?,error=?
                 WHERE id=? AND attempt=? AND status='rendering'""",(number,status,error,uid,attempt))
            if not changed.rowcount:raise Interrupted()
            return bool(world.db.execute("""SELECT 1 FROM renders WHERE status='queued' AND
                    (priority>? OR (? AND priority=? AND json_extract(recipe,'$.frames')=1)) LIMIT 1""",
                    (row['priority'],plan['frames']>1,row['priority'])).fetchone())
    try:
        plan=start_still_refinement(world,row,plan)
        if not render(data,plan,work,stop,update):
            update(completed(),'queued')
            return
        master,poster=encode(work,plan)
        controls=None
        if plan.get('controlData'):
            import capture_control
            if 'rayKeyframes' in plan:
                with master.open('rb') as stream:
                    plan.update(sourceCaptureId=uid,sourceSha256=hashlib.file_digest(stream,'sha256').hexdigest())
                controls=capture_control.bundle(work/'controls',plan,work/'controls.zip',ray_folder=work/'rays')
            else:controls=capture_control.bundle(work/'controls',plan,work/'controls.zip')
        if stop.is_set():raise Interrupted()
        with world.lock,world.db:
            if not publish(world,data,row,master,poster,controls,physical=plan.get('physicalReceipt')):return
        shutil.rmtree(work,ignore_errors=True)
    except Interrupted:
        with contextlib.suppress(Interrupted):update(completed(),'queued')
    except Exception as exc:
        error=str(exc) if isinstance(exc,CameraError) else 'Processing failed. Check the local media tools and retry.'
        logging.warning('Camera render failed (%s)',type(exc).__name__)
        with contextlib.suppress(Interrupted):update(completed(),'failed',error)


class CaptureStop:
    def __init__(self,stop,world,uid):
        self.stop,self.world,self.uid=stop,world,uid
    def cancelled(self):
        with self.world.lock:
            row=self.world.db.execute("SELECT status FROM renders WHERE id=?",(self.uid,)).fetchone()
        return not row or row[0]!='rendering'
    def wait(self,seconds):return self.cancelled() or self.stop.wait(seconds) or self.cancelled()
    def is_set(self):return self.cancelled() or self.stop.is_set()
    def set(self):self.stop.set()


class RenderStop:
    """Use normal checkpoint/requeue on a sustained live camera stall."""
    def __init__(self,stop,busy):
        self.stop=stop
        self.busy=busy

    def wait(self,seconds):
        return self.stop.wait(seconds) or self.busy(running=True)

    def set(self):
        self.stop.set()

    def is_set(self):
        # Once a frame is complete, allow encoding and atomic publication.
        return self.stop.is_set()


def explicit_render_pause(data):
    marker=roll.gallery(data)/".owner-render-pause.json"
    if not marker.is_file():return False
    try:return not bool(json.loads(marker.read_text()).get("untilTrainingJob"))
    except (OSError,ValueError):return True

def owner_render_paused(data,handoff=None):
    """Yield to the owner's active image jobs and honor an explicit manual pause."""
    from mflux_jobs import local_image_work_pending
    if handoff is None:
        from mflux_jobs import Jobs
        for j in Jobs(data)._records():
            h=j.get("mediaHandoff") or {}
            if h.get("step") and j["status"]=="stopped":
                handoff=dict(h,train=j["id"]);break
    if handoff is None:
        if local_image_work_pending(data):return True
    else:
        # Training has released its slot; let only the admitted captures light
        # while no competing transform owns or awaits local image resources.
        from mflux_jobs import Jobs,ACTIVE
        from photo_transform import PhotoJobs
        trainer=Jobs(data)
        current=trainer.read(handoff["train"])
        if current["status"]!="stopped" or (current.get("mediaHandoff") or {}).get("step")!=handoff["step"]:return True
        if any(j["status"]=="running" for j in trainer._records()):return True
        if any(j["status"] in ACTIVE for j in PhotoJobs(data)._records()):return True
        # A prioritized dataset-caption batch uses the released model resources
        # before lighting and conversion. A renderer-only pause cannot strand it.
        from auto_media_pipeline import pending_caption_batches
        if pending_caption_batches(data,handoff.get("captionBatches",{})):return True
    marker=roll.gallery(data)/".owner-render-pause.json"
    if not marker.is_file():return False
    try:
        pause=json.loads(marker.read_text());key=pause.get("untilTrainingJob")
        if not key:return True
        from mflux_jobs import Jobs
        state=Jobs(data).read(key)
        if handoff is not None and key==handoff["train"]:return False
        # A checkpoint preview is a temporary training handoff, not completion.
        return state["status"] in ("queued","waiting","running") or bool(state.get("checkpointTest"))
    except (OSError,ValueError,KeyError):return True


def worker(world,data,stop,busy=None):
    folder=roll.gallery(data)
    folder.mkdir(mode=0o700,exist_ok=True)
    handoff=None
    def defer(*,running=False):
        return owner_render_paused(data,handoff) or bool(busy and busy(running=running))
    from owner_capture_warm import WarmOwnerRenderer
    with WarmOwnerRenderer(data,stop) as warm, (folder/'.worker').open('a') as lock:
        while not stop.is_set():
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except BlockingIOError:stop.wait(1)
        if stop.is_set():return
        with world.lock,world.db:
            world.db.execute("UPDATE renders SET status='queued',attempt=attempt+1 WHERE status='rendering'")
        import view_capture
        import capture_refinement
        view_capture.reconcile_unbound(world,data)
        render_stop=RenderStop(stop,defer)
        with world.lock:
            delivery=world.db.execute('SELECT coalesce(max(ordinal),0) FROM owner_capture_source_deliveries').fetchone()[0]
        while not stop.is_set():
            # A raw owner still is an independent frozen-source preparation,
            # not a live physical action or ray/inference job. It must not
            # wait on the viewer holding the current simulation open.
            with world.lock:owner_capture=view_capture.pending_source(world.db)
            if owner_capture:
                view_capture.prepare_source(world,data,owner_capture,stop,warm=warm)
                continue
            import auto_media_pipeline
            handoff=auto_media_pipeline.coordinate(world,data,manual_pause=explicit_render_pause(data))
            if defer():
                warm.close()
                stop.wait(1)
                continue
            if auto_media_pipeline.queue_ready(world,data,handoff=handoff):
                continue
            with world.lock,world.db:
                row=claim(world,handoff["captures"] if handoff else None)
                if row:world.active_render_id=row["id"]
            if row:
                try:develop(world,data,row,render_stop)
                finally:
                    with world.lock:world.active_render_id=None
                    roll.cleanup_cancelled(world,data,row["id"])
            else:
                # Opportunistically mount the first genuinely delivered
                # source while idle. Subsequent source changes are coalesced
                # until a real shutter; don't continually rebuild on frames.
                with world.lock:
                    latest=world.db.execute("SELECT ordinal,source FROM owner_capture_source_deliveries WHERE ordinal>? ORDER BY ordinal DESC LIMIT 1",(delivery,)).fetchone()
                    source=capture_refinement.retained(world.db,latest[1]) if latest else None
                if latest:delivery=latest[0]
                if source and warm.source is None:
                    try:warm.mount(source,time.time()+physical_budget_seconds())
                    except Exception:warm.close()
                stop.wait(1)


def sync_album(world,data,stop):
    from phone_album import publish as copy
    while not stop.wait(5):
        with world.lock,world.db:
            if world.s.get('paused') or (world.device.current(time.time()) or {}).get('device')!='play':continue
            row=world.db.execute("""SELECT * FROM renders WHERE status='ready' AND phone=0 AND next_copy<=?
                                     AND json_extract(recipe,'$.autoPipelineJob') IS NULL
                                     AND NOT coalesce(json_extract(recipe,'$.renderedDeleted'),0)
                                     ORDER BY created LIMIT 1""",(time.time(),)).fetchone()
            if not row:continue
            world.db.execute('UPDATE renders SET next_copy=? WHERE id=?',(time.time()+300,row['id']))
        try:
            if copy(data,row['id'],roll.path(data,roll.describe(row))):
                with world.lock,world.db:world.db.execute("UPDATE renders SET phone=1 WHERE id=? AND status='ready'",(row['id'],))
        except Exception as exc:
            logging.warning('Phone album unavailable (%s)',type(exc).__name__)
