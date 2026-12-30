"""Long-lived placement and consumer bindings for the enrolled Room.

The scheduler owns neither a device nor a provider lifecycle. An idle primary
must pass a fresh guarded probe AND have a same-build measured trial. A failed
outbound launch or a lost worker returns to the existing CPU implementation.
"""
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import uuid

import execution_placement as placement
import execution_host as host
from execution_authority import ExecutionAuthority, Fenced
from execution_director import Director
from execution_gateway import ViewGateway
import inference_observations
import sensenova_manual
import vast_compute

FAILURES = placement.ERRORS + (http.client.HTTPException,)


def resources(catalog):
    """One outer budget counts both the visual and numerical descendants."""
    release = json.loads((catalog/'release.json').read_bytes())
    spec = json.loads((catalog/'manifest.json').read_bytes())['cuda']
    return dict(memory_bytes=(4<<30)+release['memory_bytes'], cpu=2, pids=512+release['pids'],
                gpu_bytes=(2<<30)+spec['vram_bytes'],
                primary_reserve_gpu_bytes=max(16<<30,spec['reserve_bytes']))


def discover(settings, catalog, errors):
    try:
        return placement.available(settings, errors=errors, **resources(catalog))
    except FAILURES as exc:
        errors.append('No matching CUDA release: '+type(exc).__name__)
        return []


class Supervisor:
    def __init__(self, director, catalog, trials, stop, *, refresh=60, margin=90, scene=None):
        self.director = director
        self.catalog, self.trials, self.stop = catalog, trials, stop
        self.margin, self.refresh = margin, refresh
        self.errors = []
        self.last = None
        self.scene = scene
        self.selection = self.failed = None

    def evidence(self):
        raw = self.trials.read_bytes()
        results = json.loads(raw)
        if self.scene and self.scene() != (results['portrait'],results['outfit']):
            raise ValueError('Different enrolled scene')
        if results['bundle'] != json.loads((self.catalog/'release.json').read_bytes())['bundle']:
            raise ValueError('Different solver release')
        return host.digest(raw), results

    def retained(self):
        try:
            return self.selection == self.evidence()[0]
        except FAILURES:
            return False

    def choose(self):
        from execution_cuda import configuration, prepare
        self.errors = []
        try:
            identity,results = self.evidence()
            if identity==self.failed:
                raise ValueError('Previous device fallback requires fresh measurements')
            local = placement.Trial(**results['local'])
            if not local.valid() or local.source_sha256 != self.director.source:
                raise ValueError('Calibration source drift')
            candidates = []
            for target in discover(self.director.settings,self.catalog,self.errors):
                if float(target.host.row['deadline']) <= time.time()+self.margin:
                    continue
                measured = results['remote'].get(target.key)
                if measured:
                    configuration(self.director.root,self.catalog,target)
                    candidates.append((target,placement.Trial(**measured)))
            winner = placement.choose(local,candidates,horizon_s=results['horizon_s'])
            # Keep the CPU clock running during cache verification/staging.
            if winner:
                prepare(self.director.settings,self.director.root,self.catalog,
                        winner,margin=self.margin)
                self.selection = identity
                return winner if self.retained() else None
        except FAILURES as exc:
            self.errors.append('No current qualified placement: '+type(exc).__name__)
            return None

    def run(self, bind, unbind):
        # Bind the CPU immediately. Probe while it is working. A failed launch
        # always takes the local leg first, even if its lease is still listed.
        target = None
        d = self.director
        while not self.stop.is_set():
            while d.authority.status()['active']:
                if self.stop.wait(.25):
                    return
            successor = None
            try:
                with d.run(target,physical_catalog=self.catalog if target else None,
                           timeout=600) as ch:
                    try:
                        bind(ch)
                        retry = time.monotonic() + (self.refresh if self.last else 0)
                        while not self.stop.is_set():
                            if ch.done.wait(.25):
                                raise ch.failure or Fenced('Room stopped')
                            if target:
                                remaining = float(target.host.row['deadline'])-time.time()
                                if getattr(ch,'device_fallback',False):
                                    self.failed = self.selection
                                    self.last = dict(host=target.key,at=time.time(),failure='DeviceFallback',
                                                     reason='CUDA yielded to the local solver')
                                if (remaining <= self.margin or (self.failed and self.failed==self.selection)
                                        or not self.retained()):
                                    ch.drain(timeout=max(1,min(600,remaining-1)))
                                    break
                            elif time.monotonic() >= retry:
                                candidate = self.choose()
                                retry = time.monotonic()+self.refresh
                                if candidate and not self.stop.is_set() and ch.current():
                                    ch.drain(timeout=600)
                                    if self.retained():
                                        successor = candidate
                                    break
                        if self.stop.is_set() and not ch.done.is_set():
                            ch.drain(timeout=600)
                    finally:
                        unbind(ch)
            except FAILURES as exc:
                self.last = dict(host=target.key if target else 'local',
                                 at=time.time(),failure=type(exc).__name__,reason=str(exc)[:180])
                if not target:
                    self.stop.wait(3)
                successor = None
            target = successor


