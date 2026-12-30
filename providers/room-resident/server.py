"""Private resident service. Run as a user, independently of the primary controller."""
import argparse
from collections import deque
from contextlib import contextmanager,nullcontext
import hmac
import hashlib
import json
import mimetypes
import re
import math
import os
import secrets
import shutil
import signal
import struct
import subprocess
import tempfile
import threading
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

import observer_encoder
from renderer_progress import RendererProgress
import resident_eye
import appearance
import motor
import observation
from owner_touch import OwnerTouch
from owner_raw_touch import OwnerRawTouch
import brain
import resident_reset
import resident_sleep
import performance
from browser_page import owner_page
import camera_roll as roll
import view_capture
import capture_refinement
import studio
from play_setup import Setup
from vault import NoteError
from world import World, OUTFITS, COACH_PREFIXES, sample

HERE=Path(__file__).resolve().parent
DEFAULT=Path.home()/'.local/share/biome-room/data'
CHROME=Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
OBSERVER_LIMITS={'yaw':(-3.142,3.142),'pitch':(-3.142,3.142),'zoom':(.4,3),'aspect':(.45,2.5)}
PAN_LIMITS={'panX':(-4.,4.),'panY':(-4.,4.)}

def physical_lod_policy(environ=None):
    """Renderer preferences only. These values never enter the durable pose."""
    env=os.environ if environ is None else environ
    try:
        policy=json.loads(env.get('ROOM_PHYSICAL_LOD','{}'))
        if not isinstance(policy,dict) or set(policy)-{'mode','spacingM','skinSpacingM','passes'}:
            raise ValueError()
        if policy.get('mode','interactive') not in ('adaptive','legacy','full','interactive'):
            raise ValueError()
        spacing=policy.get('spacingM',1)
        if type(spacing) not in (float,int) or not math.isfinite(spacing) or spacing<=0:
            raise ValueError()
        skin_spacing=policy.get('skinSpacingM',.035);passes=policy.get('passes',3)
        if type(skin_spacing) not in (float,int) or not math.isfinite(skin_spacing) or skin_spacing<=0 or type(passes) is not int or passes<=0:
            raise ValueError()
        if policy.get('mode','interactive')=='interactive':
            policy.setdefault('mode','interactive');policy.setdefault('spacingM',.12)
            policy.setdefault('skinSpacingM',.035);policy.setdefault('passes',3)
    except (ValueError,OverflowError,TypeError,RecursionError):
        # A malformed startup preference must not disable /api/state or
        # silently enable a new approximation on a recovered wardrobe.
        policy=dict(mode='legacy',configurationError='Invalid ROOM_PHYSICAL_LOD')
    policy['skinLOD']=env.get('ROOM_PHYSICAL_SKIN_LOD','1')=='1'
    return policy


def camera_pose(controls):
    pose=[controls[key] for key in OBSERVER_LIMITS]
    pan=[controls.get(key,0) for key in PAN_LIMITS]
    # Retain the original four-field wire format for centered views and
    # older clients; a panned camera carries its full pose identity.
    return pose+pan if any(pan) else pose

def live_motion(state):
    """Sample the body under the world lock. Never send the full state or arbitrary targets."""
    p=sample(state,state['pauseTime'] if state['paused'] else time.time())
    fields=('x','z','yaw','clock','distance','moving','progress','action','posture','platform',
            'outfit','hair','hairSet','hairContactPlaced','phoneHeld','closetOpen','closetSlide','lamp','hour','makeup','paused','walkSegment',
            'ringLight','ringPhoneMix','directRoom')
    pose={k:p[k] for k in fields if k in p}
    if p['action']=='change' and p.get('motor'):
        pose['motor']={k:p['motor'][k] for k in ('layer','incoming','point','shared','retry','bias','onePiece')}
    if (p.get('grip') or {}).get('id')=='ring_light':
        pose['grip']=p['grip']
    if p['action'] in roll.CAPTURES:
        pose['lens']=p['lens']
    if p['action']=='walk' and 'hairMotion' in p and p['hairMotion']['target'] in appearance.groom_targets(p):
        pose['hairMotion']=p['hairMotion']
    if ((p['action']=='groom' and p['target'] in appearance.groom_targets(p))
            or (p['action']=='change' and (p['target'] in OUTFITS or p['target'] in performance.OUTFITS))
            or (p['action']=='hair' and p['target'] in ('HairBraid','HairLoose'))):
        pose['target']=p['target']
    return pose

def token(data,name):
    path=data/(name+'.token')
    if not path.exists():
        with path.open('x') as f:
            path.chmod(0o600)
            f.write(secrets.token_urlsafe(32))
    result=path.read_text().strip()
    if len(result)<24: raise ValueError('invalid '+name+' token')
    return result

class AVCRelay:
    """A short, contiguous run of Annex B frames for a single subscriber."""
    def __init__(self):
        self.ready=threading.Event()
        self.frames=deque(maxlen=4)
        self.seq=0
        self.needs_key=True
        self.deadline=time.monotonic()+8

    def put(self,seq,intra,frame):
        # An inter frame depends on the preceding frames. If an upload was
        # lost or a viewer fell behind, resume at the next independent frame.
        if seq<=self.seq:return False
        now=time.monotonic()
        if intra or seq!=self.seq+1 or len(self.frames)==self.frames.maxlen:
            self.frames.clear()
            self.needs_key=True
        self.seq=seq
        if self.needs_key and not intra:return False
        self.needs_key=False
        self.deadline=now+4
        self.frames.append((now,seq,intra,frame))
        self.ready.set()
        return True

    def take(self):
        if self.frames and time.monotonic()-self.frames[0][0]>.25:
            self.frames.clear()
            self.needs_key=True
        if self.frames:return self.frames.popleft()[1:]
        self.ready.clear()
        return None


class LiveView:
    """One page's camera. All access is serialized by the resident world lock."""
    def __init__(self,service,viewer_key="legacy"):
        self.service=service
        self.capture_viewer_key=viewer_key
        self.last_turn=0
        self.last_presentation_turn=0
        self.grip_generation=None
        # Observer pixels belong only to the current owner view, never to
        # the phone camera, model input, shutter records or saved world.
        self.observer=None
        self.observer_until=0
        self.observer_since=0
        self.last_observed=0
        self.healthy_since=None
        self.observer_window=8
        self.frame_cursor=None
        self.stream_token=None
        self.observer_frame=None
        self.observer_presentation=None
        self.observer_capture_source=None
        self.capture_source_history=set()
        # A delivery gap retains only context, never expired pixels.
        self.observer_context=None
        self.observer_ready=threading.Event()
        self.observer_pose=None
        self.observer_outfit=None
        self.dermis_contrast=False
        self.rtc=None

    def owns_grip(self):
        return (self.service.fabric and
                self.service.fabric[0]['observer']==self.grip_generation)

    def observer_demand(self):
        now=time.monotonic()
        if now>=self.observer_until:
            self.observer=self.observer_frame=self.observer_context=None
        elif self.observer_context:
            at,revision,view=self.observer_context
            if now-at>(8 if view else self.observer_window) or not self.service.observer_safe(revision,view):
                self.observer_frame=self.observer_context=None
            elif now-at>2:
                self.observer_frame=None
        if self.rtc and (now>=self.rtc['until'] or not self.observer_context or self.observer_context[2]
                         or ('avc' in self.rtc and now>=self.rtc['avc'].deadline)
                         or self.observer_context[1]!=self.rtc['revision']
                         or self.observer_outfit!=self.rtc['outfit']):
            self.rtc=None
        if self.owns_grip() and (not self.observer or now>=self.service.fabric_until
                or camera_pose(self.observer)!=json.loads(self.service.fabric[0]['pose'])
                or self.service.fabric_look!=self.service.look()):
            self.service.drop_fabric()
        return self.observer

    def observe(self,controls,*,wait=False):
        required=OBSERVER_LIMITS.keys()|{'lens'}
        if (not required<=controls.keys() or not controls.keys()<=required|PAN_LIMITS.keys()
                or controls['lens'] not in ('room','follow','eyes','phone')):
            raise ValueError('Invalid observer')
        for key,(low,high) in OBSERVER_LIMITS.items():
            if type(controls[key]) not in (int,float) or not low<=controls[key]<=high:
                raise ValueError('Invalid observer control')
        for key,(low,high) in PAN_LIMITS.items():
            value=controls.get(key,0)
            if type(value) not in (int,float) or not low<=value<=high:
                raise ValueError('Invalid observer pan')
        controls=dict(controls,**{key:controls.get(key,0) for key in PAN_LIMITS})
        current=self.observer_demand()
        # A drag changes the requested pose faster than a JPEG can arrive.
        # Retain the generation while steering, but never cross camera lenses.
        if not current or current['lens']!=controls['lens']:
            if not current:self.observer_since=time.monotonic()
            if self.owns_grip():self.service.drop_fabric()
            self.observer_frame=self.observer_context=None
            self.rtc=None
            self.observer_ready.set()
            self.observer_ready=threading.Event()
            generation=secrets.token_hex(16)
        else:
            generation=current['id']
        self.observer=dict(controls,id=generation)
        if self.dermis_contrast:self.observer['dermisContrast']=True
        self.grip_generation=generation
        # Allow a full remote round trip plus a brief scheduler stall.
        # The JPEG and interaction timeouts stay independent and short.
        remote=wait and controls['lens'] in ('room','follow')
        self.observer_until=time.monotonic()+((20 if self is not self.service else 10) if remote else 3)
        self.service.studio_after=max(self.service.studio_after,self.observer_until+15)
        # Only the per-page protocol can acknowledge a last-known still.
        # Pixels still expire in two seconds and phone context in eight.
        self.observer_window=(90 if self is not self.service else 20) if remote else 8
        return self.observer_frame[3] if self.observer_frame else None

    def accept_observer(self,generation,revision,view,frame,pose=None,outfit=None,presentation=None,capture_source=None):
        current=self.observer_demand()
        if (not current or current['id']!=generation or
                not self.service.observer_safe(revision,view)):
            raise ValueError('Expired observer frame')
        if pose is not None:
            values=json.loads(pose) if len(pose)<=160 else None
            limits=[*OBSERVER_LIMITS.values(),*PAN_LIMITS.values()]
            if (not isinstance(values,list) or len(values) not in (4,6) or
                    any(type(v) not in (int,float) or not lo<=v<=hi
                        for v,(lo,hi) in zip(values,limits))):
                raise ValueError('Invalid observer pose')
            pose=json.dumps(values,separators=(',',':'))
        self.observer_pose=pose
        self.observer_outfit=outfit
        if self.rtc and (presentation is not None or view or revision!=self.rtc['revision'] or outfit!=self.rtc['outfit']):
            self.rtc=None
        self.observer_context=(time.monotonic(),revision,view)
        if (self.healthy_since is None or self.last_observed<self.observer_since
                or self.observer_context[0]-self.last_observed>2):
            self.healthy_since=self.observer_context[0]
        self.last_observed=self.observer_context[0]
        self.observer_presentation=presentation
        self.observer_capture_source=capture_source
        if capture_source and capture_source.get('archiving'):
            self.service.remember_pending_archive(capture_source,self.capture_viewer_key)
        if capture_source:
            self.capture_source_history.add(capture_source['id'])
            with self.service.world.db:
                capture_refinement.capture_delivered(self.service.world.db,self.capture_viewer_key,capture_source['id'])
        if presentation is None:self.service.observer_at=time.time()
        self.observer_frame=(*self.observer_context,frame)
        self.frame_cursor=generation+'.'+hashlib.sha256(frame).hexdigest()
        self.observer_ready.set()
        self.observer_ready=threading.Event()

    def accept_avc(self,generation,key,revision,outfit,seq,intra,frame):
        current=self.observer_demand()
        if (not current or current['id']!=generation or current['lens'] not in ('room','follow')
                or not self.rtc or 'avc' not in self.rtc or self.rtc.get('native') or self.rtc['key']!=key
                or self.rtc['revision']!=revision or self.rtc['outfit']!=outfit):
            raise ValueError('Expired video upload')
        # Media alone must never renew the JPEG context or the viewer lease.
        return self.rtc['avc'].put(seq,intra,frame)

    def render_request(self):
        # Keep signalling out of the visible controls, saved world and camera
        # history. Once answered, ordinary polls need only the session binding.
        if not self.rtc:return self.observer
        binding={k:self.rtc[k] for k in ('key','revision','outfit')}
        if 'avc' in self.rtc:
            binding['avc']=True
            if self.rtc.get('native'):binding['native']=True
        elif not self.rtc['answer']:
            binding.update(offer=self.rtc['offer'],ice=self.rtc['ice'])
        return dict(self.observer,rtc=binding)

    def signal_video(self,role,msg):
        """Negotiate only over an existing authorized, screen-free camera."""
        current=self.observer_demand()
        action=msg.get('rtc')
        if (not current or current['id']!=msg.get('id') or current['lens'] not in ('room','follow')
                or not self.observer_context or self.observer_context[2] or self.observer_presentation is not None
                or not self.observer_outfit or not isinstance(msg.get('key'),str)
                or not re.fullmatch('[0-9a-f]{32}',msg['key'])):
            raise ValueError('Expired video camera')
        fields={'rtc','id','key'}
        if role=='owner':fields.add('viewer')
        elif role!='renderer':raise ValueError('Video role')
        if action in ('offer','answer'):
            sdp=msg.get('sdp')
            fields.add('sdp')
            if (not isinstance(sdp,str) or not 0<len(sdp)<=14500 or not sdp.startswith('v=0')
                    or re.findall(r'^m=(\S+)',sdp,re.M)!=['video']):
                raise ValueError('Expected one video track')
        if action in ('offer','avc'):fields.update(('outfit','revision'))
        if action=='avc' and msg.get('native') is True:fields.add('native')
        if msg.keys()!=fields:raise ValueError('Unexpected video fields')
        if role=='owner' and action in ('config','offer','avc'):
            if action!='avc':
                # Host candidates work on the LAN. Only operator-provisioned
                # STUN or TURN servers are used for remote connections.
                ice=json.loads(os.getenv('ROOM_OBSERVER_ICE_SERVERS','[]'))
                if not isinstance(ice,list):raise ValueError('Invalid ICE configuration')
                if action=='config':
                    # RGBA readback can cost more than the hardware encoder
                    # saves. Offer this path only on a qualified host.
                    return dict(ice=ice,avc=True,native=observer_encoder.available() and
                                os.getenv('ROOM_OBSERVER_NATIVE_ENCODER')=='1')
            if msg['revision']!=self.observer_context[1] or msg['outfit']!=self.observer_outfit:
                raise ValueError('Stale video offer')
            transport=dict(avc=AVCRelay()) if action=='avc' else dict(offer=sdp,ice=ice)
            if action=='avc' and msg.get('native'):
                if not observer_encoder.available():raise ValueError('Native encoder unavailable')
                transport['native']=True
            self.rtc=dict(key=msg['key'],answer=None,until=time.monotonic()+8,
                          revision=msg['revision'],outfit=msg['outfit'],**transport)
            return dict(ok=True)
        if not self.rtc or self.rtc['key']!=msg['key']:raise ValueError('Expired video session')
        if role=='owner' and action=='poll':
            self.rtc['until']=time.monotonic()+8
            return dict(answer=self.rtc['answer'])
        if role=='owner' and action=='close':
            self.rtc=None
            return dict(ok=True)
        if role=='renderer' and action=='answer' and self.rtc.get('offer'):
            self.rtc['answer']=sdp
            self.rtc['offer']=None
            self.rtc['ice']=None
            return dict(ok=True)
        raise ValueError('Invalid video operation')


def portrait_catalog(models):
    """Read the locally enrolled allowlist, never execute uploaded code."""
    try:
        entries=json.loads((models/'portrait-versions.json').read_text())
        if not isinstance(entries,list) or len(entries)>64:return []
        result=[];seen=set()
        for item in entries:
            digest=item.get('digest');label=item.get('label');face=item.get('faceSha256')
            if (not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest)
                    or digest in seen or not isinstance(label,str) or not 1<=len(label)<=96
                    or not label.isprintable() or not isinstance(face,str) or not re.fullmatch('[a-f0-9]{64}',face)):
                return []
            seen.add(digest)
            result.append(dict(digest=digest,label=label,faceSha256=face))
        return result
    except (OSError,ValueError,TypeError,AttributeError):
        return []


