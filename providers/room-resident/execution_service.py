"""Long-lived placement and consumer bindings for the enrolled Room.

The scheduler owns neither a device nor a provider lifecycle. An idle primary
must pass a fresh guarded probe AND have a same-build measured trial. A failed
outbound launch or a lost worker returns to the existing CPU implementation.
"""
import http.client
import json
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
    def __init__(self, app):
        self.app = app
        self.root = app.data/'execution'
        self.root.mkdir(mode=0o700,exist_ok=True)
        self.authority = ExecutionAuthority(self.root/'authority.sqlite')
        app.execution_gateway = self.gateway = ViewGateway(self.authority)
        self.worker = self.channel = self.supervisor = None
        self.observed = {}
        self.failure = None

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

    def unbind(self, channel):
        channel.on_commit = channel.on_status = None
        self.channel = None
        inference_observations.bind(self.app,None)

    def project(self, packet):
        from execution_sources import PHYSICAL
        w = self.app.world
        with w.lock,w.db:
            # Recheck after taking the lock. A later boundary or a new host
            # may have committed while this callback waited.
            cur = self.authority.status()
            if not self.channel or self.channel.epoch!=cur['epoch'] or cur['sequence']!=packet['sequence']:
                return
            state = packet['state']
            if not w.s.get('activity'):
                w.s['time'] = state['time']
            for key in PHYSICAL:
                if key in state:
                    w.s[key] = state[key]
                else:
                    w.s.pop(key,None)
            host.restore_controls(w,packet.get('controls'))
            self.observed = dict(sequence=packet['sequence'],clock=state['clock'],
                                 action=(state.get('activity') or {}).get('action'),
                                 outfit=state.get('outfit'),material=(state.get('quiltSurface') or {}).get('materialClock'))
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

    def begin(self,w,d,now,resident,origin,manual=None):
        if w.s.get('executionPending') or w.s.get('activity') or (w.s.get('paused') and not manual):
            raise ValueError('Room action unavailable')
        channel = self.gateway.active()
        if not channel:
            raise ValueError('Room ownership changing')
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
        try:
            channel.submit(key,dict(decision=decision,actor='resident' if resident else 'owner',
                                    revision=w.s['roomRevision'],**delivery),'manual' if manual else None,
                           time.time_ns() if manual else None)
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
        from execution_sources import stage, physical_seed
        app = self.app
        try:
            with stage() as (root,files,source):
                if not self.authority.status()['seeded']:
                    with app.world.lock,tempfile.TemporaryDirectory() as tmp:
                        w = app.world.s
                        if (w.get('activity') or w.get('fabricHold') or w.get('executionPending')
                                or not (app.portrait and app.silk and
                                (w.get('quiltSurface') or {}).get('dynamics',{}).get('format')=='f64le-v1')):
                            raise ValueError('Require a quiescent enrolled origin or full host checkpoint')
                        data = physical_seed(dict(w,portraitDigest=app.portrait),source,Path(tmp))
                        self.authority.seed(data,clock=w['clock'])
                d = Director(self.authority,source,model=app.portrait_folder/'portrait.gz',
                             settings=vast_compute.Settings(app.data),files=files,root=root)
                self.supervisor = Supervisor(d,app.data/'vast-compute'/'textile-session-runtime',
                                              self.root/'trials.json',app.stop,
                                              scene=lambda:(app.portrait,app.world.s.get('outfit')))
                self.supervisor.run(self.bind,self.unbind)
        except Exception as exc:
            self.failure = type(exc).__name__+': '+str(exc)[:160]
            app.stop.set()
            raise