class Service:
    """Mac control plane. The only clock advancing body state is Room.sample."""
    def __init__(self, app, *, initial_origin=None):
        self.app = app
        self.initial_origin = initial_origin
        self.root = app.data/'execution'
        self.root.mkdir(mode=0o700,exist_ok=True)
        self.authority = ExecutionAuthority(self.root/'authority.sqlite')
        app.execution_gateway = self.gateway = ViewGateway(self.authority)
        self.gateway.on_ack=self.local_source_ack
        self.worker = self.channel = self.supervisor = None
        self.observed = {}
        self.failure = None
        self.pause_request = None
        self.prepare_id = None
        self.prepare_session = None
        self.prepare_source = None
        self.origin_path = self.root/'initial-origin.gz'
        self.mode_path = self.root/'owner-mode.json'

    def arm(self):
        """Explicit authenticated owner request; local body remains authoritative
        until a real renderer returns one full accepted checkpoint.
        """
        from execution_sources import stage
        w=self.app.world
        if self.authority.status()['seeded'] or getattr(w,'execution_service',None):
            raise ValueError('Existing execution authority must be resumed, not replaced')
        with stage() as (_,files,source):self.prepare_source=source
        with w.lock:
            session=getattr(self.app,'presentation_session',None)
            if not session or getattr(w,'execution_service',None):
                raise ValueError('No active local physical renderer')
            self.prepare_id=uuid.uuid4().hex
            self.prepare_session=session
            self.app.execution_candidate=self
            return dict(status='awaiting-accepted-boundary',id=self.prepare_id)

    def renderer_request(self,session):
        if self.prepare_id and session:
            # Recover an actual replaced renderer without losing the same
            # still-unfulfilled owner handoff request.
            self.prepare_session=session
            return dict(id=self.prepare_id,session=session)

    def local_source_ack(self,viewer,source,pending):
        import capture_refinement
        w=self.app.world
        with w.lock,w.db:
            capture_refinement.acknowledge_delivery(w.db,viewer,source,pending)

    @staticmethod
    def _atomic(path,data):
        fd,tmp=tempfile.mkstemp(prefix='.host-prepare-',dir=path.parent)
        try:
            with os.fdopen(fd,'wb') as out:out.write(data);out.flush();os.fsync(out.fileno())
            os.replace(tmp,path)
            fd=os.open(path.parent,os.O_RDONLY)
            try:os.fsync(fd)
            finally:os.close(fd)
        finally:Path(tmp).unlink(missing_ok=True)

    def accept_origin(self,packet,session):
        from execution_sources import production_origin
        w=self.app.world
        with w.lock:
            if (packet.get('id')!=self.prepare_id or session!=self.prepare_session
                    or session!=getattr(self.app,'presentation_session',None)
                    or getattr(w,'execution_service',None)):
                raise ValueError('Superseded local migration request')
            with tempfile.TemporaryDirectory(prefix='room-exact-origin-') as tmp:
                data=production_origin(w,packet['sample'],packet['physical'],self.app.portrait,self.prepare_source,Path(tmp))
            row=host.unpack(data)
            self._atomic(self.origin_path,data)
            # The exact recoverable origin precedes the durable mode fence.
            # If interrupted between mode and seed, startup recovers that
            # verified origin rather than starting a second renderer.
            self._atomic(self.mode_path,json.dumps(dict(format='room-owner-mode/1',mode='hosted',
                origin=host.digest(data),source=self.prepare_source),separators=(',',':')).encode())
            self.authority.seed(data,clock=row['state']['clock'])
            w.execution_service=self;self.app.execution=self
            self.prepare_id=None;self.app.execution_candidate=None
            self.app.execution_thread=threading.Thread(target=self.run,daemon=True)
            self.app.execution_thread.start()
            return dict(status='physical-authority-transferred',clock=row['state']['clock'],sha256=host.digest(data))

    def mirror_pause(self,desired):
        # A local control ACK and native body pause are separate. Do not
        # stall Android input on a remote camera or numerical operation.
        ch=self.gateway.active()
        previous=self.pause_request
        if previous and previous[1]==desired:return
        if not ch and not self.authority.status()['seeded']:return
        try:
            key=uuid.uuid4().hex
            payload=dict(kind='pause',paused=desired)
            if ch:ch.submit(key,payload,'pause',time.time_ns())
            else:self.authority.enqueue(key,payload,source='pause',revision=time.time_ns())
            self.pause_request=(ch.epoch if ch else None,desired,key)
        except Fenced as exc:self.failure='Physical pause not admitted: '+str(exc)[:160]

    def submit_control(self,kind,command,revision):
        ch=self.gateway.active()
        if not ch and not self.authority.status()['seeded']:raise ValueError('Physical execution owner unavailable')
        if kind not in ('style','supply','fabric'):raise ValueError('Unknown physical owner control')
        key=uuid.uuid4().hex
        field='spec' if kind=='supply' else 'command'
        payload=dict(kind=kind,**{field:command},revision=revision)
        if ch:ch.submit(key,payload,'owner',time.time_ns())
        else:self.authority.enqueue(key,payload,source='owner',revision=time.time_ns())
        return dict(status='queued',operationId=key,epoch=ch.epoch if ch else None)

    def bind(self, channel):
        self.gateway.bind(channel)
        self.channel = channel
        binding = inference_observations.bind(self.app,channel)
        def observed(status):
            binding.update(status.get('sensors',{}))
            if (status.get('solver') or {}).get('cpuFallbacks',0):
                channel.device_fallback = True
        channel.on_status = observed
        channel.on_commit = self.project
        # Recovery may already have adopted newer state during startup.
        record = self.authority.restore(channel.host_id,channel.epoch)
        self.project(host.unpack(record['snapshot']))
        self.mirror_pause(bool(self.app.world.s['paused'] or __import__('resident_sleep').asleep(self.app.world)))

    def unbind(self, channel):
        # Graceful retirement preserves the exact outstanding displayed
        # source pins before the private renderer/archive is stopped.
        for pin in self.authority.source_deliveries(channel.host_id,channel.epoch):
            try:self.ensure_source(pin['source'],pin['receipt']['clock'],channel=channel,viewer=pin['viewer'])
            except (OSError,ValueError,RuntimeError) as exc:
                self.failure='Retained source transfer unavailable: '+str(exc)[:160]
        channel.on_commit = channel.on_status = None
        self.channel = None
        inference_observations.bind(self.app,None)

    def project(self, packet):
        w = self.app.world
        with w.lock,w.db:
            # Recheck after taking the lock. A later boundary or a new host
            # may have committed while this callback waited.
            cur = self.authority.status()
            if not self.channel or self.channel.epoch!=cur['epoch'] or cur['sequence']!=packet['sequence']:
                return
            state = packet['state']
            # Production projection retains exact native identity and joint
            # custody while leaving local Android/owner/cognition intact.
            from execution_projection import adopt
            physical=adopt(w,packet,self.app.portrait)
            host.restore_controls(w,packet.get('controls'))
            self.observed = dict(sequence=packet['sequence'],clock=state['clock'],
                                 action=physical['action'],nativeActionId=physical['nativeActionId'],
                                 command=physical['command'],outfit=state.get('outfit'),
                                 material=(state.get('quiltSurface') or {}).get('materialClock'))
            self.reconcile(w)
            w.persist()

    def reconcile(self,w):
        pending = w.s.get('executionPending')
        if not pending:
            return
        key = pending['id']
        row = self.authority.command(key)
        if not row or (not row['receipt'] and row['state']!='retired'):
            return
        retired = row['state']=='retired'
        receipt = row['receipt'] or dict(status='retired',reason='Interrupted before a durable response. Outcome unknown.')
        effect = self.authority.effect(key)
        if receipt['status']=='admitted' and not effect:
            return
        outcome = (effect['outcome'] if effect else dict(id=key,ok=False,uncertain=retired,
                   action=pending['action'],meaning=receipt.get('reason','Not admitted')))
        w.s['lastOutcome'] = dict(outcome,id=key,nativeId=outcome.get('id'))
        w.s['lastPhysicalOutcome'] = dict(w.s['lastOutcome'],at=time.time())
        w.s['last'] = outcome.get('meaning') or receipt.get('reason') or pending['action']
        if pending.get('manualRoomCommand'):
            if effect:
                sensenova_manual.record_completion(w,pending,time.time(),not outcome['ok'])
            else:
                sensenova_manual.update(w,pending['manualRoomCommand'],status='error' if retired else 'not-started',
                                        executed=None if retired else False,meaning=w.s['last'])
        if pending.get('novaOrigin'):
            import resident_nova
            confidence = ('unknown' if outcome.get('uncertain') else 'not executed' if not effect
                          else 'observed' if outcome['ok'] else 'observed failure')
            resident_nova.completed(w,pending,dict(operation=key,action=pending['action'],
                target=pending.get('target'),at=time.time(),confidence=confidence,
                observation=w.s['last'],fabricContact=outcome.get('fabricContact')))
        w.s.pop('executionPending',None)

    def ensure_source(self,source,clock,*,channel=None,viewer='host-capture'):
        # The current Mac capture route can fetch a displayed source on
        # demand. No dependent bytes move with the physics integration loop.
        import capture_refinement
        import execution_source_custody
        w=self.app.world
        with w.lock:
            old=capture_refinement.retained(w.db,source)
            if old:
                if old['clock']!=clock:raise ValueError('Changed retained capture clock')
                return old
        pinned=self.authority.source(source)
        if not pinned or pinned['receipt']['clock']!=clock:
            raise ValueError('No attested displayed capture source')
        ch=channel or self.gateway.active()
        if not ch or not ch.current() or (ch.host_id,ch.epoch)!=(pinned['host_id'],pinned['epoch']):
            raise ValueError('Original retained execution source unavailable')
        rec=pinned['receipt']
        package=ch.call('source',dict(id=source,digest=rec['digest'],clock=clock),timeout=180)
        # A previously authenticated immutable receipt remains a valid
        # historical asset even if the physical grant has expired after read.
        def authorized(value):
            return value==rec and self.authority.source(source)==pinned
        return execution_source_custody.adopt_source(w,self.app.data,package,authorized=authorized,viewer=viewer)

    def begin(self,w,d,now,resident,origin,manual=None,*,owner_garment=None):
        active=w.s.get('activity') or {}
        if w.s.get('executionPending') or sensenova_manual.is_room_action(active.get('action')) or (w.s.get('paused') and not manual):
            raise ValueError('Room action unavailable')
        channel = self.gateway.active()
        if not channel and not self.authority.status()['seeded']:
            raise ValueError('Room physical authority unavailable')
        key = uuid.uuid4().hex
        # Keep correspondence, model instructions and local memory off-host.
        decision = {k:v for k,v in d.items() if k not in
                    ('memory','intent','note','notes','reason','thought','message')}
        pending = dict(id=key,action=d['action'],target=d.get('target'),at=now)
        delivery = {}
        if manual:
            record = sensenova_manual.read(w,manual)
            pending['manualRoomCommand'] = manual
            delivery = dict(manual=dict(id=manual,selected=record['selected']))
        if owner_garment is not None:
            if resident or manual or d.get('action')!='change':raise ValueError('Unexpected owner dressing control')
            delivery['ownerGarment']=owner_garment
        try:
            payload=dict(decision=decision,actor='resident' if resident else 'owner',revision=w.s['roomRevision'],**delivery)
            source='manual' if manual else None;revision=time.time_ns() if manual else None
            if channel:channel.submit(key,payload,source,revision)
            else:self.authority.enqueue(key,payload,source=source,revision=revision)
        except Fenced as exc:
            raise ValueError('Host changed before admission') from exc
        w.s['executionPending'] = pending
        if origin:
            import resident_nova
            resident_nova.started(w,pending,origin,now)
        w.persist()
        return key

    def pause(self,paused):
        ch = self.gateway.active()
        if type(paused) is not bool or not ch:
            raise ValueError('Missing pause state or physical owner')
        key = uuid.uuid4().hex
        try:
            ch.submit(key,dict(kind='pause',paused=paused),'pause',time.time_ns())
        except Fenced as exc:
            raise ValueError('Host changed before admission') from exc
        return dict(id=key,epoch=ch.epoch)

    def request(self, body=None):
        if body is None:
            return dict(authority=self.authority.status(),observed=self.observed,
                        unresolved=self.authority.unresolved(),failure=self.failure,
                        placement=self.supervisor.errors if self.supervisor else [],
                        lastInterruption=self.supervisor.last if self.supervisor else None)
        key = body['id']
        if 'resolve' in body:
            ch = self.gateway.active()
            if not ch or body['epoch']!=ch.epoch or 'payload' in body:
                raise Fenced('Ownership changed or mixed operation')
            # Only the authenticated owner can supply reconciliation evidence.
            # A partition alone never proves that an operation was not executed.
            w = self.app.world
            with w.lock,w.db:
                self.authority.resolve(ch.host_id,ch.epoch,key,decision=body['resolve'],
                                       evidence=body['evidence'])
                self.reconcile(w)
                w.persist()
            ch.wake.set()
        elif 'payload' in body:
            payload = body['payload']
            if (not isinstance(payload,dict) or 'manual' in payload or payload.get('actor')=='resident' or
                    (payload.get('kind') not in ('fit','fabric','supply') and
                     not sensenova_manual.is_room_action((payload.get('decision') or {}).get('action')))):
                raise ValueError('Physical owner operation required')
            ch = self.gateway.active()
            if not ch or body['epoch']!=ch.epoch:
                raise Fenced('Ownership changed')
            ch.submit(key,payload,'owner',body['revision'])
        return dict(command=self.authority.command(key),effect=self.authority.effect(key))

    def run(self):
        from execution_sources import stage
        app = self.app
        try:
            # The old managed renderer has acknowledged the exact export and
            # cannot publish native receipts. Await actual child retirement.
            while not app.local_renderer_retired.wait(.2):
                if app.stop.is_set():return
            with stage() as (root,files,source):
                if self.mode_path.is_file():
                    mode=json.loads(self.mode_path.read_text())
                    if mode.get('source')!=source:raise ValueError('Hosted runtime source changed; exact migration required')
                if not self.authority.status()['seeded']:
                    # A cold neutral/retained archive seed is not a migration.
                    # The single-owner handoff coordinator supplies a full
                    # renderer-origin package only after fencing local input.
                    if self.initial_origin is not None:data=self.initial_origin(source)
                    elif self.mode_path.is_file() and self.origin_path.is_file():
                        mode=json.loads(self.mode_path.read_text());data=self.origin_path.read_bytes()
                        if host.digest(data)!=mode.get('origin'):raise ValueError('Changed fenced migration origin')
                    else:raise ValueError('Exact fenced native migration origin is required')
                    row=host.unpack(data)
                    if (row.get('productionOrigin') is not True or row.get('retainedFixture')
                            or row.get('source')!=source or row.get('portrait')!=app.portrait
                            or not row.get('physical') or not row.get('wardrobeCustody')):
                        raise ValueError('Invalid production migration origin')
                    self.authority.seed(data,clock=row['state']['clock'])
                    self.initial_origin=None
                d = Director(self.authority,source,model=app.portrait_folder/'portrait.gz',
                             settings=vast_compute.Settings(app.data),files=files,root=root)
                self.supervisor = Supervisor(d,app.data/'vast-compute'/'textile-session-runtime',
                                              self.root/'trials.json',app.stop,
                                              scene=lambda:(app.portrait,app.world.s.get('outfit')))
                self.supervisor.run(self.bind,self.unbind)
        except Exception as exc:
            self.failure = type(exc).__name__+': '+str(exc)[:160]
            # Physical source remains fenced and exactly recoverable; local
            # Android, cognition and owner controls remain alive.
            return