def enrolled_portrait(models,digest,entries):
    if not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest):
        raise ValueError('Choose an enrolled resident model')
    item=next((x for x in entries if x['digest']==digest),None)
    if not item:raise ValueError('Choose an enrolled resident model')
    folder=models/'releases'/digest
    if folder.resolve().parent!=(models/'releases').resolve():
        raise ValueError('Resident model release is unavailable')
    try:
        if any(not (folder/name).is_file() or (folder/name).is_symlink()
               for name in ('portrait.gz','portrait.sha256','silk.sha256','lips.sha256','face.png')):
            raise ValueError('Resident model release is incomplete')
        if (hashlib.sha256((folder/'portrait.gz').read_bytes()).hexdigest()!=digest
                or any((folder/name).read_text().strip()!=digest for name in ('portrait.sha256','silk.sha256','lips.sha256'))
                or hashlib.sha256((folder/'face.png').read_bytes()).hexdigest()!=item['faceSha256']):
            raise ValueError('Resident model release failed integrity checks')
    except OSError as exc:
        raise ValueError('Resident model release is unavailable') from exc
    return folder


def save_portrait_choice(models,digest):
    # The base release stays intact; a single durable pointer selects a
    # verified immutable folder. Each previously captured photo remains
    # pinned to its own digest in studio.capture_models.
    fd,temp=tempfile.mkstemp(prefix='.portrait-current-',dir=models)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump({'digest':digest},f);f.flush();os.fsync(f.fileno())
        os.replace(temp,models/'portrait-current.json')
    finally:
        if os.path.exists(temp):os.unlink(temp)


class PhysicalWorkProgress:
    """Process-local work telemetry, separate from accepted state and the world lock."""
    def __init__(self):
        self.lock=threading.Lock()
        self.active={}
        self.last_progress=0
        self.reset()

    def reset(self):
        with self.lock:
            self.active.clear()
            self.serial=0
            self.current=self.accepted=None
            self.last_progress=0

    @contextmanager
    def request(self,phase='native proposal'):
        token=object()
        with self.lock:
            self.active[token]=(phase,time.time())
        try:
            yield
        finally:
            with self.lock:
                if self.active.pop(token,None):self.last_progress=time.time()

    def heartbeat(self,serial,phase,now):
        # A late progress POST cannot resurrect a finished attempt.
        with self.lock:
            if serial<=self.serial:return
            self.serial=serial
            self.last_progress=now
            if phase is None:self.current=None
            elif not self.current or self.current[0]!=phase:self.current=(phase,now)

    def frame(self,revision,material,now):
        if not material or material.get('pending') is not False:return
        with self.lock:
            if self.accepted and self.accepted[1]>=now:return
            self.accepted=(revision,now,dict(material))

    def snapshot(self,revision):
        with self.lock:
            now=time.time()
            item=next(iter(self.active.values()),None)
            if not item and now-self.last_progress<10:item=self.current
            result={'pending':bool(item)}
            if item:result.update(phase=item[0],startedAt=item[1])
            if self.accepted and self.accepted[0]==revision:
                result['lastAccepted']=dict(self.accepted[2],receivedAt=self.accepted[1])
            return result

    def alive(self,launched,now):
        with self.lock:
            return bool(self.active) or (self.last_progress>=launched and now-self.last_progress<65)


class Resident(LiveView):
    # The inherited camera serves old clients without a per-page identifier.
    def pending_archive(self,key):
        # Source custody outlives the short viewer demand. The existing source
        # upload timeout bounds a missing transfer, not a displayed camera lease.
        now=time.monotonic()
        session=getattr(self,'presentation_session',None)
        for source,pending in list(self.pending_archives.items()):
            if pending['session']!=session or now-pending['first']>=180:
                del self.pending_archives[source]
        return self.pending_archives.get(key)

    def remember_pending_archive(self,source,viewer):
        key=source['id'];pending=self.pending_archive(key)
        if pending is None:
            pending=self.pending_archives[key]=dict(clock=source['clock'],first=time.monotonic(),
                session=self.presentation_session,viewers=set())
        if pending['clock']==source['clock']:
            pending['viewers'].add(viewer)

    def cameras(self):
        for key,camera in list(self.viewers.items()):
            if not camera.observer_demand():
                camera.observer_ready.set()
                del self.viewers[key]
        self.observer_demand()
        return [self,*self.viewers.values()]

    def viewer(self,key):
        if key is None:return self
        if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{32}',key):
            raise ValueError('Invalid viewer')
        self.cameras()
        if key not in self.viewers:
            if len(self.viewers)>=4:raise ValueError('Too many open views')
            self.viewers[key]=LiveView(self,key)
        return self.viewers[key]

    def camera_for(self,generation):
        for camera in self.cameras():
            if camera.observer and camera.observer['id']==generation:return camera
        raise ValueError('Expired observer')

    def render_demand(self):
        active=[c for c in self.cameras() if c.observer]
        if not active:return None
        # A grip stays with its original solver until released or expired.
        camera=next((c for c in active if c.owns_grip()),None)
        if camera is None:camera=min(active,key=lambda c:c.last_turn)
        camera.last_turn=time.monotonic()
        return camera.render_request()

    def __init__(self,data):
        self.data=data
        data.mkdir(exist_ok=True,parents=True,mode=0o700)
        from training_media import TrainingLibrary
        import training_caption
        self.training=TrainingLibrary(data)
        from mflux_jobs import Jobs
        self.mflux_jobs=Jobs(data)
        if any(j['status'] in ('queued','running','waiting') for j in self.mflux_jobs._records()):self.mflux_jobs.ensure_worker()
        from photo_transform import PhotoJobs
        self.photo_jobs=PhotoJobs(data)
        self.photo_jobs.recover_checkpoint_tests()
        if any(j['status'] in ('queued','running','waiting') for j in self.photo_jobs._records()):self.photo_jobs.ensure_worker()
        self.keys={k:token(data,k) for k in ('owner','phone','renderer','coach')}
        self.play=Setup(data) if data.resolve()==DEFAULT.resolve() and sys.platform=='darwin' else None
        self.portrait = None
        self.portrait_folder=data/'models'
        self.portrait_versions=portrait_catalog(self.portrait_folder)
        try:
            choice=json.loads((self.portrait_folder/'portrait-current.json').read_text())['digest']
            self.portrait_folder=enrolled_portrait(self.portrait_folder,choice,self.portrait_versions)
        except (OSError,ValueError,KeyError,TypeError):
            pass  # Keep the existing, separately enrolled base release.
        model=self.portrait_folder/'portrait.gz'
        manifest=model.with_suffix('.sha256')
        if model.is_file() and manifest.is_file():
            # The private archive includes executable rig code. Only load a
            # release whose digest was enrolled separately on this machine.
            digest=hashlib.sha256(model.read_bytes()).hexdigest()
            if hmac.compare_digest(digest,manifest.read_text().strip()):
                self.portrait=digest
            else:
                print('Portrait integrity check failed. Using prior wardrobe.',flush=True)
        marker=model.with_name('silk.sha256')
        self.silk=bool(self.portrait and marker.is_file() and
                       hmac.compare_digest(self.portrait,marker.read_text().strip()))
        marker=model.with_name('lips.sha256')
        lip_rig=bool(self.silk and marker.is_file() and
                     hmac.compare_digest(self.portrait,marker.read_text().strip()))
        self.world=World(data/'room.sqlite',portrait=bool(self.portrait),silk=self.silk,lip_rig=lip_rig,motion_rig=self.portrait,native_contact=True)
        with self.world.lock,self.world.db:view_capture.init(self.world.db)
        roll.cleanup_cancelled(self.world,data)
        self.world.capture_metadata=lambda:dict(physicalCapture=True,portraitDigest=self.portrait,models=[x for x in OUTFITS if (self.data/'models'/(x+'.glb')).is_file()])
        if self.silk: motor.enroll(self.world,data/'motor-seed.json',self.portrait)
        self.epoch=0
        from presentation_diagnostics import PresentationDiagnostics
        self.presentation_diagnostics=PresentationDiagnostics()
        self.renderer_progress=RendererProgress()
        self.work_progress=self.world.renderer_progress=PhysicalWorkProgress()
        self.stop=threading.Event()
        self.local_renderer_retired=threading.Event()
        self.execution_candidate=self.execution=None
        self.execution_thread=None
        self.screen=self.eye=None
        self.frame=self.world.frame_jpeg
        self.screen_view=None
        self.phone_ready=threading.Event()
        from owner_android_display import OwnerAndroidDisplay
        self.owner_android_display=OwnerAndroidDisplay()
        self.owner_touch=OwnerTouch()
        self.owner_raw_touch=OwnerRawTouch()
        self.screen_at=self.eye_at=0
        self.eye_revision=None
        super().__init__(self)
        self.viewers={}
        self.pending_archives={}
        self.observer_at=0
        self.studio_after=time.monotonic()+45
        # One owner, one live grasp. Keep a start, the latest destination
        # and a release until the renderer polls. Never journal pointer data.
        self.fabric=[]
        self.fabric_seq=0
        self.fabric_until=0
        self.fabric_hit=None
        self.fabric_look=None
        self.brain={'status':'off'}
        from resident_priority import Priority
        self.model_priority=Priority()
        self.brain['modelWorkPriority']=self.model_priority.snapshot()
        from thought_budget import SharedContext
        self.thought_budget=SharedContext(lambda state:self.brain.update(resourceBudget=state),self.stop,lambda:self.training.priority.is_set() or self.model_priority.captions)
        self.training.caption_stop=self.stop
        self.training.owner_caption_priority=lambda:self.model_priority.snapshot()['enabled']
        self.training.captioner=lambda image,context,prompt: training_caption.describe(self,image,context,prompt,priority=self.training.active_caption_priority)
        from rented_caption import Captions
        self.rented_captions=Captions(self)
        self.training._start_caption_worker()
        self.sensing=False
        self.rig='waiting'
        self.cycle=None
        resident_sleep.configure(self)
    def sense_ready(self):
        if not self.sensing:return
        w=self.world
        # Allow the enrolled model to warm up once. During normal operation
        # never wait on a camera, and never block another activity or input.
        end=time.monotonic()+(3 if getattr(w,'fit_samples',0) else 14)
        while not self.stop.is_set():
            with w.lock:
                now=time.time()
                if w.s['paused'] or (w.fit.fresh(w.s,now) and
                        appearance.hair(w,now)['status']=='measured'):
                    return
            if time.monotonic()>=end:return
            self.stop.wait(.08)

    def select_portrait(self,decision,now):
        # The owner initiates a reversible model selection. It does not
        # change resident goals, messages, expression, clothing or learned
        # skills. Switch only at a quiet boundary, never during a capture,
        # movement or a physical clothing adjustment.
        if set(decision)!={'action','digest'} or decision['action']!='select_portrait':
            raise ValueError('Choose an enrolled resident model')
        digest=decision['digest'];models=self.data/'models'
        folder=enrolled_portrait(models,digest,self.portrait_versions)
        if digest==self.portrait:
            return dict(ok=True,digest=digest,roomRevision=self.world.s['roomRevision'])
        w=self.world
        if not (self.silk and w.s.get('silk') and w.s.get('lipRig')):
            raise ValueError('Resident rig is unavailable')
        activity=w.s.get('activity') or {}
        if activity and activity.get('action') not in ('wait','sleep'):
            raise ValueError('Wait for the current movement or capture to finish')
        t=w.s.get('phoneTask') or {}
        if t.get('pendingSubmission') or self.fabric or w.fit.held:
            raise ValueError('Wait for the current interaction to finish')
        # A stale renderer cannot contribute body/fit feedback after a swap.
        # Keep the live underlying Room state, retire old observations only.
        with w.db:
            save_portrait_choice(models,digest)
            self.portrait_folder=folder;self.portrait=digest
            w.s['motionRig']=digest
            import physical_state
            physical_state.discontinuity(w.s,relocate=True)
            w.articulation_observation=None
            self.epoch+=1;self.frame=self.eye=None;self.eye_at=0;self.eye_revision=None;self.eye_material=None
            self.rig='Loading selected model'
            w.s['roomRevision']=uuid.uuid4().hex
            w.frame_seen=w.frame_action=w.frame_recipe=w.frame_jpeg=None
            w.fit.cancel(now)
            w.fit=type(w.fit)(w.fit.history)
            w.persist()
        return dict(ok=True,digest=digest,roomRevision=w.s['roomRevision'])

    def display(self,now):
        ui=self.world.device.current(now)
        if self.world.device.session_managed and not self.world.device.live_observation():return None
        budget=ANDROID_FRAME_SECONDS if (ui or {}).get('device')=='play' else 12
        if self.screen and now-self.screen_at<budget and not (ui or {}).get('stale'):
            if not self.screen_view or (ui and self.screen_view==ui['view'] and not ui['sensitive']):
                return self.screen
        return None

    # The caller holds world.lock. A blank view means the renderer used no
    # Android texture. A textured frame must still match the current safe UI.
    def observer_safe(self,revision,view):
        return revision==self.world.s['roomRevision'] and (
            not view or (view==self.screen_view and self.display(time.time()) is not None))

    def look(self):
        s=self.world.s
        return (s['roomRevision'],s['outfit'])

    def fitting(self):
        # This runs at display cadence. A full World.snapshot also builds
        # Android evidence, cognition choices and the movement catalog.
        # Only a changing outfit or a composite sequence needs a sample.
        with self.world.lock:
            s=self.world.s
            activity=s.get('activity') or {}
            if not activity.get('phases') and activity.get('action')!='change':
                return s['outfit']
            at=s['pauseTime'] if s['paused'] and not activity.get('manualRoomCommand') else time.time()
            state=sample(s,at)
        if state.get('motor',{}).get('layer'):
            return state['target'] if state['motor']['incoming'] else state['outfit']
        if state['action']=='change' and state['progress']>=.55:
            return state['target']
        return state['outfit']

    def drop_fabric(self):
        dermis=bool(self.fabric and self.fabric[0].get('tool')=='dermis')
        self.fabric=[]
        self.fabric_hit=None
        self.fabric_until=0
        if not dermis and self.world.fit.held:
            self.world.fit.held=False
            self.world.fit.release(time.time())

    def handle_fabric(self,cmd,report=False):
        self.cameras()
        key=self.fabric[0]['observer'] if report and self.fabric else cmd.get('observer')
        camera=self.camera_for(key)
        current=camera.observer
        if not self.silk or not current or current['lens'] not in ('room','follow'):
            raise ValueError('No active fabric view')
        start=self.fabric[0] if self.fabric else None
        if not report and cmd.get('phase')=='contrast':
            if cmd.keys()!={'phase','observer','enabled'} or type(cmd.get('enabled')) is not bool or cmd['observer']!=current['id']:
                raise ValueError('Invalid skin inspection view')
            camera.dermis_contrast=cmd['enabled']
            if cmd['enabled']:current['dermisContrast']=True
            else:current.pop('dermisContrast',None)
            return
        if report:
            fields={'seq','hit','id'}
            if 'dermis' in cmd:
                detail=cmd['dermis']
                if (not start or start.get('tool')!='dermis' or not isinstance(detail,dict) or detail.keys() not in ({'normalMm','sites'},{'normalMm','sites','dragXmm','dragYmm'},{'normalMm','sites','dragXmm','dragYmm','surfaceMm','requestedMm'}) or any(type(detail[k]) not in (float,int) or not math.isfinite(detail[k]) for k in ('dragXmm','dragYmm','surfaceMm','requestedMm') if k in detail) or type(detail['normalMm']) not in (float,int) or not math.isfinite(detail['normalMm']) or type(detail['sites']) is not int or detail['sites']<=0):
                    raise ValueError('Invalid tissue response')
                fields.add('dermis')
            if (cmd.keys()!=fields or type(cmd['hit'])!=bool
                or type(cmd['seq'])!=int or not start or cmd['seq']!=start['seq']
                or cmd['id']!=start['id']):
                raise ValueError('Unknown grip')
            self.fabric_hit=dict(cmd)
            return
        fields={'phase','x','y','id','observer'}
        if cmd.get('tool')=='dermis':fields.add('tool')
        if cmd.get('phase')=='start':
            fields.add('pose')
            if cmd.get('tool')=='dermis' and 'strength' in cmd:
                if type(cmd['strength']) not in (int,float) or not math.isfinite(cmd['strength']) or cmd['strength']<=0:
                    raise ValueError('Invalid dermis load multiplier')
                fields.add('strength')
            if cmd.get('tool')=='dermis' and 'mode' in cmd:
                if cmd['mode'] not in ('pull','push'):raise ValueError('Invalid dermis drag mode')
                fields.add('mode')
        if (cmd.keys()!=fields
                or cmd['phase'] not in ('start','move','end')
                or current['id']!=cmd['observer']
                or not isinstance(cmd['id'],str) or not re.fullmatch('[a-f0-9]{32}',cmd['id'])
                or any(type(cmd[k]) not in (float,int) or not -1<=cmd[k]<=1 for k in ('x','y'))):
            raise ValueError('Invalid fabric gesture')
        if cmd['phase']=='start':
            # The visible solver decides whether a requested material is
            # present. Changing clothes does not make room textiles disappear.
            # Steering retains the last JPEG while its replacement is in
            # flight. A pick must refer to the camera that drew those pixels.
            if (not camera.observer_frame or camera.observer_presentation is not None or not camera.observer_pose or
                    cmd['pose']!=camera.observer_pose or
                    json.loads(camera.observer_pose)!=camera_pose(current) or
                    self.fitting()!=camera.observer_outfit or
                    (start and cmd['id']==start['id'])):
                raise ValueError('Expired clothing pick')
            self.drop_fabric()
            self.fabric_look=self.look()
            if cmd.get('tool')!='dermis':
                self.world.fit.cancel(time.time())
                a=self.world.s['activity']
                if a and 'fitDelta' in a:
                    with self.world.db: self.world.finish(time.time(),'Viewer took the fabric')
        elif not start or cmd['id']!=start['id'] or cmd.get('tool')!=start.get('tool') or self.fabric[-1]['phase']=='end':
            raise ValueError('Expired clothing grip')
        elif cmd['phase']=='move':
            del self.fabric[1:]
        self.fabric_seq+=1
        if cmd.get('tool')!='dermis':self.world.fit.release(time.time())
        self.fabric.append(dict(cmd,seq=self.fabric_seq))
        self.fabric_until=time.monotonic()+3

    def clock(self):
        export_at=0
        while not self.stop.wait(.05):
            self.world.tick(time.time())
            if self.observer or self.viewers:
                with self.world.lock: self.cameras()
            if time.monotonic()>=export_at:
                with self.world.lock: self.world.vault.export()
                export_at=time.monotonic()+4
    def wait_for_camera(self,started):
        # Avoid two concurrent cold loads of the private rig. Let queued
        # exports run even if the camera is unavailable for a long time.
        if time.monotonic()-started>=150:return False
        with self.world.lock:
            if self.world.frame_seen is None:return True
            return any(time.monotonic()<v.observer_until and v.observer_frame is None
                       for v in [self,*self.viewers.values()])

    def camera_busy(self,*,running=False):
        # An open socket renews studio_after on every poll. Permit a start
        # once all active feeds have delivered fresh frames for 15 seconds.
        with self.world.lock:
            now=time.monotonic()
            if not running and now>=self.studio_after:return False
            live=[c for c in self.cameras() if now<c.observer_until]
            if running:
                return any(now-max(c.observer_since,c.last_observed)>5 for c in live)
            return not live or any(c.healthy_since is None or now-c.last_observed>2
                or now-max(c.healthy_since,c.observer_since)<15 for c in live)

    def develop_offline(self):
        started=time.monotonic()
        while self.wait_for_camera(started):
            if self.stop.wait(1):return
        if not self.stop.is_set():studio.worker(self.world,self.data,self.stop,self.camera_busy)

    def restart_camera(self,launched,now,pid=None):
        # Frame age indicates stale observation, not necessarily failed work.
        if self.work_progress.alive(launched,now):return False
        last=max(self.world.frame_seen or 0,(0 if (getattr(self,"eye_material",None) or {}).get("sourceId") else self.eye_at),self.observer_at)
        cold=not last or last<launched
        horizon=150 if cold else 65
        expired=now-(launched if cold else last)>horizon
        progress=getattr(self,'renderer_progress',None)
        if expired and pid is not None and progress and progress.preserve(pid,now,horizon):
            return False
        return expired

    def monitor(self,port):
        self.local_renderer_retired.clear()
        exe=os.environ.get('CHROME') or (str(CHROME) if CHROME.exists() else shutil.which('chromium') or shutil.which('google-chrome'))
        if not exe:
            print('Chrome missing. No eye or camera service.',flush=True)
            self.local_renderer_retired.set()
            return
        while not self.stop.is_set() and getattr(self.world,'execution_service',None) is None:
            session=uuid.uuid4().hex
            self.renderer_progress.begin(session)
            self.presentation_session=session
            self.presentation_source_pin=None
            self.work_progress.reset()
            self.presentation_diagnostics.begin(session)
            addr='http://127.0.0.1:%d/#render='%port+self.keys['renderer']+'&renderSession='+session
            # A surviving child from a previous release must not own the
            # new renderer's singleton lock or inherit the new tab.
            profile=tempfile.mkdtemp(prefix='render-session-',dir=self.data)
            args=[exe,'--headless=new','--enable-gpu','--no-first-run','--no-default-browser-check',
                  '--disable-popup-blocking','--disable-background-timer-throttling','--disable-renderer-backgrounding',
                  '--disable-backgrounding-occluded-windows','--disable-sync','--disable-extensions',
                  '--user-data-dir='+profile,addr]
            proc=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            launched=time.time()
            try:
                while not self.stop.wait(4) and proc.poll() is None:
                    if getattr(self.world,'execution_service',None) is not None or self.restart_camera(launched,time.time(),proc.pid):break
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try: proc.wait(6)
                    except subprocess.TimeoutExpired: proc.kill();proc.wait()
                shutil.rmtree(profile,ignore_errors=True)
            if getattr(self.world,'execution_service',None) is not None:break
            self.stop.wait(5)
        self.local_renderer_retired.set()

