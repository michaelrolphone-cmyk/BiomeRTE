"""Single Room execution process. Private loopback, one host grant per process.

World, native contact, the browser and the previous viewer/receipt handlers
remain the physical implementation. This process has no account credential,
inference scheduler, media database, or ability to acquire a rental.
"""
import argparse
import collections
import gzip
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import resource
import secrets
import signal
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

import server
import execution_checkpoint
import execution_custody
import execution_observations
import sensenova_manual
import view_capture
from native_contact_sparse import NativeSparse
from world import World

ROOT = Path(__file__).resolve().parent
LIMIT = 256 << 20
FORMAT = 'room-host/1'


def pack(value):
    return gzip.compress(json.dumps(value, allow_nan=False, separators=(',', ':')).encode(),
                         compresslevel=1, mtime=0)


def unpack(data):
    import io
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError('oversize checkpoint')
    row = json.loads(raw)
    if row.get('format') != FORMAT:
        raise ValueError('unknown Room contract')
    return row


def digest(data):
    return hashlib.sha256(data).hexdigest()


def seed(state, portrait=None, source=None):
    # Caller supplies physical data only. Never copy room.sqlite to the worker.
    return pack(dict(format=FORMAT, state=state, portrait=portrait, source=source,
                     sequence=0, physical=None, lastOrder=0, outcomes={}))


def controls(world):
    # All fields belong to the existing fit controller. Its initial sentinel
    # is the sole non-finite value. Old sample times stay old after migration.
    fit = dict(vars(world.fit))
    if fit['last_reach'] == float('-inf'):
        fit['last_reach'] = None
    fields = ('viewer_quilt_grip','quilt_settled','articulation_observation',
              'tool_sites','observed_tool_contact','fit_samples','renderer_fit_at')
    return dict(fit=fit,contact={k:getattr(world,k) for k in fields if hasattr(world,k)})


def restore_controls(world,stored):
    if not stored:
        return
    fit = dict(stored['fit'])
    if set(fit)!=set(vars(world.fit)):
        raise ValueError('incompatible garment fit controller')
    if fit['last_reach'] is None:
        fit['last_reach'] = float('-inf')
    vars(world.fit).update(fit)
    for k in ('viewer_quilt_grip','quilt_settled','articulation_observation',
              'tool_sites','observed_tool_contact','fit_samples','renderer_fit_at'):
        if k in stored['contact']:
            setattr(world,k,stored['contact'][k])


def elapsed_ms(start):
    return (time.perf_counter() - start) * 1000