class Server(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=32
    def __init__(self,resident,port):
        self.resident=resident
        super().__init__(('127.0.0.1',port),Handler)
        from native_contact_sparse import NativeSparse
        self.native_contact=NativeSparse(Path(resident.data)/'native-contact-cache')
    def server_close(self):
        session=getattr(self.resident,'textile_sessions',None)
        try:
            if session:session.close()
        finally:
            try:self.native_contact.close()
            finally:super().server_close()

# Play captures and the server share a host clock. Never substitute the time
# of an owner read, a heartbeat, or a delayed upload for a capture timestamp.
ANDROID_FRAME_SECONDS = 5.0


def android_observation(state, jpeg, received, previous):
    captured = state.get('capturedAt', received)  # pre-upgrade bridge
    sequence = state.get('frameSequence')
    if (type(captured) not in (float, int) or not math.isfinite(captured) or captured <= 0
            or captured > received + .1 or (sequence is not None and
            (type(sequence) is not int or sequence < 1))):
        raise ValueError('Invalid Android capture clock')
    if previous and previous[0] == state.get('bridgeInstance'):
        _, last, stamp = previous
        # For a sequenced native stream, estimates can move backwards
        # after a clock correction. Sequence is authoritative for ordering;
        # legacy unsequenced frames retain the wall-clock check.
        if (sequence <= last if sequence is not None and last is not None else captured < stamp):
            return None
    state.update(capturedAt=captured, receivedAt=received)
    if not jpeg or received - captured >= ANDROID_FRAME_SECONDS:
        jpeg = b''
        if state.get('blocked') in ('authentication','private') or state.get('captureState')=='locked':
            state.setdefault('captureState','protected')
        else:
            # Neither old controls nor a receipt on an empty packet prove
            # the outcome of a gesture. Preserve pending work for recovery.
            state.update(nodes=[], sensitive=True, blocked='unavailable', canReplace=False,
                         captureState='transition' if state.get('captureState')=='transition' else 'unavailable')
            if received-captured>=ANDROID_FRAME_SECONDS:state.pop('afterReceipt',None)
    else:
        state['captureState']='current'
    return jpeg


def android_display(service, now, *, owner=False):
    """Called under world.lock. Stale pixels remain only on the owner's canvas."""
    w=service.world
    ui=w.device.current(now) or {}
    blocked=ui.get('blocked') or ''
    locked=ui.get('captureState')=='locked'
    protected=locked or bool(ui.get('sensitive') and blocked!='unavailable')
    frame=None if protected or blocked or ui.get('stale') else service.display(now)
    view=service.screen_view if frame else None
    if view and view != ui.get('view'):
        frame=view=None
    captured=service.screen_at if frame else None
    budget=ANDROID_FRAME_SECONDS if ui.get('device')=='play' else 12
    meta=dict(android=True, at=now, view=view, capturedAt=captured,
              validFor=max(0,captured+budget-now) if frame else 0,
              waiting=not bool(frame), stale=not bool(frame), sensitive=protected,
              blocked='locked' if locked else blocked or ('' if frame else 'unavailable'),
              captureState=ui.get('captureState','current') if frame or protected else
                           ('transition' if ui.get('captureState')=='transition' else 'unavailable'))
    if frame:
        meta.update({k:ui[k] for k in ('width','height','rotation','frameSequence','receivedAt','package') if k in ui})
        meta['busy']=bool(w.device.manual or w.device.await_next)
        if getattr(service,'android_timings',None):meta['timing']=service.android_timings
    if owner and getattr(service,'owner_android_display',None):
        return service.owner_android_display.choose(meta,frame,now,bool(w.device.manual or w.device.await_next))
    return meta,frame


def android_packet(meta,frame):
    data=frame or b''
    head=json.dumps(meta,separators=(',',':')).encode()
    return struct.pack('!II',4+len(head)+len(data),len(head))+head+data


def android_headers(meta):
    keys={'capturedAt':'X-Captured-At','width':'X-Display-Width','height':'X-Display-Height',
          'rotation':'X-Rotation','validFor':'X-Android-Valid-For','blocked':'X-Android-Blocked'}
    return {name:str(meta[key]) for key,name in keys.items() if meta.get(key) not in (None,'')}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def reply(self,status=200,payload=None,mime='application/json',view=None,observer=None,pose=None,presentation=None,capture_source=None,headers=None):
        result=payload if isinstance(payload,bytes) else json.dumps(payload if payload is not None else {'ok':True}).encode()
        self.send_response(status)
        for k,v in [('Content-Type',mime),('Content-Length',str(len(result))),('Cache-Control','no-store'),
                    ('X-Content-Type-Options','nosniff'),('Referrer-Policy','no-referrer'),
                    ('Content-Security-Policy',"default-src 'self'; script-src 'self' blob: 'wasm-unsafe-eval' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob:; connect-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; worker-src 'self' blob:")]:
            self.send_header(k,v)
        for k,v in (headers or {}).items():self.send_header(k,v)
        if view: self.send_header('X-View',view)
        if observer: self.send_header('X-Observer',observer)
        if pose: self.send_header('X-Observer-Pose',pose)
        if observer and mime=='image/jpeg':
            receipt=dict(presentation or {})
            if capture_source:receipt['captureSource']=capture_source
            self.send_header('X-Accepted-Presentation',json.dumps(receipt or None,separators=(',',':')))
        self.end_headers()
        self.wfile.write(result)
    def body(self,limit=16384):
        n=int(self.headers.get('Content-Length',-1))
        if n<1 or n>limit: raise ValueError('body length')
        raw=self.rfile.read(n)
        if len(raw)!=n: raise ValueError('incomplete message')
        return raw
    def data(self,limit=16384,*,renderer_gzip=False):
        raw=self.body(limit)
        encoding=self.headers.get('Content-Encoding','identity').lower()
        if renderer_gzip and encoding=='gzip':
            import gzip,io,zlib
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:raw=stream.read(limit+1)
            except (OSError,EOFError,zlib.error) as e:raise ValueError('invalid compressed renderer telemetry') from e
            if len(raw)>limit:raise ValueError('decoded renderer message exceeds renderer resource envelope')
        elif renderer_gzip and encoding!='identity':raise ValueError('unsupported renderer content encoding')
        obj=json.loads(raw)
        if type(obj)!=dict: raise ValueError('object required')
        json.dumps(obj,ensure_ascii=False).encode()
        return obj
    def file(self,root,name):
        file=(root/name).resolve()
        if root.resolve() not in file.parents or not file.is_file():
            return self.reply(404,{'error':'missing file'})
        return self.reply(200,file.read_bytes(),mimetypes.guess_type(name)[0] or 'application/octet-stream')
    def media(self,w,uid,part,verb):
        with w.lock:
            if verb=='POST' and part=='cancel':
                if self.data()!={}:raise ValueError('Invalid cancellation')
                with w.db:cancelled=roll.cancel(w.db,uid)
                if not cancelled:
                    current=w.db.execute('SELECT status FROM renders WHERE id=?',(uid,)).fetchone()
                    if current is None:return self.reply(404)
                    return self.reply(409,dict(error='Capture is no longer queued',status=current['status']))
                roll.cleanup_cancelled(w,self.server.resident.data,uid)
                return self.reply(200,dict(id=uid,status='cancelled'))
            if verb=='POST' and part=='prioritize':
                if self.data()!={}:raise ValueError('Invalid render priority')
                with w.db:ok=roll.prioritize(w.db,uid)
                if not ok:return self.reply(409,dict(error='Only a queued render can move to the front'))
                return self.reply(200,roll.progress(w.db,self.server.resident.data,[roll.items(w.db,uid)])[0])
            if verb=='POST' and part=='delete':
                spec=self.data()
                if set(spec)-{'variant'}:raise ValueError('Invalid capture deletion')
                with w.db:variant,deleted=roll.delete_variant(w.db,uid,spec.get('variant'))
                if not deleted:return self.reply(404,dict(error='Capture not found'))
                remaining=roll.items(w.db,uid)
                if remaining is None:
                    self.server.resident.photo_jobs.remove_result(uid)
                roll.cleanup_cancelled(w,self.server.resident.data,uid)
                return self.reply(200,dict(id=uid,status='deleted',variant=variant,captureRemoved=remaining is None))
            item=roll.items(w.db,uid)
            if not item:return self.reply(404)
            self.server.resident.photo_jobs.enrich(w.db,[item])
            if verb=='POST' and part=='prompt':
                if item['kind'] not in ('photo','video'):raise ValueError('Choose a capture')
                return self.reply(200,self.server.resident.photo_jobs.save_prompt(self.data()))
            if verb=='POST' and part=='transform-caption-reference':
                spec=self.data()
                if set(spec)!={'jobId','referenceJobId'}:raise ValueError('Choose comparison and reference jobs')
                jobs=self.server.resident.photo_jobs
                if jobs.read(spec['jobId']).get('sourceCaptureId')!=uid:raise ValueError('Choose a job for this capture')
                return self.reply(200,jobs.describe(jobs.use_comparison_caption(spec['jobId'],spec['referenceJobId'])))
            if verb=='POST' and part=='transform-local':
                spec=self.data()
                if set(spec)!={'jobId'}:raise ValueError('Choose waiting photo')
                jobs=self.server.resident.photo_jobs
                return self.reply(200,jobs.describe(jobs.resume_photo_local(spec['jobId'],uid)))
            if verb=='POST' and part=='transform-rent':
                spec=self.data()
                if set(spec)!={'jobId','requestId'}:raise ValueError('Choose an existing waiting photo')
                jobs=self.server.resident.photo_jobs
                return self.reply(200,jobs.describe(jobs.request_photo_rental(spec['jobId'],uid,spec['requestId'])))
            if verb=='POST' and part=='transform-resume':
                spec=self.data()
                if set(spec)!={'jobId'}:raise ValueError('Choose the existing rented video test')
                jobs=self.server.resident.photo_jobs
                return self.reply(200,jobs.describe(jobs.resume_rented_video(spec['jobId'],uid)))
            if verb=='POST' and part=='transform':
                jobs=self.server.resident.photo_jobs
                return self.reply(200,jobs.describe(jobs.manual_transform(w.db,uid,self.data(),video=item["kind"]=="video")))
            if verb=='GET' and part=='controls' and parse_qs(urlsplit(self.path).query).get('variant')==['raw']:
                if item.get('variant')!='view-capture' or not item['variants']['raw']:return self.reply(404)
                raw=roll.gallery(self.server.resident.data)/(uid+('.controls.zip' if item.get('rawOnly') else '.raw.controls.zip'))
                if not raw.is_file() or raw.is_symlink():return self.reply(404)
                return self.reply(200,raw.read_bytes(),'application/zip')
            if verb=='GET' and part=='raw':
                if not item['variants']['raw'] or item['kind']!='photo':return self.reply(404)
                row=w.db.execute('SELECT image FROM photos WHERE id=?',(uid,)).fetchone()
                return self.reply(200,row[0],'image/jpeg') if row and row[0] else self.reply(404)
            if verb=='POST' and part=='retry':
                if self.data()!={}:raise ValueError('Invalid retry')
                import auto_media_pipeline
                with w.db:
                    if not auto_media_pipeline.retry(w.db,self.server.resident.data,uid):roll.retry(w.db,uid)
                return self.reply()
            if verb!='GET':return self.reply(403)
            if not part:
                roll.progress(w.db,self.server.resident.data,[item])
                if item.get('variant')=='photorealistic' and item.get('status')=='ready':
                    import inference_provenance as provenance
                    item['inferenceProvenance']=provenance.result_details(w.db,self.server.resident.data,item)
                if item['kind'] in ('photo','video'):
                    item['transformOptions']=self.server.resident.photo_jobs.options()
                    item['sharedImportedLoras']=self.server.resident.photo_jobs.external_loras.settings()['importedLoras']
                    item['checkpointOptions']=self.server.resident.photo_jobs.checkpoint_options()
                    item['imagePrompt']=self.server.resident.photo_jobs.prompt_settings()
                    item['controlOptions']=self.server.resident.photo_jobs.control_options(item)
                    if item['kind']=='video':item['videoOptions']=self.server.resident.photo_jobs.video_options(w.db,item)
                return self.reply(200,item)
            if part=='preview' and (item['status']!='ready' or item.get('renderedDeleted')):
                if item.get('renderedDeleted') and item['kind']=='video':return self.reply(404)
                row=w.db.execute('SELECT image FROM photos WHERE id=?',(uid,)).fetchone()
                return self.reply(200,row[0],'image/jpeg') if row and row[0] else self.reply(404)
        if item.get('renderedDeleted'):return self.reply(404)
        if part not in ('preview','master','controls') or item['status']!='ready':return self.reply(404)
        if part=='controls' and not item.get('controlData'):return self.reply(404)
        path=roll.control_path(self.server.resident.data,item) if part=='controls' else roll.path(self.server.resident.data,item,part=='preview')
        if not path.is_file() or path.is_symlink():return self.reply(404)
        self.connection.settimeout(120)
        with path.open('rb') as src:
            self.send_response(200)
            self.send_header('Content-Type','application/zip' if part=='controls' else 'video/mp4' if path.suffix=='.mp4' else 'image/jpeg')
            self.send_header('Content-Length',str(os.fstat(src.fileno()).st_size))
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Cache-Control','private, no-store')
            self.end_headers()
            shutil.copyfileobj(src,self.wfile)
    def post_message(self,w,role,now):
        obj=self.data()
        if set(obj)!={'id','text'}:raise ValueError('Use only id and text')
        # The original coaching client used the owner endpoint and a
        # dedicated delivery namespace. A retry must retain its true source.
        nonce=obj['id']
        if role=='owner' and isinstance(nonce,str) and nonce.startswith(COACH_PREFIXES):
            role='coach'
        uid=w.inbox(obj['text'],nonce,now,sender=role)
        return self.reply(200,dict(id=uid,sender=role))

    def stream_headers(self,timeout):
        self.close_connection=True
        self.connection.settimeout(timeout)
        self.send_response(200)
        self.send_header('Content-Type','application/x-room-stream')
        self.send_header('Cache-Control','private, no-store, no-transform')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Connection','close')
        self.end_headers()

    def encode_observer(self,service):
        # Renderer-only loopback upload. Never relay raw RGBA to a client.
        h=self.headers
        if any(len(h.get_all(k,[]))!=1 for k in ('Content-Type','X-Video-Key','X-Video-Width',
               'X-Video-Height','X-View','X-Observer-Outfit')) or h['X-View']:
            raise ValueError('Invalid native frame')
        width,height=int(h['X-Video-Width']),int(h['X-Video-Height'])
        if min(width,height)<2 or max(width,height)>1280 or width%2 or height%2:
            raise ValueError('Invalid native dimensions')
        data=self.body(4*width*height)
        if len(data)!=4*width*height:raise ValueError('Short native frame')
        lock=service.world.lock
        with lock:
            camera=service.camera_for(h['X-Observer'])
            session=camera.rtc
            if (not session or not session.get('native') or session['key']!=h['X-Video-Key']
                    or session['revision']!=h['X-Room-Revision'] or session['outfit']!=h['X-Observer-Outfit']):
                raise ValueError('Expired native stream')
            active=session.get('encoder')
        if active is None:
            def emit(seq,intra,frame):
                with lock:
                    camera.observer_demand()
                    if camera.rtc is session:
                        session['avc'].put(seq,intra,frame)
            try:candidate=observer_encoder.Encoder(width,height,emit)
            except OSError as exc:raise ValueError('Native encoder unavailable') from exc
            with lock:
                if camera.rtc is session and not session.get('encoder'):
                    session['encoder']=active=candidate
                    session['size']=(width,height)
            if active is None:
                candidate.close()
                raise ValueError('Native stream replaced')
        if session['size']!=(width,height) or not active.submit(data):
            raise ValueError('Encoder stopped or viewport changed')
        return self.reply(200,{'framesEncoded':session['avc'].seq})

    def avc_stream(self,camera,controls,session):
        """The owner control stream and its renewal remain independent of video."""
        service=self.server.resident
        relay=session['avc']
        identity={k:controls[k] for k in ('id','key','revision','outfit')}
        renderer=service.keys['renderer']
        self.stream_headers(2)
        while not service.stop.is_set():
            with service.world.lock:
                current=camera.observer_demand()
                if (camera.rtc is not session or service.viewers.get(controls['viewer']) is not camera
                        or not current or current['id']!=identity['id'] or current['lens'] not in ('room','follow')
                        or renderer!=service.keys.get('renderer')
                        or self.headers['Authorization']!='Bearer '+service.keys.get('owner','')):
                    return
                packet=relay.take()
            if packet is None:
                relay.ready.wait(.1)
                continue
            seq,intra,frame=packet
            meta=json.dumps(dict(identity,seq=seq,keyFrame=intra),separators=(',',':')).encode()
            self.wfile.write(struct.pack('!II',4+len(meta)+len(frame),len(meta))+meta+frame)
            packet=frame=None

    def live_stream(self,camera,token,seconds):
        """Only the newest safe JPEG. No queued images, never block the world on I/O."""
        self.stream_headers(5)
        service=self.server.resident
        w=service.world
        heartbeat=0
        seq=0
        sent=last_context=None
        sent_at=-float('inf')
        end=time.monotonic()+seconds
        while not service.stop.is_set() and time.monotonic()<end:
            with w.lock:
                demand=camera.observer_demand()
                if not demand or camera.stream_token!=token:return
                # A connected viewer has no reason to repost an unchanged camera.
                now=time.monotonic()
                camera.observer_until=now+8
                service.studio_after=max(service.studio_after,now+15)
                ready=camera.observer_ready
                frame=camera.observer_frame
                ctx=camera.observer_context
                ctx_key=(demand['id'],w.s['roomRevision'],ctx[2] if ctx else None)
                # A still scene must renew the authorized client image too.
                # Unchanged pixels can acquire or lose physical pick authority.
                delivery=(camera.frame_cursor,camera.observer_pose,camera.observer_presentation,camera.observer_capture_source)
                fresh=bool(frame and (sent!=delivery or now-sent_at>=3))
                if fresh or ctx_key!=last_context or now>=heartbeat:
                    seq+=1
                    meta=dict(seq=seq,id=demand['id'] if ctx else None,lens=demand['lens'],
                              revision=w.s['roomRevision'],view=ctx[2] if ctx else '',
                              pose=camera.observer_pose if ctx else None,waiting=not fresh)
                    if ctx and camera.observer_presentation is not None:meta['presentation']=camera.observer_presentation
                    if ctx and camera.observer_capture_source is not None:meta['captureSource']=camera.observer_capture_source
                    if fresh:
                        sent=delivery
                        sent_at=now
                        jpeg=frame[3]
                    else:
                        jpeg=b''
                        if frame:meta['current']=True
                        if ctx and not ctx[2] and camera.observer_window==90:
                            meta['stillFor']=max(0,min(15000,int(1000*(90-(now-ctx[0])))))
                    last_context=ctx_key
                    if not ctx or now-ctx[0]>=1.5:
                        if not fresh and not (ctx and camera.observer_presentation is not None):
                            meta['motion']=live_motion(w.s)
                        heartbeat=now+1/7
                    else:
                        heartbeat=min(now+1,ctx[0]+1.5)
                else:
                    meta=None
            if meta is not None:
                head=json.dumps(meta,separators=(',',':')).encode()
                self.wfile.write(struct.pack('!II',4+len(head)+len(jpeg),len(head))+head+jpeg)
                jpeg=frame=None
            ready.wait(max(.005,min(.25,heartbeat-time.monotonic(),end-time.monotonic())))

    def android_stream(self):
        """Publish only the latest matched screenshot. Never hold world.lock for I/O."""
        self.close_connection=True
        self.connection.settimeout(5)
        self.send_response(200)
        self.send_header('Content-Type','application/x-room-stream')
        self.send_header('Cache-Control','private, no-store, no-transform')
        self.send_header('Connection','close')
        self.end_headers()
        service=self.server.resident
        w=service.world
        end=time.monotonic()+240
        last=None
        heartbeat=0
        while not service.stop.is_set() and time.monotonic()<end:
            with w.lock:
                ready=service.phone_ready
                now=time.time()
                if getattr(service,'owner_android_display',None):service.owner_android_display.request(now)
                meta,frame=android_display(service,now,owner=True)
                view=meta['view']
                stamp=(view,meta['capturedAt'],meta.get('frameSequence'),meta['blocked'],meta['captureState'],meta.get('unpaired'),meta.get('source'))
                changed=stamp!=last
                if changed and view:
                    import tiktok
                    if meta.get('package') in tiktok.nav.TIKTOK:
                        meta['videoItem']=tiktok.feed.bind(dict(kind='comment'),w.device.ui).get('item')
            if changed or now>=heartbeat:
                data=frame if changed and frame else b''
                self.wfile.write(android_packet(meta,data))
                last=stamp
                heartbeat=now+1
            ready.wait(max(.01,min(1,heartbeat-time.time())))

    def route(self):
        self.connection.settimeout(10)
        service=self.server.resident
        w=service.world
        p=urlsplit(self.path).path
        verb=self.command
        get=verb=='GET'
        if get and p=='/':
            return self.reply(200,owner_page(),'text/html; charset=utf-8')
        if get and p in ('/physical_recovery.js','/capture_contact.js','/capture_material.js','/capture_replay.js','/adaptive_garment.js','/capture_scene.js','/cloud-shorts-pattern.js','/host_checkpoint.js','/host_runtime.js','/ivory-cloud.js','/ivory-pattern.js','/outfit-audit.js','/pattern-sections.js','/sewn-pattern.js','/solved_geometry.js','/textile_occupancy.js','/textile_local_trial.js','/native_contact_client.js','/native_fitted_lower.js','/native_fitted_runtime.js','/native_paired_wardrobe.js','/textile_assembly_manifold.js','/textile_bound_contact.js','/textile_chart_refine.js','/textile_contact_metric.js','/textile_contact_patch.js','/textile_dressing_equilibrium.js','/textile_dressing_seam.js','/textile_global_step.js','/textile_initial_placement.js','/textile_intrinsic_contact.js','/textile_kinematic_surface.js','/textile_metric_audit.js','/textile_refined_render.js','/textile_sewn_embedding.js','/textile_static_contact.js','/textile_transition_embedding.js','/app.js','/textile_remote_client.js','/observer_rtc.js','/observer_scene.js','/compute_contact.js','/body.js','/articulation.js','/body_tactile.js','/bedroom.js','/room.css','/gallery.js','/training.js','/sensenova-ui.js','/room_thread.js','/college_inventory.js','/optics.js',
                         '/motion.js','/hands.js','/objects.json','/textile_mesh.js','/textile_physics.js','/textile_async.js','/textile_attachment_geometry.js','/wardrobe_textiles.js','/textile_shell.js','/textile_contact.js','/textile_presets.js','/textile_shop.js','/textile_view.js','/room_fabric.js','/room_fabric_rest.json','/garments.js','/portrait_hair.js','/hair_pigment.json','/tool_contact.js','/fit.js','/brush.js','/film.js','/view_capture.js'):
            return self.file(HERE/'web',p[1:])
        if get and p.startswith('/three/') and p.endswith('.js'):
            return self.file(HERE/'node_modules'/'three',p[7:])
        if get and p in ('/physical_attention.js','/physical_lod.js','/room_textile_lod.js','/physical_sleep.js'):
            return self.file(HERE/'web',p[1:])
        auth=self.headers.get('Authorization','')
        role=next((k for k,key in service.keys.items() if hmac.compare_digest(auth.encode(),('Bearer '+key).encode())),None)
        if not role: return self.reply(401,{'error':'sign in'})
        now=time.time()
        # Resolve the credential before any camera, model or owner routes.
        # The coach sees shared text only, starting at its first contribution.
        if role=='coach':
            if p!='/api/coach/thread':return self.reply(403,{'error':'chat only'})
            if get:
                with w.lock: thread=w.coach_thread()
                return self.reply(200,thread)
            if verb=='POST':
                return self.post_message(w,'coach',now)
            return self.reply(403,{'error':'not allowed'})
        hosted=getattr(w,'execution_service',None)
        if hosted is not None and role=='renderer' and verb in ('POST','PUT') and p in (
                '/api/physical-recovery-sample','/api/wardrobe-checkpoint',
                '/api/room-material-checkpoint','/api/room-fabric','/api/textiles','/api/appearance',
                '/api/native-contact','/api/textile-local-physical','/api/textile-session','/api/fabric','/api/eye','/api/lens'):
            # A stale former local renderer cannot advance the new owner's
            # physical state. Independent local capture workers retain their
            # own immutable source/output routes.
            return self.reply(409,{'error':'Physical execution authority moved'})
        if p=='/api/execution-handoff' and verb=='POST':
            if role=='owner':
                spec=self.data()
                if spec!={'action':'start'}:raise ValueError('Explicit hosted migration request required')
                if hosted is not None:return self.reply(200,hosted.request())
                candidate=getattr(service,'execution_candidate',None)
                if candidate and candidate.prepare_id:
                    return self.reply(200,dict(status='awaiting-accepted-boundary',id=candidate.prepare_id))
                from execution_service import Service
                candidate=Service(service)
                return self.reply(200,candidate.arm())
            if role=='renderer' and self.client_address[0]=='127.0.0.1':
                candidate=getattr(service,'execution_candidate',None)
                if not candidate:return self.reply(409,{'error':'No pending migration'})
                import execution_host
                return self.reply(200,candidate.accept_origin(self.data(execution_host.LIMIT,renderer_gzip=True),
                    self.headers.get('X-Presentation-Session')))
            return self.reply(403)
        if p=='/api/physical-recovery-sample':
            if role!='renderer' or verb!='POST' or self.client_address[0]!='127.0.0.1':
                return self.reply(403,{'error':'local renderer only'})
            from physical_state import recovery_sample
            from world import sample as sample_physical
            request=self.data()
            with w.lock:result=recovery_sample(w,request,now,sample_physical)
            return self.reply(200,result)
        if p=='/api/physical-progress':
            if role!='renderer' or self.client_address[0]!='127.0.0.1':return self.reply(403)
            if verb=='POST':
                spec=self.data(1024)
                if not spec.get('session') or spec['session']!=getattr(service,'presentation_session',None):
                    return self.reply(409,{'error':'superseded'})
                if type(spec.get('serial')) is not int or spec.get('phase') not in ('wardrobe','simulation',None):
                    return self.reply(400)
                service.work_progress.heartbeat(spec['serial'],spec.get('phase'),time.time())
                return self.reply()
            if not get:return self.reply(405)
            with w.lock:
                # Match sceneVersion's sampled fields, including transitions,
                # without transporting mesh/history or rebuilding choices.
                row=w.scene_progress(now)
                row.update(observer=service.render_demand(),portraitDigest=service.portrait)
            return self.reply(200,row)
        if p=='/api/renderer-progress':
            if role!='renderer' or verb!='PUT' or self.client_address[0]!='127.0.0.1':
                return self.reply(403,{'error':'local renderer only'})
            accepted=service.renderer_progress.record(self.data())
            return self.reply(200,{'accepted':accepted})
        if p=='/api/presentation-status':
            if role!='renderer' or verb!='POST' or self.client_address[0]!='127.0.0.1':
                return self.reply(403,{'error':'local renderer only'})
            try:accepted=service.presentation_diagnostics.record(self.data())
            except ValueError:return self.reply(400,{'error':'invalid presentation diagnostic'})
            return self.reply(200 if accepted else 409,{'accepted':accepted})
        if p=='/api/presentation-source' or re.fullmatch(r'/api/presentation-source/[a-f0-9]{32}',p):
            if role!='renderer' or not get or self.client_address[0]!='127.0.0.1':
                return self.reply(403,{'error':'local renderer only'})
            if self.headers.get('X-Presentation-Session')!=getattr(service,'presentation_session',None) or not self.headers.get('X-Presentation-Session'):
                return self.reply(409,{'error':'presentation authority superseded'})
            with w.lock:
                revision=w.s['roomRevision'];portrait=service.portrait
                if p=='/api/presentation-source':
                    record=resident_eye.latest(w,portrait)
                else:
                    record=capture_refinement.retained(w.db,p.rsplit('/',1)[-1])
                if not record or record.get('roomRevision')!=revision or record.get('portraitDigest')!=portrait:
                    return self.reply(404,{'error':'no matching accepted scene'})
                if p=='/api/presentation-source':service.presentation_source_pin=record['id']
            if p=='/api/presentation-source':
                try:record=resident_eye.legacy_receipt(service.data,record)
                except (ValueError,KeyError,FileNotFoundError):return self.reply(404,{'error':'retained eye authority unavailable'})
                with w.lock:
                    if record.get('physicalEpoch')!=w.s.get('physicalEpoch') or record.get('roomRevision')!=w.s.get('roomRevision'):
                        return self.reply(409,{'error':'retained pose authority superseded'})
                    latest=resident_eye.latest(w,portrait)
                    if not latest or latest['id']!=record['id']:return self.reply(409,{'error':'retained pose superseded'})
                    service.legacy_eye_receipt=record
                if record.get('wardrobeReference'):
                    try:
                        import gzip,hashlib
                        doc=capture_refinement._source_body(service.data,record)
                        raw=json.dumps(doc,allow_nan=False,separators=(',',':')).encode()
                        service.presentation_materialized=(record['id'],gzip.compress(raw,compresslevel=1))
                        record={**record,'materializedBytes':len(raw),'materializedDigest':hashlib.sha256(raw).hexdigest()}
                    except (ValueError,FileNotFoundError):return self.reply(404,{'error':'retained source reference unavailable'})
                return self.reply(200,record)
            # Private immutable archive, never a new solve or user gallery entry.
            path=capture_refinement._path(service.data,record['digest'])
            try:
                if record.get('wardrobeReference'):
                    cached=getattr(service,'presentation_materialized',None)
                    if cached and cached[0]==record['id']:raw=cached[1]
                    else:
                        import gzip
                        doc=capture_refinement._source_body(service.data,record)
                        raw=gzip.compress(json.dumps(doc,allow_nan=False,separators=(',',':')).encode(),compresslevel=1)
                else:raw=path.read_bytes()
            except (FileNotFoundError,ValueError):return self.reply(404,{'error':'accepted scene unavailable'})
            self.connection.settimeout(90)
            return self.reply(200,raw,'application/gzip')
        if p=='/api/presentation-demand':
            if role!='renderer' or verb!='POST' or self.client_address[0]!='127.0.0.1':
                return self.reply(403,{'error':'local renderer only'})
            spec=self.data()
            if spec.get('session')!=getattr(service,'presentation_session',None) or not spec.get('session'):
                return self.reply(409,{'error':'presentation authority superseded'})
            with w.lock:
                active=[camera for camera in service.cameras() if camera.observer]
                # The solver can hold a grip on one camera for an entire
                # transaction. Read-only re-projections have their own turn
                # order and cannot transfer, delay or acquire that grip.
                camera=min(active,key=lambda c:c.last_presentation_turn,default=None)
                if camera:camera.last_presentation_turn=time.monotonic()
                demand=dict(camera.render_request()) if camera else None
                eye_meta=getattr(service,'eye_material',None) or {}
                safe_eye=service.eye and service.observer_safe(service.eye_revision,eye_meta.get('screenView',''))
                current=dict(revision=w.s['roomRevision'],outfit=service.fitting(),
                    eyeSourceId=eye_meta.get('sourceId') if safe_eye else None,
                    portraitDigest=service.portrait,demand=demand,
                    screenView=service.screen_view if service.display(now) is not None else '')
            return self.reply(200,current)
        if p=='/api/native-contact':
            if role!='renderer' or verb!='POST' or self.client_address[0]!='127.0.0.1':
                return self.reply(403,{'error':'local renderer only'})
            from native_contact_sparse import SparseUnavailable,read_packet
            try:
                packet=read_packet(self.rfile,int(self.headers.get('Content-Length','-1')))
                with service.renderer_progress.request(),service.work_progress.request('native contact'):
                    result,_=self.server.native_contact.solve(packet)
            except ValueError:return self.reply(409,{'error':'invalid native contact packet'})
            except SparseUnavailable:return self.reply(503,{'error':'native sparse contact unavailable'})
            return self.reply(200,result,'application/octet-stream')
        if role=='owner' and p=='/api/physics-device' and verb in ('GET','POST'):
            from textile_local_service import physical_preference
            mode=physical_preference(service.data,self.data() if verb=='POST' else None)
            return self.reply(200,dict(mode=mode))
        if p in ('/api/textile-session','/api/textile-local-physical'):
            if role!='renderer' or verb!='POST' or self.client_address[0]!='127.0.0.1':return self.reply(403,{'error':'local renderer only'})
            from textile_session_service import TextileSessions
            with w.lock:
                if not getattr(service,'textile_sessions',None):
                    def gpu_idle():
                        from mflux_jobs import local_image_work_pending
                        with service.model_priority.lock:
                            if service.model_priority.active or service.model_priority.tickets:return False
                        return not (local_image_work_pending(service.data) or service.training.caption_pending())
                    service.textile_sessions=TextileSessions(service.data,HERE,gpu_idle=gpu_idle)
            def valid(q):
                owner=q.get('owner') or {}
                with w.lock:
                    current=getattr(w,"numerical_owner",w.snapshot)(time.time())
                    from physical_state import numerical_owner_mismatches
                    physical=q.get('kind') in ('batch','batch-accepted','local-physical-propose','local-physical-finish')
                    activity=getattr(w,'s',{}).get('activity')
                    mismatches=numerical_owner_mismatches(current,owner,activity,elapsed_required=physical)
                    if mismatches and q.get("kind","").startswith("local-physical-"):q["_ownerMismatch"]=mismatches
                    return not mismatches
            if p=='/api/textile-local-physical':
                physical=service.textile_sessions.physical
                try:limit=physical.payload_limit()
                except (OSError,ValueError,RuntimeError) as e:
                    physical.observed('cpu-fallback',str(e))
                    return self.reply(200,dict(mode='local',reason=str(e)))
                packet=self.data(limit,renderer_gzip=True)
                if getattr(service,"renderer_progress",None):
                    with service.renderer_progress.request(),service.work_progress.request():result=physical.call(packet,valid)
                else:result=physical.call(packet,valid)
                return self.reply(200,result)
            packet=self.data(32*1024*1024,renderer_gzip=True)
            with service.renderer_progress.request(),service.work_progress.request('textile session'):
                result=service.textile_sessions.call(packet,valid)
            return self.reply(200,result)
        if p=='/api/textiles':
            import textiles
            if role=='owner' and verb=='POST':
                spec=self.data()
                with w.lock,w.db:
                    if hosted is not None:return self.reply(200,hosted.submit_control('supply',spec,w.s['roomRevision']))
                    textiles.supply(w.s,spec)
                    w.persist()
                return self.reply(200,{'ok':True})
            if role!='renderer' or verb!='PUT':return self.reply(403,{'error':'renderer only'})
            packet=self.data(32*1024*1024,renderer_gzip=True)
            with w.lock,w.db:
                accepted=textiles.receive(w,packet)
                if accepted:
                    stamp=time.monotonic()
                    if packet.get('settled') or (w.s.get('activity') or {}).get('fabricReceipt') or stamp-getattr(w,'textiles_checkpoint',0)>=2:
                        w.persist()
                        w.textiles_checkpoint=stamp
            return self.reply(200,{'accepted':accepted})
        if p=='/api/wardrobe-checkpoint':
            if role!='renderer' or verb not in ('GET','PUT') or self.client_address[0]!='127.0.0.1':return self.reply(403,{'error':'local renderer only'})
            import wardrobe_checkpoint,material_checkpoint,sqlite3
            if verb=='GET':
                portrait=getattr(service,'portrait',None)
                with w.lock:item=wardrobe_checkpoint.load_current(w,portrait)
                row=wardrobe_checkpoint.decode_current(item)
                if row is not None:
                    with w.lock:
                        if wardrobe_checkpoint.current_marker(w,portrait)!=item[0]:row=None
                return self.reply(200,{'available':row is not None,'checkpoint':row})
            started=time.monotonic();binary=self.headers.get('Content-Type','').split(';')[0]=='application/vnd.biomerte.wardrobe-binary'
            # Cleanup is a separate, optional authenticated renderer handoff.
            # A missing or active archive pin never rejects a physical action.
            clean_session=self.headers.get('X-Presentation-Session')
            clean_pins=self.headers.get('X-Wardrobe-Source-Pins')
            try:cleanup_ready=bool(clean_session and json.loads(clean_pins)==[])
            except (TypeError,ValueError):cleanup_ready=False
            prepared_binary=None
            if binary:
                stream_timing={}
                length=int(self.headers.get('Content-Length',-1))
                packet,prepared_binary=wardrobe_checkpoint.prepare_binary_stream(self.rfile,length,service.data,timing=stream_timing)
                decoded=stream_timing.get('receivedAt',time.monotonic())
                if packet is None:
                    # A malformed envelope may leave unread input. Never
                    # interpret that input as another authenticated request.
                    self.close_connection=True
                    return self.reply(400,{'error':'invalid binary wardrobe checkpoint'})
            else:packet=self.data(wardrobe_checkpoint.LIMIT,renderer_gzip=True);decoded=time.monotonic()
            try:
                raw_timing=packet.pop('clientTiming',{})
                timing_keys={'captureMs','packMs','digestMs','rawBytes','packedBytes','previousAckMs','restoreReadMs','restoreDecodeMs'}
                client_timing={k:v for k,v in raw_timing.items() if k in timing_keys and type(v) in (int,float) and 0<=v<float('inf')} if isinstance(raw_timing,dict) else {}
                if set(packet)-{'revision','physicalEpoch','actionId','wardrobeState','wardrobeRecovery','quilt','workshop','semanticBoundary'}:
                    return self.reply(400,{'error':'invalid wardrobe checkpoint'})
                prepared=prepared_binary if binary else wardrobe_checkpoint.prepare(packet['wardrobeState']) if 'wardrobeState' in packet else None
                if prepared is False:return self.reply(400,{'error':'invalid wardrobe checkpoint content'})
                verified_restore=None
                if isinstance(packet.get('wardrobeRecovery'),dict) and packet['wardrobeRecovery'].get('checkpointDigest'):
                    with w.lock:item=wardrobe_checkpoint.load_current(w,getattr(service,'portrait',None))
                    row=wardrobe_checkpoint.decode_current(item)
                    if row is None:return self.reply(200,{'accepted':False,'sha256':None})
                    verified_restore=(item[0],row)
                verified=time.monotonic()
                from copy import deepcopy
                fields=('activity','quiltSurface','textiles','fabricHold','_materialCheckpoint','_wardrobeCheckpoint','_wardrobeRecovery')
                with w.lock:
                    with w.db:
                        locked=time.monotonic()
                        before={k:deepcopy(w.s[k]) for k in fields if k in w.s}
                        try:
                            accepted=material_checkpoint.receive(w,packet,portrait_digest=getattr(service,'portrait',None),prepared_wardrobe=prepared,verified_restore=verified_restore)
                            if accepted:w.persist()
                            accepted_sha=(w.s.get('_wardrobeCheckpoint') or {}).get('sha256') if accepted else None
                            accepted_patch=((w.s.get('_wardrobeCheckpoint') or {}).get('interactive') or {}).get('patchDigest') if accepted else None
                        except BaseException:
                            for k in fields:
                                if k in before:w.s[k]=before[k]
                                else:w.s.pop(k,None)
                            raise
                    # The new accepted checkpoint and its world boundary are
                    # durable before removing anything. The active renderer
                    # has explicitly closed all archive handoffs. Keep every
                    # current/source/base reference and never let a cleanup
                    # failure turn a successful simulation into rejection.
                    if accepted and accepted_patch and cleanup_ready and clean_session==getattr(service,'presentation_session',None):
                        try:
                            with w.db:obsolete=wardrobe_checkpoint.prune_interactive(w.db)
                            for path in obsolete:path.unlink(missing_ok=True)
                        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error) as error:service.wardrobe_prune_error=type(error).__name__
                committed=time.monotonic()
                timing={'decodeMs':1000*(decoded-started),'contentVerifyMs':1000*(verified-decoded),'lockWaitMs':1000*(locked-verified),'lockCommitMs':1000*(committed-locked)}
                service.wardrobe_checkpoint_timing=dict(accepted=accepted,observedAt=time.time(),kind='restore' if verified_restore is not None else 'binary' if binary else 'full' if prepared is not None else 'reference',server=timing,client=client_timing)
                return self.reply(200,{'accepted':accepted,'sha256':accepted_sha,'patchDigest':accepted_patch,'timing':timing})
            finally:
                wardrobe_checkpoint.discard_prepared(prepared_binary)
        if p=='/api/room-material-checkpoint':
            if role!='renderer' or verb!='PUT' or self.client_address[0]!='127.0.0.1':return self.reply(403,{'error':'local renderer only'})
            import material_checkpoint
            packet=self.data(32*1024*1024+128*1024,renderer_gzip=True)
            with w.lock,w.db:
                accepted=material_checkpoint.receive(w,packet,portrait_digest=getattr(service,'portrait',None))
                if accepted:w.persist()
            return self.reply(200,{'accepted':accepted})
        if p=='/api/room-fabric':
            if role!='renderer' or verb!='PUT':return self.reply(403,{'error':'renderer only'})
            import room_fabric
            packet=self.data(128*1024)
            with w.lock,w.db:
                ok=room_fabric.receive(w,packet)
                if ok:
                    # Periodic passive settling survives a renderer or server restart.
                    # This is a write cadence only, not a deadline on a resident action.
                    stamp=time.monotonic()
                    released=getattr(w,'viewer_quilt_grip',False) and packet.get('viewerHolding') is False
                    settled=packet.get('settled') and not getattr(w,'quilt_settled',False)
                    if released or settled or (w.s.get('activity') or {}).get('fabricReceipt') or stamp-getattr(w,'fabric_checkpoint',0)>=2:
                        w.persist();w.fabric_checkpoint=stamp
                    w.viewer_quilt_grip=packet.get('viewerHolding',False)
                    w.quilt_settled=packet.get('settled',False)
            return self.reply(200,{'accepted':ok})
        if p=='/api/appearance':
            if role!='renderer' or verb!='PUT': return self.reply(403,{'error':'renderer only'})
            # Same existing renderer JSON resource envelope as the scene
            # capture path. Complete native sensory data exceed the old
            # appearance-only 64 KiB body; no probe or joint count is cut.
            data=self.data(12*1024*1024,renderer_gzip=True)
            with w.lock:
                accepted=appearance.receive(w,data,time.time())
            return self.reply(200,dict(accepted=accepted))
        if p=='/api/fabric':
            if (role,verb) not in (('owner','POST'),('renderer','PUT')):
                return self.reply(403,{'error':'not allowed'})
            cmd=self.data()
            with w.lock:
                if hosted is not None and role=='owner':
                    return self.reply(200,hosted.submit_control('fabric',cmd,w.s['roomRevision']))
                service.handle_fabric(cmd,role=='renderer')
            return self.reply()
        if p=='/api/observer':
            if role in ('owner','renderer') and verb=='POST':
                controls=self.data()
                if 'rtc' in controls:
                    avc=controls['rtc']=='avc'
                    if avc and role!='owner':return self.reply(403,{'error':'owner only'})
                    with w.lock:
                        if role=='renderer':camera=service.camera_for(controls.get('id'))
                        else:
                            viewer=controls.get('viewer')
                            if not isinstance(viewer,str) or viewer not in service.viewers:
                                raise ValueError('Unknown viewer')
                            camera=service.viewers[viewer]
                        result=camera.signal_video(role,controls)
                        session=camera.rtc
                    if avc:
                        try:return self.avc_stream(camera,controls,session)
                        finally:
                            with w.lock:
                                if camera.rtc is session:camera.rtc=None
                            if session.get('encoder'):session['encoder'].close()
                    return self.reply(200,result)
                if role!='owner':return self.reply(403,{'error':'owner only'})
                if controls=={'android':True,'stream':True}:return self.android_stream()
                if controls=={'android':True,'snapshot':True}:
                    # Same self-describing owner packet as the stream; signed
                    # relays may strip custom response headers or buffer a
                    # long connection. No stale state-view/header substitution.
                    with w.lock:
                        at=time.time()
                        if getattr(service,'owner_android_display',None):service.owner_android_display.request(at)
                        meta,frame=android_display(service,at,owner=True)
                        if meta.get('view') and meta.get('package'):
                            import tiktok
                            if meta['package'] in tiktok.nav.TIKTOK:
                                meta['videoItem']=tiktok.feed.bind(dict(kind='comment'),w.device.ui).get('item')
                    return self.reply(200,android_packet(meta,frame),'application/octet-stream')
                if hosted is not None:
                    return hosted.gateway.forward_owner(self,controls,lambda: getattr(w,'execution_service',None) is hosted)
                wait=controls.pop('waitForFrame',False)
                frame_envelope=controls.pop('frameEnvelope',False)
                if type(frame_envelope) is not bool:raise ValueError('Invalid frame envelope request')
                exact_pose=controls.pop('exactPose',False)
                if type(exact_pose) is not bool:raise ValueError('Invalid exact pose request')
                capture_ack=controls.pop('captureAck',None)
                capture_pending=controls.pop('capturePending',[])
                viewer=controls.pop('viewer',None)
                after=controls.pop('after',None)
                stream=controls.pop('stream',False)
                control=controls.pop('control',False)
                seconds=controls.pop('window',240) if stream else 0
                if (type(stream)!=bool or type(control)!=bool or stream and control or frame_envelope and (stream or control) or
                        (stream or control) and (not viewer or wait is not True or after is not None)
                        or stream and (type(seconds)!=int or not 1<=seconds<=240)):
                    raise ValueError('Invalid live request')
                if after is not None and (not viewer or not isinstance(after,str) or
                        not re.fullmatch(r'[0-9a-f]{32}\.[0-9a-f]{64}',after)):
                    raise ValueError('Invalid frame cursor')
                if type(wait) is not bool: raise ValueError('Invalid wait')
                with w.lock:
                    if control and viewer not in service.viewers:
                        raise ValueError('Expired stream')
                    camera=service.viewer(viewer)
                    if isinstance(capture_ack,str):
                        pending={x for x in capture_pending if isinstance(x,str)} if isinstance(capture_pending,list) else set()
                        with w.db:capture_refinement.acknowledge_delivery(w.db,camera.capture_viewer_key,capture_ack,pending)
                        # The durable delivery ledger owns the retention
                        # ordering even after the camera session expires.
                        if capture_ack in camera.capture_source_history:
                            camera.capture_source_history.intersection_update({capture_ack,(camera.observer_capture_source or {}).get('id')}|pending)
                    if control and (not camera.stream_token or not camera.observer_demand()):
                        raise ValueError('Expired stream')
                    frame=camera.observe(controls,wait=wait)
                    if stream:
                        camera.stream_token=token_id=secrets.token_hex(16)
                    elif not control:
                        camera.stream_token=None
                    generation=camera.observer['id']
                    ready=camera.observer_ready
                    if exact_pose and (not camera.observer_pose or json.loads(camera.observer_pose)!=camera_pose(controls)):
                        frame=None
                    duplicate=frame and after==camera.frame_cursor
                if control:return self.reply()
                if stream:
                    try:return self.live_stream(camera,token_id,seconds)
                    finally:
                        with w.lock:
                            if camera.stream_token==token_id:camera.stream_token=None
                # Do not hold the world lock while waiting, or reapply a
                # superseded camera control when the render finishes.
                if wait and (not frame or duplicate):
                    ready.wait(.65)
                with w.lock:
                    current=camera.observer_demand()
                    same=current and current['id']==generation
                    same_pose=(not exact_pose or (same and camera.observer_pose and
                               json.loads(camera.observer_pose)==camera_pose(controls)))
                    latest=camera.observer_frame if same and same_pose else None
                    context=camera.observer_context if same else None
                    pose=camera.observer_pose
                    presentation=camera.observer_presentation if context else None
                    capture_source=camera.observer_capture_source if context else None
                    reply_revision=w.s['roomRevision']
                    unchanged=bool(latest and after==camera.frame_cursor)
                    gap={'waiting':True}
                    if unchanged:gap['current']=True
                    if presentation is not None:gap['presentation']=presentation
                    if capture_source is not None:gap['captureSource']=capture_source
                    if context and not context[2] and camera.observer_window==90:
                        age=time.monotonic()-context[0]
                        gap['stillFor']=max(0,min(15000,int(1000*(90-age))))
                # Only an authenticated, still-valid context can authorize
                # the viewer to keep the last decoded image during a gap.
                if frame_envelope:
                    # Signed reverse HTTP relays may drop application headers.
                    # Bind exactly the delivered JPEG and accepted source in
                    # the existing live binary record, including still gaps.
                    fresh=bool(latest and not unchanged)
                    meta=dict(gap,id=generation if context else None,lens=controls['lens'],
                              revision=latest[1] if fresh else reply_revision,view=latest[2] if fresh else context[2] if context else '',
                              pose=pose if context else None,waiting=not fresh)
                    jpeg=latest[3] if fresh else b''
                    head=json.dumps(meta,separators=(',',':')).encode()
                    return self.reply(200,struct.pack('!II',4+len(head)+len(jpeg),len(head))+head+jpeg,'application/x-room-frame')
                if latest and not unchanged:
                    return self.reply(200,latest[3],'image/jpeg',view=latest[2],observer=generation,pose=pose,presentation=presentation,capture_source=capture_source)
                return self.reply(200,gap,view=context[2] if context else None,
                                  observer=generation if context else None)
            if role=='renderer' and verb=='PUT':
                view=self.headers.get('X-View','')
                if (len(self.headers.get_all('X-View',[]))>1 or
                        any(len(self.headers.get_all(k,[]))!=1 for k in ('X-Observer','X-Room-Revision')) or
                        (view and not re.fullmatch('[0-9a-f]{64}',view))):
                    raise ValueError('Invalid observer frame headers')
                if self.headers.get_content_type()=='application/x-room-rgba':
                    return self.encode_observer(service)
                frame=self.body(1500000)
                if self.headers.get_content_type()=='video/h264':
                    required=('Content-Type','X-Video-Key','X-Video-Seq','X-Video-Intra','X-View','X-Observer-Outfit')
                    if (view or any(len(self.headers.get_all(k,[]))!=1 for k in required)
                            or self.headers['X-Video-Intra'] not in ('0','1')
                            or not re.fullmatch('[1-9][0-9]{0,9}',self.headers['X-Video-Seq'])
                            or len(frame)<5 or not frame.startswith((b'\x00\x00\x01',b'\x00\x00\x00\x01'))):
                        raise ValueError('Invalid Annex B upload')
                    with w.lock:
                        camera=service.camera_for(self.headers['X-Observer'])
                        accepted=camera.accept_avc(self.headers['X-Observer'],self.headers['X-Video-Key'],
                            self.headers['X-Room-Revision'],self.headers['X-Observer-Outfit'],
                            int(self.headers['X-Video-Seq']),self.headers['X-Video-Intra']=='1',frame)
                    return self.reply(200,dict(accepted=accepted))
                if not frame.startswith(b'\xff\xd8') or not frame.endswith(b'\xff\xd9'):
                    raise ValueError('JPEG required')
                with w.lock:
                    camera=service.camera_for(self.headers['X-Observer'])
                    session=self.headers.get('X-Presentation-Session')
                    if session is not None and session!=getattr(service,'presentation_session',None):
                        raise ValueError('Expired presentation session')
                    retained=None
                    if self.headers.get('X-Accepted-Presentation'):
                        try:meta=json.loads(self.headers['X-Accepted-Presentation'])
                        except (TypeError,ValueError):raise ValueError('Invalid accepted presentation receipt')
                        if (not isinstance(meta,dict) or meta.get('session')!=getattr(service,'presentation_session',None) or
                                not meta.get('session') or type(meta.get('materialPending')) is not bool or
                                any(type(meta.get(k)) not in (int,float) or not math.isfinite(meta[k]) for k in ('poseAt','bodyClock')) or
                                meta['poseAt']>time.time()):
                            raise ValueError('Invalid accepted presentation receipt')
                        retained={k:meta[k] for k in ('poseAt','bodyClock','materialPending')}
                    capture_source=None
                    if self.headers.get('X-Capture-Source'):
                        try:source_marker=json.loads(self.headers['X-Capture-Source'])
                        except (TypeError,ValueError):raise ValueError('Invalid capture source marker')
                        if not isinstance(source_marker,dict):raise ValueError('Invalid capture source marker')
                        record=capture_refinement.retained(w.db,source_marker.get('id'))
                        if (record and record['clock']==source_marker.get('clock') and
                                record['roomRevision']==self.headers['X-Room-Revision'] and
                                record['portraitDigest']==service.portrait and
                                (not retained or retained['bodyClock']==record['clock'])):
                            capture_source={k:record[k] for k in ('id','clock','capturedAt','cameraBases')}
                            if 'display' in source_marker:
                                capture_source['display']=view_capture.displayed_camera(
                                    source_marker['display'],camera.observer['lens'])
                        elif (record is None and source_marker.get('archiving') is True and retained
                              and session and self.client_address[0]=='127.0.0.1'
                              and isinstance(source_marker.get('id'),str)
                              and re.fullmatch(r'[a-f0-9]{32}',source_marker['id'])
                              and retained['bodyClock']==source_marker.get('clock')
                              and capture_refinement._number(source_marker.get('capturedAt'))
                              and retained['poseAt']<=source_marker['capturedAt']<=time.time()):
                            # Pending display metadata confers neither a pick nor
                            # an eye receipt. Only the full archive binds a photo.
                            capture_source={k:source_marker[k] for k in ('id','clock','capturedAt','archiving')}
                            capture_source['display']=view_capture.displayed_camera(
                                source_marker.get('display'),camera.observer['lens'])
                    camera.accept_observer(self.headers['X-Observer'],self.headers['X-Room-Revision'],
                                            view,frame,self.headers.get('X-Observer-Pose'),
                                            self.headers.get('X-Observer-Outfit'),retained,capture_source)
                return self.reply()
            return self.reply(403,{'error':'not allowed'})
        if get and p=='/api/screen.png' and role in ('renderer','owner'):
            with w.lock:
                meta,screen=android_display(service,time.time())
            headers=android_headers(meta)
            if screen: return self.reply(200,screen,'image/jpeg' if screen.startswith(b'\xff\xd8') else 'image/png',meta['view'],headers=headers)
            return self.reply(404,{'error':'display asleep'},headers=headers)
        if get and p=='/api/camera.jpg' and parse_qs(urlsplit(self.path).query).get('lens')==['eyes']:
            if role!='owner':return self.reply(403)
            with w.lock:
                meta=resident_eye.describe(service,time.time()) or {}
                frame=service.eye if meta.get('sourceCurrent') else None
            if not frame:return self.reply(503,{'error':'accepted eye unavailable'})
            return self.reply(200,frame,'image/jpeg',headers={'X-Eye-Observation':json.dumps(meta,separators=(',',':'))})
        if get and p=='/api/camera.jpg':
            with w.lock:
                frame = service.frame if w.fresh(now) else None
            if frame: return self.reply(200,frame,'image/jpeg')
            return self.reply(503,{'error':'no fresh camera frame'})
        if role in ('owner','renderer'):
            if role=='owner' and get and p=='/model/face.png' and service.silk:
                return self.file(service.portrait_folder,'face.png')
            if get and p=='/model/portrait.gz' and service.portrait:
                self.connection.settimeout(90)
                return self.file(service.portrait_folder,'portrait.gz')
            if get and p.startswith('/model/') and p[7:] in [x+'.glb' for x in OUTFITS]:
                return self.file(service.data/'models',p[7:])
            if get and p=='/api/state':
                state=w.snapshot(now)
                from textile_local_service import physical_preference
                from textile_cpu_local import configured as cpu_configured
                state['physicsDevice']=dict(mode=physical_preference(service.data),portableConfigured=cpu_configured(service.data),latest=getattr(getattr(getattr(service,'textile_sessions',None),'physical',None),'latest',None),byDomain=getattr(getattr(getattr(service,'textile_sessions',None),'physical',None),'latest_by_domain',{}))
                state['physicalLOD']=physical_lod_policy()
                if role=='renderer':
                    with w.lock:
                        # The clock only stops once the world tick has committed
                        # scheduled sleep. The renderer needs that same fact to
                        # reuse the accepted garment without an idle proposal.
                        state['sleep']={'asleep':w.s.get('sleepBeganAt') is not None}
                        candidate=getattr(service,'execution_candidate',None)
                        if candidate:
                            migration=candidate.renderer_request(service.presentation_session)
                            if migration:state['executionMigration']=migration
                        demand=service.render_demand()
                        if demand: state['observer']=demand

                        if service.fabric: state['fabric']=list(service.fabric)
                if role=='owner':
                    with w.lock:
                        state['sleep']=resident_sleep.status(service,now)
                        if hosted is not None:state['executionHosted']=True
                        state['ownerControlReturning']=service.owner_raw_touch.return_requested
                        state['cameraMaterialFreshness']={'lens':getattr(service,'frame_material',None),'eye':resident_eye.describe(service,now)}
                        # A legacy renderer without an outfit identity cannot
                        # bind a video session. Leave it on the JPEG stream.
                        state['observerVideo']=any(bool(c.observer_outfit and c.observer)
                                                   for c in service.cameras())
                        if w.s.get('silk'): state['appearance']=appearance.diagnostics(w,time.time())
                        if service.fabric_hit: state['fabricHit']=service.fabric_hit
                if role=='owner':
                    with w.lock:
                        state['presentationViews']={c.observer['id']:c.observer_presentation for c in service.cameras() if c.observer and c.observer_presentation is not None and c.observer_context}
                    state['presentationDiagnostics']=service.presentation_diagnostics.snapshot()
                    state['independentView']=bool(getattr(service,'presentation_session',None) and service.portrait)
                    state['motionLearning']=dict(getattr(service,'motion_learning',{}))
                    state['rendererWork']=service.renderer_progress.snapshot(now)
                    state['wardrobeCheckpointTiming']=getattr(service,'wardrobe_checkpoint_timing',None)
                    import motion_dataset
                    with w.lock:state['motionDataset']=motion_dataset.metrics(w.db)
                if role=='owner' and service.play: state['playSetup']=service.play.public()
                if role=='owner': state['portraitVersions']=[{'digest':v['digest'],'label':v['label']} for v in service.portrait_versions]
                state.update(snapshotAt=now,portraitDigest=service.portrait,bpmn=service.cycle.phase if service.cycle else None,brain=service.brain,rig=service.rig,screen=bool(service.display(now)),
                             models=[x for x in OUTFITS if (service.data/'models'/(x+'.glb')).is_file()])
                return self.reply(200,state)
        if role=='owner' and p=='/api/view-capture' and verb=='POST':
            spec=self.data()
            if hosted is not None and isinstance(spec,dict) and spec.get('sourceId'):
                # Explicit camera shutter only: fetch that exact displayed
                # immutable source, never transfer current geometry instead.
                hosted.ensure_source(spec['sourceId'],spec.get('sourceClock'))
            with w.lock,w.db:
                # A click may race the renderer's 180 s upload. The browser
                # retains its immutable request until this exact source exists.
                if (isinstance(spec,dict) and spec.get('sourceId')
                        and not capture_refinement.retained(w.db,spec['sourceId'])):
                    pending=service.pending_archive(spec['sourceId'])
                    if pending and pending['clock']==spec.get('sourceClock'):
                        # The deployed signed Away relay accepts 200 responses.
                        # The explicit status is still pending, never queued.
                        return self.reply(200,{'status':'archiving','id':spec.get('id')})
                receipt=view_capture.request(w.db,spec,retained_required=True)
            # Commit before acknowledging. A dropped response must leave
            # the original ID available to the reconnecting owner's GET.
            return self.reply(200,receipt)
        if role=='owner' and get and re.fullmatch(r'/api/view-capture/[a-f0-9]{32}',p):
            with w.lock:
                receipt=view_capture.status(w.db,p.rsplit('/',1)[-1])
            return self.reply(200,receipt) if receipt else self.reply(404)
        if role=='renderer' and verb=='PUT' and re.fullmatch(r'/api/view-capture/packet/[a-f0-9]{32}',p):
            return self.reply(200,view_capture.save_packet(w,service.data,p.rsplit('/',1)[-1],self.body(studio.LIMIT)))
        if role=='renderer' and verb=='PUT' and p=='/api/view-capture':
            return self.reply(200,view_capture.accept(w,service.data,self.data(12*1024*1024)))
        if role=='renderer' and verb=='PUT' and p=='/api/capture-source':
            if self.client_address[0]!='127.0.0.1':return self.reply(403)
            session=self.headers.get('X-Presentation-Session')
            if getattr(service,'presentation_session',None) and session!=service.presentation_session:
                return self.reply(409,{'error':'expired capture source session'})
            stage=self.headers.get('X-Capture-Stage')
            current=lambda:session==getattr(service,'presentation_session',None)
            if stage=='reserve':
                return self.reply(200,capture_refinement.reserve_retained(w,self.data(),session,current=current))
            if stage=='cancel':
                return self.reply(200,capture_refinement.cancel_retained_reservation(w,self.data().get('id'),session,current=current))
            pins=self.headers.get('X-Eye-Source-Pins')
            if pins is not None:
                try:
                    pins=json.loads(pins)
                    if not isinstance(pins,list) or any(not isinstance(x,str) or not re.fullmatch('[a-f0-9]{32}',x) for x in pins):raise ValueError()
                except (TypeError,ValueError):return self.reply(400,{'error':'invalid eye source pins'})
            receipt=capture_refinement.save_retained(w,service.data,self.body(capture_refinement.LIMIT),
                current=current,eye_viewer='resident-eye:'+session if session else None,eye_pins=pins,reservation_session=session)
            with w.lock:
                # A viewer can receive a pending pose before its archive is
                # installed. Protect that delivery through the next source.
                with w.db:
                    pending=service.pending_archive(receipt['id'])
                    if pending and pending['clock']==receipt['clock']:
                        for viewer in pending['viewers']:
                            capture_refinement.capture_delivered(w.db,viewer,receipt['id'])
                        service.pending_archives.pop(receipt['id'],None)
                latest=resident_eye.latest(w,service.portrait)
                if latest:service.latest_eye_source=latest['id']
                keep={receipt['id'],getattr(service,'presentation_source_pin',None),getattr(service,'latest_eye_source',None)}
                for camera in service.cameras():
                    if camera.observer_demand():keep.update(camera.capture_source_history)
            capture_refinement.prune_retained(w,service.data,keep)
            return self.reply(200,receipt)
        if role=='renderer' and verb=='PUT' and p=='/api/capture-physical':
            if self.headers.get('X-Capture-Stage')=='pending':
                return self.reply(200,capture_refinement.register(w,self.data(8192)))
            return self.reply(200,capture_refinement.save(w,service.data,self.body(capture_refinement.LIMIT)))
        if role=='renderer' and verb=='PUT' and p in ('/api/eye','/api/lens'):
            b=self.body(1500000)
            if not b.startswith(b'\xff\xd8') or not b.endswith(b'\xff\xd9'): raise ValueError('JPEG required')
            if p=='/api/eye' and self.headers.get('X-Eye-Source'):
                if self.client_address[0]!='127.0.0.1':return self.reply(403)
                marker=json.loads(self.headers['X-Eye-Source'])
                with w.lock,w.db:
                    session=self.headers.get('X-Presentation-Session')
                    if not session or session!=getattr(service,'presentation_session',None):
                        return self.reply(409,{'error':'expired resident eye session'})
                    try:
                        # The producer's actual immutable source is authoritative,
                        # not whichever material interval happened to arrive last.
                        receipt=capture_refinement.retained(w.db,marker.get('id'))
                        legacy=getattr(service,'legacy_eye_receipt',None)
                        if receipt and 'physicalEpoch' not in receipt and legacy and legacy['id']==receipt['id']:receipt=legacy
                        accepted=resident_eye.accept(service,b,receipt,marker,time.time())
                        if receipt:capture_refinement.acknowledge_delivery(w.db,'resident-eye:'+session,receipt['id'],())
                    except ValueError as exc:return self.reply(409,{'error':str(exc)})
                    result=dict(accepted=accepted,sourceId=service.eye_material['sourceId'])
                return self.reply(200,result)
            if p=='/api/eye' and service.portrait and getattr(service,'presentation_session',None):
                return self.reply(409,{'error':'accepted eye source required'})
            with w.lock:
                # JPEG encoding runs asynchronously. Discard late frames
                # captured before the current room change settled.
                revision = self.headers.get('X-Room-Revision', 'base')
                if revision != w.s['roomRevision']: return self.reply()
                service.rig=self.headers.get('X-Rig','stand-in')[:40]
                material=None
                try:
                    value=json.loads(self.headers.get('X-Material-Freshness','null'))
                    if isinstance(value,dict) and isinstance(value.get('pending'),bool):
                        material={k:value.get(k) for k in ('pending','quiltSequence','shopSequence','acceptedAt','bodyClock')}
                        if value.get('source') in ('durable-room-checkpoint','accepted-material-interval','accepted-room-frame'):material['source']=value['source']
                except (ValueError,TypeError):pass
                service.work_progress.frame(revision,material,now)
                if p=='/api/eye':
                    service.eye=b
                    service.eye_at=now
                    service.eye_revision=revision
                    service.eye_material=material
                else:
                    service.frame_material=material
                    a=w.s['activity']
                    # Only the revision-matched renderer owns cloth feedback.
                    # A bad reading must never lose a shutter.
                    fit=self.headers.get('X-Clothing-Fit','')
                    pending=bool(material and material['pending'])
                    if not pending and fit and len(fit)<=1024 and len(self.headers.get_all('X-Clothing-Fit'))==1:
                        try:
                            sample=json.loads(fit)
                            if isinstance(sample,dict):
                                appearance.receive(w,dict(sample,revision=revision),time.time())
                        except (ValueError,OverflowError,RecursionError):
                            pass
                    # Freeze the phone JPEG paired to the issued shutter until
                    # the native Android app returns its durable receipt.
                    if a and a['action'] in roll.CAPTURES and a['issued'] and w.frame_action==a['id']:
                        w.frame_seen=now
                        return self.reply()
                    service.frame=b
                    w.frame_seen=now
                    recording=w.s.get('residentRecording')
                    if not pending and recording and self.headers.get('X-Recording')==recording['id']:
                        w.recording_preview=b
                    w.frame_action=w.frame_recipe=w.frame_jpeg=None
                    if (not pending and a and a['action'] in roll.CAPTURES and self.headers.get('X-Action')==a['id']
                            and now>=a['start']+a['duration']):
                        frame=w.snapshot(now)
                        clock=float(self.headers.get('X-Shutter-Clock',frame['clock']))
                        physical=self.headers.get('X-Physical-Capture')=='1'
                        if (abs(clock-frame['clock'])<5 or
                                physical and capture_refinement.has_shutter(w.db,a['id'],clock)):
                            frame['clock']=clock
                            models=[x for x in OUTFITS if (service.data/'models'/(x+'.glb')).is_file()]
                            recipe=roll.exposure(frame,a,service.portrait,models)
                            if self.headers.get('X-Physical-Capture')=='1':
                                recipe['physicalRequest']=a['id']
                                # The shutter was sampled before compression and Android acknowledgement.
                                recipe['requestedAt']=a['start']
                            w.frame_recipe=(a['id'],recipe)
                            w.frame_jpeg=b
                            w.frame_action=a['id']
            return self.reply()
        if role=='phone':
            if verb=='POST' and p=='/api/handset/session':
                # The authenticated bridge owns a local transport socket.
                # EOF marks disconnection independently of screen or thought age.
                mode=self.data().get('device')
                if mode not in ('play','physical','redroid','kvm','tcg'):raise ValueError('Invalid handset device')
                import uuid
                session=uuid.uuid4().hex
                with w.lock:
                    if not w.device.attach(session):return self.reply(409,{'error':'another handset is connected'})
                    service.owner_raw_touch.attach(session)
                    service.android_last=None
                    service.android_timings={}
                    if getattr(service,'owner_android_display',None):service.owner_android_display.attach(session,mode)
                try:
                    self.close_connection=True
                    self.send_response(200)
                    self.send_header('Content-Type','application/octet-stream')
                    self.send_header('Cache-Control','no-store')
                    self.send_header('Connection','close')
                    self.send_header('X-Handset-Session',session)
                    self.end_headers()
                    self.wfile.write(b'1');self.wfile.flush()
                    self.connection.settimeout(None)
                    self.rfile.read(1)
                except (OSError,EOFError):
                    pass
                finally:
                    with w.lock:
                        if w.handset_disconnected(session,time.time()):
                            returning=service.owner_raw_touch.disconnect(session)
                            if returning:
                                service.owner_raw_touch.request_return()
                                self.owner_return_if_ready(service,w,time.time())
                            if getattr(service,'owner_android_display',None):service.owner_android_display.detach(session)
                            service.screen=None
                            service.screen_view=None
                            service.screen_at=0
                            service.phone_ready.set()
                            service.phone_ready=threading.Event()
                return
            if verb=='POST' and p=='/api/handset/raw-touch':
                return self.reply(200,service.owner_raw_touch.take(self.data().get('sessionId')))
            if verb=='POST' and p=='/api/handset/raw-touch-result':
                result=self.data()
                with w.lock:
                    if result.get('sessionId')!=w.device.session:return self.reply(409)
                    if result.get('batchId') and not service.owner_raw_touch.receipt(result['sessionId'],result['batchId'],result.get('ok') is True):return self.reply(409)
                    if w.s['paused']:
                        w.device.result=('Android raw touch accepted' if result.get('ok') is True
                                         else 'Android raw touch not accepted')
                    self.owner_return_if_ready(service,w,time.time())
                return self.reply()
            if verb=='POST' and p=='/api/owner-preview':
                frame=self.body(4500000)
                with w.lock:
                    service.owner_touch.publish(w,self.headers.get('X-View'),frame)
                return self.reply()
            if verb=='POST' and p=='/api/handset/owner-display-demand':
                if self.client_address[0]!='127.0.0.1':return self.reply(403)
                state=self.data()
                with w.lock:
                    slot=service.owner_android_display;at=time.time()
                    if state.get('sessionId')!=w.device.session:return self.reply(409)
                    meta,frame=android_display(service,at)
                    from inference_observations import handset_visual_allowed
                    slot.request_model(at,handset_visual_allowed(service,at))
                    return self.reply(200,dict(active=slot.active(w.device.session,at),
                        needed=slot.needed(meta,frame,at,bool(w.device.manual or w.device.await_next)),
                        protected=slot.native_protected))
            if verb=='POST' and p=='/api/handset/owner-display':
                if self.client_address[0]!='127.0.0.1':return self.reply(403)
                if self.headers.get_content_type()!='application/x-room-android-display':raise ValueError('Independent display packet required')
                payload=self.body(4565540);size=int.from_bytes(payload[:4],'big')
                if not 2<=size<=65536 or len(payload)<4+size:raise ValueError('Invalid independent display metadata')
                state=json.loads(payload[4:4+size]);jpeg=payload[4+size:]
                with w.lock:
                    if not isinstance(state,dict) or state.get('sessionId')!=w.device.session:return self.reply(409)
                    previous=getattr(service,'android_last',None)
                    accepted=service.owner_android_display.accept(state,jpeg,time.time(),w.device.session,previous[0] if previous else None)
                    if accepted:
                        service.phone_ready.set()
                        service.phone_ready=threading.Event()
                return self.reply(200,dict(accepted=accepted))
            if verb=='POST' and p=='/api/handset':
                paired=self.headers.get_content_type()=='application/x-room-android'
                if paired:
                    payload=self.body(4565540)
                    size=int.from_bytes(payload[:4],'big')
                    if not 2<=size<=65536:raise ValueError('Invalid Android metadata')
                    state=json.loads(payload[4:4+size])
                    jpeg=payload[4+size:]
                    if (not isinstance(state,dict) or (state.get('device'),state.get('physical')) not in (('play',False),('physical',True))
                            or not state.get('view') or len(jpeg)>4500000
                            or (jpeg and (state.get('sensitive') is not False or state.get('blocked')
                                          or not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9')))):
                        raise ValueError('Invalid paired Android capture')
                else:
                    state=self.data(65536)
                with w.lock:
                    if w.device.session_managed and (not w.device.session or state.get('sessionId')!=w.device.session):
                        return self.reply(409,{'error':'handset session changed'})
                    at=time.time()
                    if paired:
                        jpeg=android_observation(state,jpeg,at,getattr(service,'android_last',None))
                        if jpeg is None:
                            return self.reply(200,dict(command=None,superseded=True))
                    result=w.handset(state,at,jpeg if paired else None)
                    service.owner_touch.poll(w,result)
                    if paired:
                        service.screen=jpeg or None
                        service.screen_view=state['view'] if jpeg else None
                        service.screen_at=state['capturedAt'] if jpeg else 0
                        timing=state.get('captureTiming')
                        service.android_timings={}
                        if isinstance(timing,dict) and jpeg:
                            service.android_timings={k:timing[k] for k in
                                ('captureMs','screenshotMs','transportMs','sequence','superseded')
                                if type(timing.get(k)) in (int,float) and math.isfinite(timing[k]) and timing[k]>=0}
                            service.android_timings['ageAtServerMs']=round(max(0,at-state['capturedAt'])*1000,3)
                        service.android_last=(state.get('bridgeInstance'),state.get('frameSequence'),state['capturedAt'])
                        if getattr(service,'owner_android_display',None):service.owner_android_display.paired(state,jpeg,at)
                        import sensenova_android
                        sensenova_android.observe(service,at,state)
                    service.phone_ready.set()
                    service.phone_ready=threading.Event()
                    self.owner_return_if_ready(service,w,at)
                return self.reply(200,result)
            if get and p=='/api/phone':
                payload=w.phone(now)
                if self.headers.get('X-Room-Participants')!='1':
                    # Pre-group Android versions draw only a single contact
                    # and the text. Label their display copy, never storage.
                    payload['ownerName']='The Room'
                    for row in payload['messages']:
                        label={'owner':'Owner','coach':'Routine Coach'}.get(row['from'])
                        if label:row['text']=label+'\n'+row['text']
                return self.reply(200,payload)
            if verb=='POST' and p=='/api/ack':
                w.ack(self.data(),time.time())
                with w.lock:self.owner_return_if_ready(service,w,time.time())
                return self.reply()
            if verb=='PUT' and p.startswith('/api/capture/'):
                b=self.body(5500000)
                w.ack(dict(id=p.split('/')[-1],ok=True),time.time(),b,self.headers.get('X-Camera-Source'))
                return self.reply()
            if verb=='PUT' and p=='/api/screen.png':
                b=self.body(4500000)
                if not b.startswith(b'\x89PNG\r\n\x1a\n'): raise ValueError('PNG required')
                view=self.headers.get('X-View')
                if view and (len(view)!=64 or any(c not in '0123456789abcdef' for c in view)):
                    raise ValueError('Invalid screen reference')
                with w.lock:
                    service.screen=b
                    service.screen_view=view
                    service.screen_at=now
                    if not view or (w.device.current(now) or {}).get('view')==view:
                        service.phone_ready.set()
                        service.phone_ready=threading.Event()
                return self.reply()
        if role in ('owner','phone') and get and p.startswith('/api/image/'):
            with w.lock:
                row=w.db.execute('SELECT image FROM photos JOIN messages ON messages.photo=photos.id WHERE messages.id=?',(int(p.split('/')[-1]),)).fetchone()
            return self.reply(200,row[0],'image/jpeg') if row else self.reply(404)
        if role=='owner':
            if verb=='POST' and p=='/api/model-work-priority':
                from mflux_jobs import local_image_work_pending
                result=service.model_priority.set(self.data().get('enabled'),local_image_work_pending(service.data),service.training.caption_pending())
                service.brain['modelWorkPriority']=result
                return self.reply(200,result)
            if get and p=='/api/image-prompt': return self.reply(200,service.photo_jobs.prompt_settings())
            if verb=='POST' and p=='/api/image-prompt': return self.reply(200,service.photo_jobs.save_prompt(self.data()))
            if get and p=='/api/scene-description-prompt': return self.reply(200,service.photo_jobs.scene_prompt_settings())
            if verb=='POST' and p=='/api/scene-description-prompt': return self.reply(200,service.photo_jobs.save_scene_prompt(self.data()))
            if get and p=='/api/lora': return self.reply(200,service.photo_jobs.external_loras.listing())
            if get and p=='/api/lora/settings': return self.reply(200,dict(service.photo_jobs.external_loras.settings(),defaultModelOptions=__import__('auto_media_pipeline').model_choices(service.data)))
            if verb=='POST' and p=='/api/lora/settings': return self.reply(200,service.photo_jobs.external_loras.save_settings(self.data()))
            if verb=='POST' and p=='/api/lora/browse': return self.reply(200,service.photo_jobs.external_loras.discover(self.data().get('url')))
            if verb=='POST' and p=='/api/lora/import': return self.reply(200,service.photo_jobs.external_loras.queue(self.data().get('url')))
            if verb=='POST' and p=='/api/training/groups':return self.reply(200,service.training.create_group(self.data()))
            match=re.fullmatch(r'/api/training/groups/([a-f0-9]{32})(?:/(members))?',p)
            if verb=='POST' and match:
                key,action=match.groups()
                return self.reply(200,service.training.edit_group(key,self.data()) if action else service.training.rename_group(key,self.data()))
            if get and p=='/api/training': return self.reply(200,dict(service.training.listing(),runs=service.mflux_jobs.listing('train'),compute=service.mflux_jobs.compute_settings(),rentedCaptions=service.rented_captions.status()))
            if verb=='POST' and p=='/api/sensenova/android/command':
                import sensenova_android
                return self.reply(200,sensenova_android.submit(service,self.data()))
            if get and re.fullmatch(r'/api/sensenova/android/command/[a-f0-9]{32}',p):
                import sensenova_android
                return self.reply(200,sensenova_android.status(service,p.rsplit('/',1)[1]))
            if get and p=='/api/sensenova/android':
                import sensenova_android
                return self.reply(200,sensenova_android.readiness(service))
            if verb=='POST' and p=='/api/sensenova/command':
                import sensenova_manual
                return self.reply(200,sensenova_manual.submit(service,self.data()))
            if get and re.fullmatch(r'/api/sensenova/command/[a-f0-9]{32}',p):
                import sensenova_manual
                return self.reply(200,sensenova_manual.status(w,p.rsplit('/',1)[1]))
            if get and p=='/api/sensenova/rented':
                import remote_sensenova,sensenova_manual
                return self.reply(200,dict(sessions=remote_sensenova.status(service.data),room=sensenova_manual.readiness(service)))
            if verb=='POST' and p=='/api/sensenova/shadow':
                resident_sleep.require_awake(w)
                import remote_sensenova
                return self.reply(200,remote_sensenova.shadow_from_service(service,self.data()))
            if get and p=='/api/training/rented-captions':return self.reply(200,service.rented_captions.status())
            if verb=='POST' and p=='/api/training/rented-captions':return self.reply(200,service.rented_captions.control(self.data()))
            if get and p=='/api/training/caption-prompt':return self.reply(200,service.training.caption_settings())
            if verb=='POST' and p=='/api/training/caption-prompt':return self.reply(200,service.training.save_caption_prompt(self.data()))
            if verb=='POST' and p=='/api/training/recaption-all':return self.reply(200,service.training.recaption_all(self.data()))
            if get and p=='/api/training/compute':return self.reply(200,service.mflux_jobs.compute_settings())
            if verb=='POST' and p=='/api/training/compute':return self.reply(200,service.mflux_jobs.select_compute(self.data().get('target')))
            if verb=='POST' and p=='/api/training/train':
                spec=self.data()
                if spec.get('group') is not None:service.training.require_group_dataset(spec['group'],spec.get('dataset'))
                return self.reply(200,service.mflux_jobs.describe(service.mflux_jobs.queue_training(spec)))
            match=re.fullmatch(r'/api/training/run/([a-f0-9]{32})/(stop|resume|adapter|cuda-runtime)',p)
            if match:
                key,action=match.groups()
                if verb=='POST' and action=='stop':return self.reply(200,service.mflux_jobs.describe(service.mflux_jobs.stop_job(key)))
                if verb=='POST' and action=='cuda-runtime':return self.reply(200,service.mflux_jobs.describe(service.mflux_jobs.set_cuda_runtime(key,self.data())))
                if verb=='POST' and action=='resume':
                    spec=self.data()
                    return self.reply(200,service.mflux_jobs.describe(service.mflux_jobs.resume_job(key,spec.get("batchSize"),gpu_name=spec.get("gpuName"),allow_concurrent=spec.get("allowConcurrent"),backend=spec.get("backend"))))
                if get and action=='adapter':
                    path=service.mflux_jobs.adapter(key)
                    self.connection.settimeout(120)
                    with path.open('rb') as src:
                        self.send_response(200);self.send_header('Content-Type','application/octet-stream')
                        self.send_header('Content-Length',str(os.fstat(src.fileno()).st_size))
                        self.send_header('Cache-Control','private, no-store');self.end_headers();shutil.copyfileobj(src,self.wfile)
                    return
            if verb=='POST' and p=='/api/training/start': return self.reply(200,service.training.start(self.data()))
            if verb=='POST' and p=='/api/training/prepare': return self.reply(200,service.training.prepare(self.data()))
            match=re.fullmatch(r'/api/training/(preview|chunk|frame)/([a-f0-9]{32})/([0-9]+)',p)
            if match:
                action,key,num=match.groups(); num=int(num)
                if get and action=='preview': return self.reply(200,service.training.preview(key,num),'image/jpeg')
                if verb=='POST' and action=='chunk': return self.reply(200,service.training.chunk(key,num,self.data(65536).get('bytes')))
                if verb=='POST' and action=='frame': return self.reply(200,service.training.edit(key,num,self.data()))
            match=re.fullmatch(r'/api/training/caption-priority/([a-f0-9]{32})',p)
            if verb=='POST' and match:return self.reply(200,service.training.caption_priority(match[1],self.data()))
            match=re.fullmatch(r'/api/training/caption-control/([a-f0-9]{32})',p)
            if verb=='POST' and match:return self.reply(200,service.training.caption_control(match[1],self.data()))
            match=re.fullmatch(r'/api/training/context/([a-f0-9]{32})',p)
            if verb=='POST' and match:return self.reply(200,service.training.context(match[1],self.data()))
            match=re.fullmatch(r'/api/training/describe/([a-f0-9]{32})',p)
            if verb=='POST' and match:return self.reply(200,service.training.describe(match[1]))
            match=re.fullmatch(r'/api/training/retry/([a-f0-9]{32})',p)
            if verb=='POST' and match:return self.reply(200,service.training.retry(match[1],self.data()))
            if get and p=='/api/roll':
                with w.lock:
                    jobs=service.photo_jobs.listing("transform")
                    items=service.photo_jobs.enrich(w.db,roll.progress(w.db,service.data,roll.items(w.db)),jobs)
                if parse_qs(urlsplit(self.path).query).get("work")==["1"]:
                    from mflux_jobs import Jobs,ACTIVE
                    trainer=Jobs(service.data)
                    training=[trainer.describe(j) for j in trainer._records() if j["kind"]=="train" and (j["status"] in ACTIVE or j.get("checkpointTest") or j.get("mediaHandoff"))]
                    return self.reply(200,dict(items=items,transforms=[j for j in jobs if j["status"] in ACTIVE],training=training,blenderPaused=studio.owner_render_paused(service.data),capturePipeline=__import__('auto_media_pipeline').settings(w.db)))
                return self.reply(200,items)
            match=re.fullmatch('/api/roll/([a-f0-9]{32})(?:/(preview|master|controls|raw|transform|transform-rent|transform-local|transform-resume|transform-caption-reference|retry|cancel|delete|prompt|prioritize))?',p)
            if match:return self.media(w,*match.groups(),verb)
            if service.play and service.play.version:
                if get and p=='/api/play-terms':
                    if service.play.version!=service.play.digest(): raise ValueError('Setup changed')
                    return self.reply(200,service.play.terms.read_bytes(),'text/plain; charset=utf-8')
                if verb=='POST' and p=='/api/play-setup':
                    service.play.request(self.data())
                    return self.reply()
            if p=='/api/personality-instructions':
                import resident_interface
                if get:return self.reply(200,{'instructions':resident_interface.read_personality_instructions(service.data)})
                if verb=='POST':
                    edit=self.data(131072)
                    if edit=={'operation':'read-quinn-model'}:
                        import quinn_model
                        return self.reply(200,quinn_model.status(service.data,getattr(service,'quinn_controller',None)))
                    if set(edit)=={'operation','generation','model'} and edit['operation']=='select-quinn-model':
                        import quinn_model
                        try:return self.reply(200,quinn_model.select(service.data,edit['model'],edit['generation'],getattr(service,'quinn_controller',None)))
                        except ValueError as exc:return self.reply(409,{'error':str(exc)})
                    if edit=={'operation':'read-quinn-config'}:
                        import quinn_config
                        return self.reply(200,quinn_config.Store(service.data).status())
                    if set(edit)=={'operation','config','generation'} and edit['operation']=='save-quinn-config':
                        import quinn_config
                        store=quinn_config.Store(service.data)
                        try:
                            desired=store.submit(edit['config'],edit['generation'])
                        except ValueError as exc:
                            return self.reply(409,{'error':str(exc)})
                        return self.reply(200,dict(desired=desired,applied=store.status()['applied']))
                    if edit=={'operation':'read-owner-app-instructions'}:
                        return self.reply(200,{'apps':resident_interface.read_owner_app_instructions(service.data)})
                    if set(edit)=={'operation','package','instructions'} and edit['operation']=='save-owner-app-instructions':
                        with w.lock:
                            saved=resident_interface.save_owner_app_instructions(service.data,edit['package'],edit['instructions'])
                        return self.reply(200,{'apps':saved})
                    if edit=={'operation':'read-system-prompt'}:
                        default=brain.default_resident_prompt(brain.read_config(service.data))
                        return self.reply(200,{'template':resident_interface.read_system_prompt(service.data,default)})
                    if set(edit)=={'operation','template'} and edit['operation']=='save-system-prompt':
                        with w.lock:saved=resident_interface.save_system_prompt(service.data,edit['template'])
                        return self.reply(200,{'template':saved})
                    if set(edit)!={'instructions'}:raise ValueError('Supply personality instructions text')
                    with w.lock: saved=resident_interface.save_personality_instructions(service.data,edit['instructions'])
                    return self.reply(200,{'instructions':saved})
                return self.reply(405)
            if get and p=='/api/memory':
                qs=parse_qs(urlsplit(self.path).query,keep_blank_values=True,max_num_fields=1)
                term=qs.get('q',[''])[0]
                if len(term)>120 or set(qs)-{'q'}: raise ValueError('Use a short search')
                with w.lock: matches=w.vault.owner_search(term)
                return self.reply(200,matches)
            if verb=='POST' and p=='/api/memory':
                edit=self.data(8192)
                if edit.get('operation')=='model-log':
                    import model_log
                    return self.reply(200,model_log.review(service.data,edit))
                if edit.get('operation') in ('reset-status','reset-resident'):
                    return self.reply(200,resident_reset.handle(service,edit))
                editor=edit.get('format')=='editor-v2'
                if editor: del edit['format']
                try:
                    with w.lock:
                        with w.db:
                            result=w.vault.owner_edit(edit,time.time())
                        service.epoch+=1
                except ValueError as exc:
                    # Both relays strip non-200 bodies. Only the opt-in owner
                    # editor understands these domain errors. Never echo input.
                    if not editor: raise
                    return self.reply(200,{'error':exc.code if isinstance(exc,NoteError) else 'invalid'})
                return self.reply(200,{'result':result})
            if verb=='POST' and p=='/api/phone-goal':
                decision=self.data()
                with w.lock:
                    w.phone_goal(decision,time.time())
                    service.epoch+=1
                return self.reply()
            if verb=='POST' and p=='/api/style':
                decision=self.data(65536)
                with w.lock:
                    if decision.get('action')=='select_portrait':
                        return self.reply(200,service.select_portrait(decision,time.time()))
                    result=w.style(decision,time.time(),cycle=service.cycle)
                    import resident_sensorimotor
                    resident_sensorimotor.style_changed(service,decision)
                return self.reply(200,result)
            if get and p=='/api/thread':
                with w.lock: thread=roll.thread(w.db,w.thread())
                return self.reply(200,thread)
            if verb=='POST' and p=='/api/thread':
                return self.post_message(w,'owner',now)
            if verb=='POST' and p=='/api/phone-control':
                action=self.data()
                if action.get('rawTouch') is True:
                    with w.lock:
                        if (w.s.get('residentPendingAndroid') or {}).get('manualAndroidCommand'):raise ValueError('Wait for current Android input receipt')
                        private=(service.owner_touch.tab==action.get('tab') and service.owner_touch.eligible(w,action.get('view')))
                        display=service.owner_android_display
                        protected=display.native_protected or display.owner_block in ('locked','authentication')
                        service.owner_raw_touch.submit(w,action,private,protected)
                    return self.reply()
                if action.get('ownerDisplay') is True:
                    with w.lock:
                        result=service.owner_touch.request(w,action)
                    if isinstance(result,bytes):
                        return self.reply(200,result,'image/jpeg')
                    if result is not None:
                        event=result[1]
                        if not event.wait(2) or not getattr(event,'accepted',False):raise ValueError
                    return self.reply()
                with w.lock:
                    if service.owner_raw_touch.return_requested:raise ValueError('Owner is returning control')
                    w.manual(action,time.time())
                return self.reply()
            if verb=='POST' and p=='/api/sleep':
                return self.reply(200,resident_sleep.set_start(service,self.data()))
            if verb=='POST' and p=='/api/pause':
                paused=self.data().get('paused')
                if type(paused)!=bool: raise ValueError('boolean required')
                with w.lock:
                    if paused:
                        service.owner_raw_touch.take_control()
                        if not w.s['paused']:
                            service.epoch+=1
                            w.pause(True,now)
                    else:
                        service.owner_raw_touch.request_return()
                        self.owner_return_if_ready(service,w,now)
                    return self.reply(200,{'paused':w.s['paused'],'requestedPaused':paused,'returning':service.owner_raw_touch.return_requested})
        return self.reply(403,{'error':'not allowed'})
    @staticmethod
    def owner_return_if_ready(service,w,now):
        if not service.owner_raw_touch.return_ready():return
        manual=w.device.manual
        if manual and manual.get('issued') and now<manual['expires']:return
        if w.s['paused']:
            service.epoch+=1
            w.pause(False,now)
        service.owner_raw_touch.finish_return()
        service.owner_touch.clear()

    def do_GET(self):
        try: self.route()
        except (ValueError,TypeError,UnicodeError,OverflowError): self.reply(409,{'error':'invalid or expired request'})
        except (BrokenPipeError,ConnectionResetError,TimeoutError): return
    do_PUT=do_POST=do_GET

def main():
    os.umask(0o077)
    ap=argparse.ArgumentParser()
    ap.add_argument('--data',type=Path,default=DEFAULT)
    ap.add_argument('--port',type=int,default=18765)
    ap.add_argument('--no-render',action='store_true')
    ap.add_argument('--no-brain',action='store_true')
    ap.add_argument('--open',action='store_true',help='open owner view in the local browser')
    args=ap.parse_args()
    if args.open:
        import webbrowser
        webbrowser.open('http://127.0.0.1:%d/#owner='%args.port+token(args.data,'owner'))
        return
    owner_page()
    resident_reset.resume(args.data.resolve())
    app=Resident(args.data)
    # A previously explicitly transferred physical owner remains fenced
    # across ordinary host-process restart. Do not reconstruct local
    # geometry before re-adopting its exact authority snapshot.
    mode=app.data/'execution'/'owner-mode.json'
    if mode.is_file():
        value=json.loads(mode.read_text())
        if value.get('format')=='room-owner-mode/1' and value.get('mode')=='hosted':
            from execution_service import Service
            app.execution=Service(app)
            app.world.execution_service=app.execution
            app.local_renderer_retired.set()
    with app.world.db as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='model_calls'").fetchone():
            db.execute("UPDATE model_calls SET error='Interrupted' WHERE elapsed IS NULL")
    server=Server(app,args.port)
    if not args.no_brain:
        from biome_cycle import Cycle
        app.cycle=Cycle(app.data)
        app.brain.update(status='starting',model=brain.read_config(app.data)['model'])
    signal.signal(signal.SIGTERM,lambda *a:app.stop.set())
    def run(f,*a):
        thread=threading.Thread(target=f,args=a,daemon=True)
        thread.start()
        return thread
    run(server.serve_forever)
    timer=run(app.clock)
    if app.execution is not None:app.execution_thread=run(app.execution.run)
    sleep_worker=run(resident_sleep.run,app)
    app.sensing=app.silk and not args.no_render
    def standby():
        # Cold loading two copies of the 36 MB compressed rig in parallel
        # can starve Chrome. Let the camera do the sensing whenever ready.
        deadline=time.monotonic()+45
        while time.monotonic()<deadline and not app.stop.wait(.5):
            if app.world.frame_seen or getattr(app.world,'renderer_fit_at',None):break
        if not app.stop.is_set():appearance.standby(app)
    sensors=run(standby) if app.sensing and app.execution is None else None
    if app.silk: run(observation.watch,app)
    monitor=None if args.no_render or app.execution is not None else run(app.monitor,args.port)
    studio_worker=None if args.no_render else run(app.develop_offline)
    if studio_worker and app.play:run(studio.sync_album,app.world,app.data,app.stop)
    shortcuts,worker=(None,None) if args.no_brain else resident_reset.start_workers(app,run,brain)
    try:
        while not app.stop.wait(1):
            local_sensors=sensors if getattr(app.world,'execution_service',None) is None else None
            if any(t and not t.is_alive() for t in (timer,worker,shortcuts,studio_worker,local_sensors,sleep_worker)):raise RuntimeError('worker stopped')
    except KeyboardInterrupt: pass
    finally:
        app.stop.set()
        app.sleep_changed.set()
        sleep_worker.join(3)
        if sensors:sensors.join(3)
        if studio_worker:studio_worker.join(9)
        if monitor: monitor.join(9)
        server.shutdown()
        server.server_close()
        with app.world.lock,app.world.db: app.world.persist()
        with app.world.lock: app.world.vault.export()

if __name__=='__main__': main()