class Room(server.Resident):
    """The physical slice of Resident. Job queues and learned archives stay home."""
    def __init__(self, data, config, epoch):
        self.data = data
        self.host = config['host_id']
        self.epoch = epoch
        self.keys = dict(renderer=secrets.token_urlsafe(32), owner=config['key'])
        if len(self.keys['owner']) < 32 or epoch < 1 or not self.host:
            raise ValueError('invalid grant')
        self.view_key = config.get('view_key') or secrets.token_urlsafe(32)
        self.sense_key = config.get('sense_key') or secrets.token_urlsafe(32)
        self.mode = config.get('mode', 'local')
        self.retained_fixture_allowed = config.get('retained_fixture') is True and self.mode == 'local'
        self.retained_fixture = False
        self.presentation_session = secrets.token_hex(16)
        self.pending_archives = {}
        self.latest_eye_source = None
        self.presentation_source_pin = None
        self.work_progress = server.PhysicalWorkProgress()
        self.local_physical = None
        self.solver = dict(mode='cpu', calls=0, proposals=0, accepted=0, contacts=0, declined=0,
                           cpuFallbacks=0, deviceIntervals=0, acceptSeconds=0, requestBytes=0, wallMs=0)
        self.pending_numerical = {}
        if config.get('colocated_physical') and self.mode == 'remote':
            from execution_cuda import opener
            self.bind_physical(opener(config['colocated_physical'], self.active), 'cuda')
            self.solver.update(mode='cuda-available', kernel=config['colocated_physical']['kernel'])
        self.source = config.get('source')
        self.stop = threading.Event()
        self.lock = threading.RLock()
        self.deadline = 0
        self.challenge = None
        self.prepared = self.ready = self.draining = self.parked = False
        self.error = None
        self.world = None
        self.portrait_folder = data / 'models'
        self.portrait_folder.mkdir()
        self.portrait = self.cycle = self.play = self.screen = self.screen_view = None
        self.screen_at = self.eye_at = self.observer_at = self.studio_after = 0
        self.viewers = {}
        self.inputs = {}
        self.input_controls = {}
        self.frame = self.eye = self.eye_revision = None
        self.eye_requested = False
        self.eye_until = 0.
        self.fabric = []
        self.fabric_seq = self.fabric_until = 0
        self.fabric_hit = self.fabric_look = None
        self.brain = {}
        self.rig = 'waiting'
        server.LiveView.__init__(self, self)
        self.commands = collections.deque()
        self.outcomes = {}
        self.effects = {}
        self.active_input = None
        self.telemetry = {}
        self.sensors = {}
        self.events = collections.deque(maxlen=256)
        self.event_id = self.frame_id = self.step_id = 0
        self.next_save = 0
        self.started = False
        self.packing = False
        self.saving = self.busy = False
        self.previous = None
        self.device = None
        self.restore_packet = self.current = None
        self.metrics = {}
        self.material = {}
        self.child = None
        self.last_render = 0
        self.batch = {}

    def bind_physical(self, opener, device, *, memory_bytes=None, exclusive_device=None):
        from textile_local_service import PhysicalDomains
        if self.local_physical is not None:
            raise ValueError('physical domains already bound')
        self.local_physical = PhysicalDomains(opener, memory_bytes=memory_bytes or getattr(opener,'memory_bytes',None),
                                              enabled=self.active, devices=lambda:(device,),
                                              diagnostic_dir=None)
        self.solver.update(mode=device+'-available', device=device)

    def active(self):
        return not self.stop.is_set() and time.monotonic() < self.deadline

    def renew(self, nonce, duration):
        # The clock begins when the HOST issued the challenge, before the Mac
        # renewed its grant. A delayed response cannot extend a retired host.
        with self.lock:
            challenge, self.challenge = self.challenge, None
            if (not challenge or challenge[0] != nonce or not 0 < duration <= 120
                    or self.deadline and not self.active()
                    or time.monotonic() >= challenge[1] + duration):
                raise ValueError('expired challenge')
            self.deadline = challenge[1] + duration

    def load(self, blob):
        with self.lock:
            if self.world or not self.active():
                raise ValueError('already booted or expired')
            bundle = unpack(blob)
            if bundle.get('source') != self.source:
                raise ValueError('different physical implementation')
            self.portrait = bundle['portrait']
            if self.portrait:
                asset = self.portrait_folder/'portrait.gz'
                if not asset.is_file() or digest(asset.read_bytes()) != self.portrait:
                    raise ValueError('model identity')
            s = bundle['state']
            if bool(s.get('portrait')) != bool(self.portrait):
                raise ValueError('missing enrolled model')
            self.silk = bool(s['silk'])
            w = World(self.data/'room.sqlite', portrait=bool(self.portrait),
                      silk=self.silk, lip_rig=s.get('lipRig', False),
                      motion_rig=self.portrait, native_contact=True)
            with w.db:
                view_capture.init(w.db)
            # Bypass World restart conversion for a running physical checkpoint.
            # The simulation epoch, action start, progress and material clocks
            # must all agree before a destination can expose any receipts.
            w.s = s
            self.world = w
            restore_controls(w,bundle.get('controls'))
            if bundle.get('wardrobeCustody') is not None:
                # Restore actual joint ownership before the renderer imports
                # native history. The checkpoint is private to this owner.
                with w.lock,w.db:
                    execution_custody.adopt_current(w,self.portrait,bundle['wardrobeCustody'])
                    w.persist()
            self.sequence = self.step_id = bundle['sequence']
            self.last_order = self.last_applied = bundle['lastOrder']
            self.active_input = bundle.get('activeInput')
            self.restore_packet = bundle['physical']
            self.production_origin = bundle.get('productionOrigin') is True
            if self.production_origin and (not bundle.get('physical') or not bundle.get('wardrobeCustody')):
                raise ValueError('Missing production physical custody')
            self.retained_fixture = bundle.get('retainedFixture') is True
            if self.retained_fixture and not self.retained_fixture_allowed:
                raise ValueError('retained archive is a private fixture, not a migration origin')
            self.previous = bundle.get('sample')
            self.physical_policy=(self.previous or {}).get('physicalLOD') or server.physical_lod_policy()
            self.material = (s.get('quiltSurface') or {}).get('materialClock') or {}
            self.latest = blob
            self.transfer_slot = (blob, ())
            self.sent_index = None
            self.ready = self.restore_packet is None
            self.prepared = True
            self.last_render = time.time()

    def launch(self, command=None):
        exe = os.getenv('CHROME') or (str(server.CHROME) if server.CHROME.exists()
                                      else shutil.which('chromium') or shutil.which('google-chrome'))
        address = ('http://127.0.0.1:%d/#render=%s&execution=%s&executionSession=%s'
                   % (self.port, self.keys['renderer'], self.mode,self.presentation_session))
        if self.local_physical is not None:address+='&physics=qualified'
        args = [exe, '--headless=new', '--enable-gpu', '--no-first-run',
                '--no-default-browser-check', '--disable-background-timer-throttling',
                '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows',
                '--disable-sync', '--disable-extensions', '--disable-popup-blocking', '--disable-background-networking',
                '--user-data-dir='+str(self.data/'browser')]
        if sys.platform == 'linux' and self.mode == 'remote':
            from execution_graphics import CHROME_GPU_ARGS
            args += CHROME_GPU_ARGS
        self.child = subprocess.Popen((command or args)+[address], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      start_new_session=True)

    def event(self, kind, **data):
        self.event_id += 1
        self.events.append(dict(epoch=self.epoch, sequence=self.event_id,
                                kind=kind, at=time.time(), **data))

    def queue(self, row):
        with self.world.lock:
            if self.draining or self.error or not self.active():
                raise ValueError('host unavailable')
            if type(row['order']) is not int or row['order'] <= self.last_order:
                raise ValueError('late input')
            if not row['id'] or not isinstance(row['payload'], dict):
                raise ValueError('invalid operation')
            self.last_order = row['order']
            self.commands.append(row)

    def apply(self, now):
        w = self.world
        if not self.commands:
            return
        pausing = self.commands[0]['payload'].get('kind') == 'pause'
        if w.s.get('activity') and not (pausing or w.s['paused']):
            return
        row = self.commands.popleft()
        self.last_applied = row['order']
        payload = row['payload']
        receipt = dict(epoch=self.epoch, id=row['id'], order=row['order'])
        try:
            if payload.get('revision',w.s['roomRevision']) != w.s['roomRevision']:
                raise ValueError('old room revision')
            if pausing:
                if row.get('source') != 'pause' or type(payload.get('paused')) is not bool:
                    raise ValueError('owner pause command required')
                w.pause(payload['paused'],now)
            elif w.s.get('activity'):
                raise ValueError('paused physical action still active')
            elif payload.get('kind') == 'style':
                if row.get('source')!='owner':raise ValueError('Owner styling required')
                receipt['style']=w.style(payload['command'],now)
            elif payload.get('kind') == 'fit':
                spec = payload['command']
                if (row.get('source')!='owner' or spec.get('action') not in
                        ('fit_anchor','fit_scale','fit_default','outfit_pattern')):
                    raise ValueError('owner fit command required')
                receipt['fit'] = w.style(spec,now)
            elif payload.get('kind') == 'supply':
                import textiles
                if row.get('source')!='owner':raise ValueError('Owner textile supply required')
                textiles.supply(w.s, payload['spec'])
            elif payload.get('kind') == 'fabric':
                if row.get('source')!='owner':raise ValueError('Owner fabric control required')
                self.handle_fabric(payload['command'])
            elif payload.get('kind') == 'message':
                # No simulated phone delivery or synthetic sensory result.
                self.event('message', id=row['id'], text=payload['text'])
            else:
                d = payload['decision']
                if not sensenova_manual.is_room_action(d.get('action')):
                    raise ValueError('not a physical action')
                manual = payload.get('manual')
                if manual is not None:
                    if row.get('source')!='manual':
                        raise ValueError('unauthorized manual dispatch')
                    # The Mac has already validated its private dispatch row.
                    # Send the exact selected physical operation only.
                    sensenova_manual.write(w,dict(id=manual['id'],selected=manual['selected'],
                        status='dispatching',command='Owner movement'))
                    w.begin(d,now,manual_room_command=manual['id'])
                else:
                    w.begin(d, now, resident=payload.get('actor') == 'resident',owner_garment=payload.get('ownerGarment'))
            receipt.update(status='admitted', actionId=None if pausing else (w.s.get('activity') or {}).get('id'))
            if receipt['actionId']:
                self.active_input = row['id']
        except (ValueError, KeyError, TypeError) as e:
            receipt.update(status='rejected', reason=str(e)[:240])
        self.next_save = 0
        self.outcomes[row['id']] = receipt
        self.event('input', receipt=receipt)

    def sample(self, begin):
        w = self.world
        with w.lock:
            if self.parked or self.error:
                return dict(execution=dict(parked=True))
            if self.restore_packet is not None:
                return dict(self.previous, execution=dict(restore=True, frame=self.step_id, simulationTime=True,retainedFixture=self.retained_fixture))
            if begin:
                if self.busy:
                    raise ValueError('second simulation writer')
                # One native body sample per solve. Keep the original World
                # timestamps, including action and fit origins. A slow solve
                # or offline handoff must never skip an anatomical sweep.
                now = w.s['time']
                if self.started or self.sequence:
                    now += 1/30
                self.started = True
                old = w.s.get('activity') or {}
                w.tick(now)
                if old and (w.s.get('activity') or {}).get('id')!=old['id']:
                    outcome = w.s.get('lastOutcome') or {}
                    if outcome.get('id')!=old['id']:
                        raise ValueError('missing native outcome')
                    if self.active_input:
                        self.effects[self.active_input] = outcome
                    # Stream a concise notification. The signed-in Mac can
                    # read the exact measurements after durable adoption.
                    fields = ('id','action','ok','uncertain','meaning','receiptStatus','fabricContact')
                    self.event('outcome', command=self.active_input, actionId=old['id'],
                               receipt={k:outcome[k] for k in fields if k in outcome},
                               clock=w.s['clock'],durable=False)
                    self.active_input = None
                    self.next_save = 0
                self.apply(now)
                if not w.s.get('activity') and not w.s.get('paused'):w.comfort_turn(now)
                self.step_id += 1
                self.saving = self.draining or time.monotonic() >= self.next_save
                self.busy = True
            if self.current is None or begin:
                t = w.s['time']
                self.current = dict(w.snapshot(t), portraitDigest=self.portrait, physicalLOD=self.physical_policy,
                                    models=[], snapshotAt=t, screen=False, brain={}, rig=self.rig)
                # Current World deliberately holds passive body time at
                # its last durable wardrobe marker. The hosted owner
                # proposes one actual native body interval to that same
                # accepted parent, never derives it from WAN or wall time.
                q = self.current.get('_wardrobeCheckpoint') or {}
                if (begin and q.get('sha256') and self.current.get('outfitPatternVersion')
                    and not self.current.get('paused') and not self.current.get('actionId')
                    and not self.current.get('moving') and not (self.current.get('sleep') or {}).get('asleep')
                    and not any(self.current.get(k) for k in ('fitMotion','fitDelta','fabricHold','fabricOperation','textileOperation',
                          'directArticulation','directExpression','toolContact','grip','shutter','recording'))
                    and self.current.get('videoFrame') is None
                    and q.get('physicalEpoch') == self.current.get('physicalEpoch')
                    and type(q.get('frameClock')) in (int,float)):
                    self.current.update(clock=q['frameClock']+1/30,passiveBodyInterval=1/30)
            demand = self.render_demand()
            if demand:
                demand = dict(demand, inputSequence=self.camera_for(demand['id']).input_sequence)
            return dict(self.current, observer=demand, fabric=list(self.fabric) or None,
                        execution=dict(frame=self.step_id, eyeDemand=self.eye_demand(),
                                       save=self.saving or self.draining, restore=False, simulationTime=True))

    def eye_demand(self):
        # A request survives a long solve. Repeated reads keep vision live
        # for the consumer without tying the physical clock to its network.
        return self.eye_requested or time.monotonic() < self.eye_until

    def presentation_demand(self):
        # Physical picking stays pinned by render_demand(). Independent
        # presentation still serves all viewers while a grip is active.
        active = [c for c in self.cameras() if c.observer]
        if active:
            c = min(active, key=lambda v: getattr(v,'last_display',0))
            c.last_display = time.monotonic()
            return dict(c.render_request(),inputSequence=c.input_sequence)

    def bind_device(self, device):
        if not isinstance(device,str) or not device or len(device)>1024:
            raise ValueError('no renderer device')
        if self.device is not None and self.device!=device:
            raise ValueError('renderer device changed')
        self.device = device

    def complete(self, packet):
        w = self.world
        with w.lock:
            if (not self.busy or self.packing or not self.active() or packet['frame'] != self.step_id
                    or packet['revision'] != w.s['roomRevision']
                    or packet.get('actionId') != self.current.get('actionId')
                    or packet['clock'] != self.current['clock']):
                raise ValueError('mixed physical boundary')
            self.bind_device(packet.get('device'))
            if self.current.get('outfitPatternVersion') and self.current.get('silk'):
                marker=w.s.get('_wardrobeCheckpoint') or {}
                if (marker.get('frameClock')!=packet['clock'] or marker.get('physicalEpoch')!=self.current.get('physicalEpoch')):
                    raise ValueError('host scene lacks exact accepted wardrobe boundary')
                # A measured candidate earns physical time only after the
                # same current joint checkpoint endpoint accepted it.
                w.s['clock']=packet['clock']
            self.metrics = packet['metrics']
            self.last_render = time.time()
            self.material = packet.get('materialClock') or {}
            if self.saving or (self.draining and packet.get('physical')):
                start = time.perf_counter()
                phys = packet['physical']
                if (not phys or phys['format'] != 'room-physical/1' or not phys.get('payload')
                        or not phys.get('identity') or any(phys['identity'].get(key)!=self.current.get(key)
                        for key in ('clock','roomRevision','physicalEpoch','actionId','portraitDigest',
                                    'x','z','yaw','outfit','wardrobeFitScales','silk'))):
                    raise ValueError('missing physical history')
                if self.silk and self.material.get('attemptedSteps',0):
                    accepted = (w.s.get('quiltSurface') or {}).get('materialClock')
                    if self.material != accepted:
                        raise ValueError('unacknowledged quilt')
                # Only the renderer holds the write token (busy). Copy the
                # mutable control records and freeze the smaller World fields
                # before dropping the lock. The physical payload belongs to
                # this request and is never shared with a camera or another
                # author. Leave camera, input and lease service running while
                # compressing the large numerical record.
                snapshot = dict(format=FORMAT, state=w.s, sample=self.current, controls=controls(w),
                                portrait=self.portrait, source=self.source, sequence=self.step_id,
                                lastOrder=self.last_applied, outcomes=self.outcomes,
                                activeInput=self.active_input,effects=self.effects)
                if getattr(self,'production_origin',False):snapshot['productionOrigin']=True
                # Copy the actual current wardrobe slot and immutable BRP1
                # dependencies while the joint boundary is still owned.
                if self.current.get('outfitPatternVersion') and self.current.get('silk'):
                    snapshot['wardrobeCustody'] = execution_custody.export_current(w,self.portrait)
                frozen = json.dumps(snapshot,allow_nan=False,separators=(',',':')).encode()
                self.packing = True
            else:
                self.busy = False
                return
        try:
            parts = (frozen[:-1],b',"physical":',
                     json.dumps(phys,allow_nan=False,separators=(',',':')).encode(),b'}')
            if self.mode=='remote':
                blob,blocks = execution_checkpoint.encode(parts,LIMIT)
            else:
                import io
                buffer = io.BytesIO()
                with gzip.GzipFile(fileobj=buffer,mode='wb',compresslevel=1,mtime=0) as output:
                    for part in parts:
                        output.write(part)
                    if output.tell()>LIMIT:
                        raise ValueError('oversize checkpoint')
                blob,blocks = buffer.getvalue(),()
            with w.lock:
                if not self.active() or self.step_id != snapshot['sequence'] or self.error:
                    raise ValueError('retired while saving physical history')
                self.latest = blob
                self.transfer_slot = blob,blocks
                self.metrics['checkpointMs'] = elapsed_ms(start)
                self.metrics['checkpointBytes'] = len(blob)
                self.sequence = self.step_id
                self.next_save = time.monotonic()+5
                if self.draining:
                    self.parked = True
                self.busy = False
        finally:
            with w.lock:
                self.packing = False

    def numerical(self, q, request_bytes):
        # All dependent traffic is loopback. Preserve the exact endpoint
        # validation in the renderer and report actual finish receipts only.
        def valid(message):
            owner = message.get('owner', {})
            keys = ['roomRevision', 'physicalEpoch', 'actionId']
            if 'physicalElapsed' in owner:
                keys.append('physicalElapsed')
            with self.world.lock:
                return (self.active() and self.busy and not self.error and self.current is not None
                        and all(self.current.get(k) == owner.get(k) for k in keys))

        start = time.perf_counter()
        with self.local_physical.lock:
            domain=q.get('domain','wardrobe')
            # The service validates the domain before any owned numerical work.
            known=isinstance(domain,str) and domain in ('wardrobe','room','cross')
            if known and q.get('kind')=='local-physical-finish':
                pending=self.pending_numerical.get(domain)
                if not pending or pending[:2]!=(q.get('session'),q.get('seq')):
                    return dict(mode='local',reason='Unmatched numerical endpoint')
            result = self.local_physical.call(q, valid)
            row = dict(self.solver)
            row['calls'] += 1
            row['requestBytes'] += request_bytes
            row['wallMs'] += elapsed_ms(start)
            mode = result['mode']
            if mode == 'local-physical-candidate':
                receipt = result['receipt']
                self.pending_numerical[domain] = (result['session'], receipt['seq'], receipt['acceptedSeconds'])
                row['proposals'] += 1
                row['mode'] = 'provisional'
            elif mode == 'local-physical-finished' and result['accepted']:
                session, seq, seconds = self.pending_numerical[domain]
                if (session, seq) != (result['session'], result['seq']):
                    raise ValueError('Unmatched numerical endpoint')
                proof = result['numerical']
                row.update(mode='device-accepted', device=proof['device'])
                row['deviceIntervals'] += proof.get('deviceIntervals', 0)
                row['portableIntervals'] = row.get('portableIntervals',0) + proof.get('portableIntervals',0)
                row['metalFullIntervals'] = row.get('metalFullIntervals',0) + proof.get('metalFullIntervals',0)
                row['acceptSeconds'] += seconds  # per contact set, not integrated Room time
                row['accepted'] += int(seconds > 0)
                row['contacts'] += int(seconds == 0)
                self.pending_numerical.pop(domain,None)
            elif mode == 'local-physical-finished':
                row['declined'] += 1
                row['mode'] = 'candidate-rejected'
                self.pending_numerical.pop(domain,None)
            elif mode == 'local':
                row['cpuFallbacks'] += 1
                row.update(mode='cpu-fallback', lastReason=result.get('reason', '')[:240])
                if known and self.local_physical.domains[domain].key != (self.pending_numerical.get(domain) or (None,))[0]:
                    self.pending_numerical.pop(domain,None)
            elif mode in ('closed','superseded') and known:
                pending=self.pending_numerical.get(domain)
                if pending and pending[0]==q.get('session'):self.pending_numerical.pop(domain,None)
            self.solver = row
            return result

    def status(self):
        ru = resource.getrusage(resource.RUSAGE_SELF)
        return dict(host_id=self.host, epoch=self.epoch, ready=self.ready and not self.error,
                    sequence=getattr(self,'sequence',0), physicalSequence=self.step_id,
                    clock=self.world.s['clock'] if self.world else 0,
                    serverTime=time.time(), metrics=dict(self.metrics), sensors=dict(self.sensors),
                    device=self.device, materialClock=self.material, error=self.error,
                    busy=self.busy, parked=self.parked, frames=self.frame_id,
                    queued=[dict(id=q['id'],order=q['order']) for q in self.commands] if self.parked else [],
                    resources=dict(processCpu=ru.ru_utime+ru.ru_stime, peakRss=ru.ru_maxrss,
                                   peakRssBytes=ru.ru_maxrss*(1 if sys.platform=='darwin' else 1024),
                                   loadAverage1m=os.getloadavg()[0]),
                    contact=self.telemetry, batch=self.batch, solver=self.solver,
                    solverDomains=getattr(self.local_physical,'latest_by_domain',{}), lastEvent=self.event_id)

    def close(self):
        self.stop.set()
        try:
            self._close_browser()
        finally:
            try:
                if self.local_physical:self.local_physical.close()
            finally:
                try:
                    if getattr(self,'textile_sessions',None):self.textile_sessions.close()
                finally:
                    if self.world:self.world.db.close()

    def _close_browser(self):
        if self.child:
            # Own a separate process group for this disposable renderer. A
            # stopped browser parent alone does not mean its profile writers
            # and subprocesses are quiescent. Never signal the caller group.
            group=self.child.pid
            def signal_group(sig):
                try:os.killpg(group,sig);return True
                except ProcessLookupError:return False
                except PermissionError:
                    if sig==0 and self.child.poll() is not None:
                        # Parent exited; this group is no longer ours to signal.
                        return False
                    raise
            if signal_group(signal.SIGTERM):
                until=time.monotonic()+5
                while time.monotonic()<until:
                    self.child.poll()
                    if not signal_group(0):break
                    time.sleep(.02)
                else:
                    signal_group(signal.SIGKILL)
            self.child.wait()


class Handler(server.Handler):
    """No underlying owner/admin endpoints are exposed on the worker."""
    protocol_version = 'HTTP/1.0'

    def route(self):
        self.connection.settimeout(60)
        r = self.server.resident
        path = urlsplit(self.path).path
        verb = self.command
        if path == '/' and verb == 'GET':
            return self.reply(200,self.server.page,'text/html; charset=utf-8')
        if path == '/view' and verb == 'GET':
            return self.file(ROOT/'web','host_view.html')
        auth = self.headers.get('Authorization','').encode()
        def has(key):
            return hmac.compare_digest(auth,('Bearer '+key).encode())
        if has(r.keys['renderer']):
            if not r.active() or not r.prepared or r.parked:
                return self.reply(409)
            return self.render(r,path,verb)
        if self.headers.get('X-Room-Epoch') != str(r.epoch):
            return self.reply(409)
        admin = has(r.keys['owner'])
        if admin and path == '/host/challenge' and verb == 'GET':
            with r.lock:
                r.challenge = secrets.token_hex(24),time.monotonic()
                nonce = r.challenge[0]
            return self.reply(200,dict(nonce=nonce,host_id=r.host,epoch=r.epoch))
        if admin and path == '/host/renew' and verb == 'POST':
            r.renew(**self.data())
            return self.reply()
        if not r.active():
            return self.reply(409)
        if (admin or has(r.view_key)) and path == '/api/observer' and verb == 'POST' and r.ready:
            return self.view(r,self.data())
        if (admin or has(r.sense_key)) and r.ready:
            if path == '/host/events' and verb == 'POST':
                after = self.data()['after']
                if type(after) is not int or after < 0:
                    raise ValueError('invalid event cursor')
                with r.world.lock:
                    rows = [e for e in r.events if e['sequence']>after]
                    head = r.event_id
                return self.reply(200,dict(host=r.host,epoch=r.epoch,events=rows,
                                  lastSequence=head,gap=head!=after+len(rows)))
            if path == '/host/measurements' and verb == 'GET':
                with r.world.lock:
                    r.eye_until = time.monotonic()+8
                    if not r.eye:
                        r.eye_requested = True
                    samples = dict(r.sensors)
                return self.reply(200,dict(host=r.host,epoch=r.epoch,sensors=samples))
            if path == '/host/eye' and verb == 'POST':
                return self.eye(r,self.data())
        if not admin:
            return self.reply(403)
        if path == '/host/status' and verb == 'GET':
            return self.reply(200,r.status())
        if path == '/host/model' and verb == 'PUT' and not r.world:
            data = self.body(LIMIT)
            if digest(data) != self.headers.get('X-Model-Sha256'):
                raise ValueError('asset mismatch')
            with r.lock:
                if r.world:
                    raise ValueError('already started')
                with (r.portrait_folder/'portrait.gz').open('xb') as f:
                    f.write(data)
            return self.reply()
        if path == '/host/start' and verb == 'POST':
            r.load(self.body(LIMIT))
            r.launch(self.server.browser_command)
            return self.reply()
        if path == '/host/stop' and verb == 'POST':
            r.stop.set()
            return self.reply()
        if not r.ready:
            return self.reply(409)
        if path == '/host/command' and verb == 'POST':
            r.queue(self.data(1<<20))
            return self.reply(202)
        if path == '/host/drain' and verb == 'POST':
            with r.world.lock:
                r.draining = True
                if not r.busy and r.sequence == r.step_id and r.sequence:
                    r.parked = True
            return self.reply(202)
        if path == '/host/source' and verb == 'POST':
            import execution_source_custody
            q=self.data()
            with r.world.lock:
                package=execution_source_custody.export_source(r.world,r.data,q['id'])
                rec=package['receipt']
                if rec['digest']!=q.get('digest') or rec['clock']!=q.get('clock'):
                    raise ValueError('Changed requested archived source')
            return self.reply(200,package)
        if path == '/host/checkpoint' and verb == 'GET':
            data = r.latest
            if r.mode=='remote':
                data,r.sent_index = execution_checkpoint.transfer(
                    r.transfer_slot,r.sent_index,self.headers.get('X-Room-Base'))
            return self.reply(200,data,'application/octet-stream')
        if path == '/host/ack' and verb == 'POST':
            ack = self.data()
            with r.world.lock:
                for k in ack['ids']:
                    r.outcomes.pop(k,None)
                for k in ack.get('effects',[]):
                    r.effects.pop(k,None)
            return self.reply()
        return self.reply(404)

    def eye(self,r,q):
        if (type(q['after']) is not int or q['after'] < -1
                or any(type(q[k]) not in (float,int) or not math.isfinite(q[k]) for k in ('maxAge','notBefore'))
                or q['maxAge'] <= 0):
            raise ValueError('invalid eye cursor')
        with r.world.lock:
            r.eye_until = time.monotonic()+8
            sample = r.sensors.get('eye')
            if (not sample or sample['pending'] or sample['sequence'] <= q['after']
                    or sample['capturedAt'] < q['notBefore']
                    or sample['revision'] != r.world.s['roomRevision']
                    or sample['actionId'] != (r.world.s.get('activity') or {}).get('id')
                    or not 0 <= time.time()-sample['capturedAt'] <= q['maxAge']):
                r.eye_requested = True
                return self.reply(204,b'')
            image = r.eye
            head = json.dumps(dict(sample,epoch=r.epoch,host=r.host,sha256=digest(image))).encode()
        return self.reply(200,struct.pack('!I',len(head))+head+image,'application/x-room-eye')

    def render(self,r,path,verb):
        w = r.world
        if path in ('/api/state','/host/next') and verb == 'GET':
            return self.reply(200,r.sample(path == '/host/next'))
        if path == '/host/progress' and verb == 'GET':
            # The material sweep checks sceneVersion and camera/stop demand.
            # It already owns the mesh and Float64 histories on this host.
            state = r.sample(False)
            fields = ('roomRevision','physicalEpoch','actionId','portraitDigest','silk','outfit',
                      'wardrobeFitScales','objects','physicalElapsed','observer','execution','handset')
            current = {k:state[k] for k in fields if k in state}
            for k,fields in (('textiles',('seq','epoch')),('quiltSurface',('seq',))):
                if state.get(k) is not None:
                    current[k] = {f:state[k][f] for f in fields if f in state[k]}
            return self.reply(200,current)
        if path == '/host/device' and verb == 'POST':
            row = self.data()
            with w.lock:
                r.bind_device(row.get('device'))
            return self.reply()
        if path == '/host/camera' and verb == 'GET':
            # Only the local display renderer can query live camera demand.
            # Never re-read a mesh or manufacture an extra physical sample.
            with w.lock:
                demand = r.presentation_demand()
                revision = w.s['roomRevision']
                eye = r.eye_demand()
            return self.reply(200,dict(revision=revision,demand=demand,eyeDemand=eye))
        if path == '/host/restore' and verb == 'GET':
            return self.reply(200,r.restore_packet)
        if path == '/host/restored' and verb == 'POST':
            row = self.data()
            with w.lock:
                if (r.restore_packet is None or row['receipt'].get('readback') is not True
                        or (r.silk and row['receipt']['materialClock'] != r.material)):
                    raise ValueError('bad restored clock')
                r.bind_device(row.get('device'))
                r.current = r.restore_packet = None
                r.retained_fixture = False
                r.ready = True
            return self.reply()
        if path == '/host/failure' and verb == 'POST':
            error = self.data()
            r.error = r.error or error
            return self.reply()
        if path == '/host/complete' and verb == 'POST':
            try:
                packet = self.data(LIMIT)
                with w.lock:
                    # An in-flight solve can predate the drain request.
                    # Request its exact history before starting another step.
                    if (r.draining and r.busy and not packet.get('physical')
                            and packet.get('frame') == r.step_id):
                        r.saving = True
                        return self.reply(200,dict(capture=True))
                r.complete(packet)
            except ValueError as exc:
                r.error = dict(message=str(exc))
                raise
            return self.reply()
        if path == '/api/observer' and verb == 'PUT':
            data = self.body(1500000)
            meta = json.loads(self.headers['X-Rendered-Meta'])
            if not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
                raise ValueError('bad image')
            with w.lock:
                c = r.camera_for(self.headers['X-Observer'])
                if (self.headers['X-Room-Revision'] != w.s['roomRevision']
                        or meta['renderFrame'] > r.step_id or meta.get('inputSequence') != c.input_sequence
                        or meta['renderFrame'] < getattr(c,'render_frame',0)):
                    return self.reply(409)
                previous = getattr(c,'metadata',None)
                if previous and (meta.get('durableView') and not previous.get('durableView') or
                        meta['capturedAt']<previous['capturedAt'] or
                        meta['renderFrame']<previous['renderFrame']):
                    return self.reply(409)
                import capture_refinement
                source_marker=json.loads(self.headers.get('X-Capture-Source','null'))
                record=capture_refinement.retained(w.db,source_marker.get('id')) if isinstance(source_marker,dict) else None
                source=None
                if r.portrait:
                    if (not record or record['clock']!=source_marker.get('clock')
                            or record['clock']!=meta.get('bodyClock')
                            or record['roomRevision']!=w.s['roomRevision']
                            or record.get('physicalEpoch')!=w.s.get('physicalEpoch')
                            or record['portraitDigest']!=r.portrait):
                        return self.reply(409,{'error':'Accepted owner source unavailable'})
                    source={k:record[k] for k in ('id','clock','capturedAt','cameraBases')}
                    source['sourceDigest']=record['digest']
                    if 'display' in source_marker:
                        source['display']=view_capture.displayed_camera(source_marker['display'],c.observer['lens'])
                c.accept_observer(self.headers['X-Observer'],self.headers['X-Room-Revision'],
                                  self.headers.get('X-View',''),data,self.headers.get('X-Observer-Pose'),
                                  self.headers.get('X-Observer-Outfit'),capture_source=source)
                r.frame_id += 1
                c.render_frame = meta['renderFrame']
                c.metadata = dict(meta,frameSequence=r.frame_id,physicalSequence=c.render_frame,
                                  acceptedSteps=meta.get('acceptedSteps'),
                                  attemptedSteps=meta.get('attemptedSteps'),sourceReceipt=record)
            return self.reply()
        if path == '/api/appearance' and verb == 'PUT':
            import appearance
            d = self.data(12<<20,renderer_gzip=True)
            with w.lock:
                captured = float(self.headers['X-Captured-At'])
                if (not r.busy or int(self.headers['X-Host-Frame'])!=r.step_id
                        or d.get('clock')!=r.current['clock'] or not 0<=time.time()-captured<=5):
                    return self.reply(409)
                previous = getattr(w,'articulation_observation',None)
                ok = appearance.receive(w,d,w.s['time'])
                if ok:
                    measured = getattr(w,'articulation_observation',None)
                    tactile = (measured is not previous and measured is not None
                               and measured['clock']==d['clock']
                               and measured.get('tactile',{}).get('status')=='measured')
                    r.sensors['body'] = dict(sequence=r.step_id, bodyClock=d['clock'],
                            capturedAt=captured, pending=d.get('sampleScope')=='body-before-room',
                            actionId=d.get('actionId'),revision=d.get('revision'))
                    if tactile:
                        r.sensors['tactile'] = dict(r.sensors['body'])
                    import articulation
                    sample = w.appearance(w.s['time'])
                    sample['articulation'] = articulation.model_view(sample.get('articulation'))
                    r.event('body',sample=r.sensors['body'],appearance=sample)
            return self.reply(200,dict(accepted=ok))
        if path == '/api/eye' and verb == 'PUT':
            data = self.body(1500000)
            if self.headers.get('X-Eye-Source'):
                import capture_refinement
                import resident_eye
                marker=json.loads(self.headers['X-Eye-Source'])
                seq=int(self.headers['X-Host-Frame'])
                with w.lock,w.db:
                    if (self.headers.get('X-Presentation-Session')!=r.presentation_session
                            or seq!=r.step_id or not r.current
                            or marker.get('clock')!=r.current['clock']
                            or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9')):
                        return self.reply(409)
                    record=capture_refinement.retained(w.db,marker.get('id'))
                    accepted=resident_eye.accept(r,data,record,marker,time.time())
                    if accepted:
                        material=dict(r.eye_material)
                        if not material['pending']:r.eye_requested=False
                        r.sensors['eye']=execution_observations.header(r,dict(sequence=seq,
                            capturedAt=material['capturedAt'],revision=r.eye_revision,bodyClock=material['bodyClock'],
                            pending=material['pending'],actionId=(w.s.get('activity') or {}).get('id'),material=material))
                        capture_refinement.acknowledge_delivery(w.db,'resident-eye:'+r.presentation_session,record['id'],())
                    return self.reply(200,dict(accepted=accepted,sourceId=r.eye_material['sourceId']))
            if getattr(r,'production_origin',False):
                # A real migrated native rig must supply its exact archive.
                return self.reply(409,{'error':'Accepted eye source required'})
            material = json.loads(self.headers['X-Material-Freshness'])
            seq = int(self.headers['X-Host-Frame'])
            at = float(self.headers['X-Captured-At'])
            if not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
                raise ValueError('invalid image')
            with w.lock:
                if (seq != r.step_id or self.headers['X-Room-Revision'] != w.s['roomRevision']
                        or type(material.get('pending')) is not bool
                        or not r.current or material.get('bodyClock')!=r.current['clock']
                        or not 0 <= time.time()-at <= 5):
                    return self.reply(409)
                prior = r.sensors.get('eye')
                # A pending image is ineligible for inference. A newly
                # captured final image can supersede it at the same pose.
                if prior and (seq < prior['sequence'] or at < prior['capturedAt']
                        or seq == prior['sequence'] and (not prior['pending'] or material['pending'])):
                    return self.reply(409)
                r.eye, r.eye_at, r.eye_material = data,at,material
                if not material['pending']:
                    r.eye_requested = False
                r.eye_revision = w.s['roomRevision']
                r.sensors['eye'] = execution_observations.header(r,dict(sequence=seq,capturedAt=at,revision=r.eye_revision,
                    bodyClock=material['bodyClock'],pending=material['pending'],
                    actionId=(w.s.get('activity') or {}).get('id'),material=material))
            return self.reply()
        if path in ('/api/wardrobe-checkpoint','/api/room-material-checkpoint') and verb=='PUT':
            if not r.busy or self.client_address[0]!='127.0.0.1':return self.reply(409)
            return super().route()
        if path=='/api/wardrobe-checkpoint' and verb=='GET':
            return super().route()
        if path=='/api/capture-source' and verb=='PUT':
            # The exact accepted source archive may complete after the
            # next physical boundary. Session/pins remain validated by the
            # existing live capture-refinement receiver on this same host.
            if self.client_address[0]!='127.0.0.1':return self.reply(403)
            return super().route()
        if path == '/api/textile-local-physical' and verb == 'POST' and r.local_physical:
            if self.client_address[0]!='127.0.0.1':return self.reply(403)
            q=self.data(r.local_physical.payload_limit(),renderer_gzip=True)
            if not isinstance(q.get("kind"),str) or not q["kind"].startswith("local-physical-"):
                return self.reply(200,dict(mode='local',reason='Dependent remote batch is not colocated physical input'))
            return self.reply(200, r.numerical(q, int(self.headers['Content-Length'])))
        if path == '/api/textile-session' and verb == 'POST' and r.mode == 'batch':
            # Reuse the actual verified catalog from the Mac. No session is
            # opened on any unverified kernel or on a colocated worker.
            q = self.data(32<<20, renderer_gzip=True)
            def valid(message):
                owner = message.get('owner',{})
                keys = ['roomRevision','physicalEpoch','actionId']
                if 'physicalElapsed' in owner:
                    keys.append('physicalElapsed')
                with w.lock:
                    return r.active() and all(r.current.get(k)==owner.get(k) for k in keys)
            if not getattr(r,'textile_sessions',None):
                return self.reply(200,dict(mode='local',reason='No verified session available'))
            response = r.textile_sessions.call(q,valid)
            if q.get('kind')=='batch':
                r.batch = dict(mode=response.get('mode'),reason=response.get('reason'),
                               calls=r.batch.get('calls',0)+1,
                               remote=r.batch.get('remote',0)+int(response.get('mode')=='remote'),
                               metrics=response.get('metrics'))
            return self.reply(200,response)
        if ((verb == 'GET' and path in ('/model/portrait.gz','/api/screen.jpg'))
                or (verb == 'POST' and path == '/api/native-contact')
                or (verb == 'PUT' and path in ('/api/room-fabric','/api/textiles','/api/lens','/api/capture-physical','/api/view-capture','/api/fabric'))):
            start = time.perf_counter()
            result = super().route()
            if path == '/api/native-contact':
                r.telemetry = dict(calls=r.telemetry.get('calls',0)+1,
                                   wallMs=r.telemetry.get('wallMs',0)+elapsed_ms(start))
            return result
        return self.reply(403)

    def view(self,r,q):
        key = q.pop('viewer')
        capture_ack=q.pop('captureAck',None)
        raw_pending=q.pop('capturePending',[])
        pending={x for x in raw_pending if isinstance(x,str)} if isinstance(raw_pending,list) else set()
        seq = q.pop('inputSequence')
        window = q.pop('window',240)
        stream = q.pop('stream',False)
        control = q.pop('control',False)
        envelope=q.pop('frameEnvelope',False);exact=q.pop('exactPose',False);after=q.pop('after',None)
        if (not isinstance(key,str) or not key or type(seq) is not int or seq < 1
                or type(window) is not int or not 0 < window <= 240
                or (stream,control) not in ((True,False),(False,True),(False,False))
                or type(exact) is not bool or type(envelope) is not bool
                or not (stream or control) and not envelope or not q.pop('waitForFrame')):
            raise ValueError('invalid control')
        with r.world.lock:
            prior=r.inputs.get(key,-1)
            if seq<prior or seq==prior and r.input_controls.get(key)!=q:
                return self.reply(409)
            camera = r.viewer(key)
            if isinstance(capture_ack,str):
                import capture_refinement
                with r.world.db:
                    capture_refinement.acknowledge_delivery(r.world.db,camera.capture_viewer_key,capture_ack,pending)
                if capture_ack in camera.capture_source_history:
                    camera.capture_source_history.intersection_update({capture_ack,(camera.observer_capture_source or {}).get('id')}|pending)
            if control and not camera.stream_token:
                return self.reply(409)
            camera.observe(q,wait=True)
            camera.input_sequence = r.inputs[key] = seq
            r.input_controls[key]=dict(q)
            if stream:
                stream_token=secrets.token_hex(16)
                camera.stream_token=stream_token
            ready=camera.observer_ready
            generation=camera.observer['id']
        if control:
            return self.reply()
        if not stream:
            ready.wait(.65)
            with r.world.lock:
                current=camera.observer_demand()
                same=current and current['id']==generation and camera.input_sequence==seq
                same_pose=(not exact or same and camera.observer_pose and
                    json.loads(camera.observer_pose)==server.camera_pose(q))
                frame=b''
                meta=dict(epoch=r.epoch,id=generation,revision=r.world.s['roomRevision'],lens=q['lens'],
                    inputSequence=seq,waiting=True,current=False)
                if same and camera.observer_frame and same_pose:
                    meta['current']=after==camera.frame_cursor
                    if not meta['current']:
                        source=({k:v for k,v in camera.observer_capture_source.items() if k!='cameraBases'}
                                if camera.observer_capture_source else None)
                        meta.update(camera.metadata,waiting=False,pose=camera.observer_pose,
                            captureSource=source,view=camera.observer_context[2])
                        frame=camera.observer_frame[3]
                head=json.dumps(meta,separators=(',',':')).encode()
            return self.reply(200,struct.pack('!II',4+len(head)+len(frame),len(head))+head+frame,'application/octet-stream')
        try:
            self.camera_stream(r,camera,stream_token,window)
        finally:
            with r.world.lock:
                if camera.stream_token == stream_token:
                    camera.stream_token = None
                    if not camera.owns_grip():
                        camera.observer_until = 0
                        camera.observer_ready.set()
                        r.cameras()
                    # Bound the stale input ledger for disconnected pages.
                    if len(r.inputs)>256:
                        for old in list(r.inputs):
                            if old not in r.viewers:
                                del r.inputs[old];r.input_controls.pop(old,None)
                                break

    def camera_stream(self,r,camera,seq,window):
        self.stream_headers(5)
        sent = -1
        end = time.monotonic()+window
        while r.active() and not r.parked and time.monotonic()<end:
            with r.world.lock:
                demand = camera.observer_demand()
                if camera.stream_token != seq or not demand:
                    return
                camera.observer_until = time.monotonic()+8
                event = camera.observer_ready
                meta = dict(epoch=r.epoch,busy=r.busy,seq=r.frame_id,lens=demand['lens'],
                            id=demand['id'],inputSequence=camera.input_sequence,
                            revision=r.world.s['roomRevision'],waiting=True,
                            acceptedSteps=r.material.get('acceptedSteps'),
                            attemptedSteps=r.material.get('attemptedSteps'))
                frame = b''
                if camera.observer_frame and camera.metadata['frameSequence']>sent:
                    source=({k:v for k,v in camera.observer_capture_source.items() if k!='cameraBases'}
                            if camera.observer_capture_source else None)
                    meta.update(camera.metadata,waiting=False,pose=camera.observer_pose,
                                captureSource=source,view=camera.observer_context[2])
                    frame = camera.observer_frame[3]
                    sent = meta['frameSequence']
            head = json.dumps(meta,separators=(',',':')).encode()
            self.wfile.write(struct.pack('!II',4+len(head)+len(frame),len(head))+head+frame)
            event.wait(.35)


class HostServer(server.Server):
    def __init__(self, room, port=0, browser_command=None):
        self.resident = room
        self.browser_command = browser_command
        page = ROOT/'host_bundle.html'
        self.page = page.read_bytes() if page.exists() else server.owner_page()
        server.ThreadingHTTPServer.__init__(self,('127.0.0.1',port),Handler)
        room.port = self.server_port
        self.native_contact = NativeSparse(room.data/'native-contact-cache')

    def run(self):
        r = self.resident
        self.timeout = .2
        cold = time.monotonic()+120
        try:
            while not r.stop.is_set() and (r.active() if r.deadline else time.monotonic()<cold):
                self.handle_request()
                if r.child and r.child.poll() is not None:
                    r.error = dict(message='renderer exited',code=r.child.returncode)
        finally:
            r.close()
            self.server_close()


def main():
    args = argparse.ArgumentParser()
    args.add_argument('--epoch',type=int,required=True)
    args.add_argument('--port',type=int,required=True)
    options = args.parse_args()
    config = json.loads(sys.stdin.buffer.readline(16384))
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='execution-') as d:
        HostServer(Room(Path(d),config,options.epoch),options.port).run()


if __name__ == '__main__':
    main()
