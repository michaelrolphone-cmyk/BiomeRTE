"""Mac-side coordinator. Inputs and checkpoint mirroring are off the hot path."""
import contextlib
import http.client
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

from execution_authority import ExecutionAuthority, Fenced
from textile_session import SessionUnavailable
import execution_host as host
import execution_checkpoint
import execution_placement as placement

ROOT = Path(__file__).resolve().parent


class Channel:
    def __init__(self,url,config,epoch,authority,endpoint=None):
        self.url,self.config,self.epoch,self.authority = url,config,epoch,authority
        self.host_id = config['host_id']
        self.endpoint = endpoint
        self.done = threading.Event()
        self.failure = None
        self.events = []
        self.transfers = []
        self.wake = threading.Event()
        self.lock = threading.RLock()
        self.after = 0
        self.hardware_bound = False
        self.on_commit = self.on_status = None

    def current(self):
        head = self.authority.status()
        return (head['active'] and head['epoch']==self.epoch and head['host_id']==self.host_id
                and (not self.endpoint or self.endpoint.current()))

    def call(self,name,data=None,*,verb=None,headers=None,raw=False,timeout=12):
        addr = urlsplit(self.url)
        conn = http.client.HTTPConnection(addr.hostname,addr.port,timeout=timeout)
        body = data if isinstance(data,bytes) else (json.dumps(data).encode() if data is not None else None)
        try:
            conn.request(verb or ('POST' if data is not None else 'GET'),'/host/'+name,body,
                         {'Authorization':'Bearer '+self.config['key'],'X-Room-Epoch':str(self.epoch),
                          **(headers or {})})
            response = conn.getresponse()
            payload = response.read()
            if response.status == 204:
                return None
            if not 200<=response.status<300:
                raise RuntimeError('%s HTTP %s'%(name,response.status))
            return payload if raw else json.loads(payload)
        finally:
            conn.close()

    def viewer_grant(self):
        if not self.current():
            raise Fenced('no active producer')
        return self.url+'/view#key='+self.config['view_key']+'&epoch='+str(self.epoch)

    def observation_grant(self):
        if not self.current():
            raise Fenced('no active producer')
        return dict(host_id=self.host_id,epoch=self.epoch,sense_key=self.config['sense_key'],
                    network_url=self.url,local_url=self.config['local_url'])

    def pulse(self,ttl):
        challenge = self.call('challenge',timeout=4)
        if (challenge['host_id'],challenge['epoch']) != (self.host_id,self.epoch) or not self.current():
            raise Fenced('wrong execution host')
        self.authority.renew(self.host_id,self.epoch,ttl=ttl)
        self.call('renew',dict(nonce=challenge['nonce'],duration=ttl*.85),timeout=4)

    def heartbeat(self,ttl):
        try:
            while not self.done.wait(ttl/4):
                self.pulse(ttl)
        except Exception as e:
            self.failure = e
            self.done.set()

    def replicate(self):
        t = time.perf_counter()
        previous = self.authority.status()
        packet = self.call('checkpoint',raw=True,timeout=60,
                           headers={'X-Room-Base':previous['sha256']})
        wire = host.elapsed_ms(t)
        delta = packet.startswith(execution_checkpoint.MAGIC)
        base = self.authority.restore(self.host_id,self.epoch)['snapshot'] if delta else None
        data = execution_checkpoint.restore(packet,base,host.LIMIT)
        row = host.unpack(data)
        if not self.current() or row['source'] != self.config['source']:
            raise Fenced('owner or code changed during checkpoint')
        if row['sequence'] <= previous['sequence']:
            return
        outcomes = {}
        for k,receipt in row['outcomes'].items():
            command = self.authority.command(k)
            if receipt['epoch'] != self.epoch or k!=receipt['id'] or not command:
                raise Fenced('unknown receipt')
            if command['state']=='settled' and command['receipt']==receipt:
                continue
            outcomes[k] = receipt
        sha = self.authority.checkpoint(self.host_id,self.epoch,row['sequence'],row['state']['clock'],
                      data,outcomes=outcomes,effects=row.get('effects'),parent_sha256=previous['sha256'])
        self.transfers.append(dict(sequence=row['sequence'],bytes=len(packet),fullBytes=len(data),delta=delta,wireMs=wire,
                                   totalMs=host.elapsed_ms(t),sha256=sha))
        callback = self.on_commit
        if callback:
            callback(row)
        if row['outcomes'] or row.get('effects'):
            self.call('ack',dict(ids=list(row['outcomes']),effects=list(row.get('effects',{}))))

    def sync(self,draining=False):
        with self.lock:
            if not self.current():
                raise Fenced('host retired')
            status = self.call('status')
            if (status['epoch'],status['host_id']) != (self.epoch,self.host_id):
                raise Fenced('status from different Room owner')
            if self.hardware_bound and not self.endpoint.hardware_ready(status['device']):
                raise Fenced('graphics device lost')
            if status['error']:
                raise RuntimeError(str(status['error']))
            if not status['ready']:
                return status
            callback = self.on_status
            if callback:
                callback(status)
            if self.endpoint and not self.hardware_bound:
                # A start-up GPU probe must never advance the Mac journal.
                return status
            if status['sequence']>self.authority.status()['sequence']:
                self.replicate()
            if status['lastEvent']>self.after:
                batch = self.call('events',dict(after=self.after))
                if batch['gap'] or batch['epoch']!=self.epoch:
                    raise Fenced('unreconciled event gap')
                for row in batch['events']:
                    if not self.current() or row['epoch']!=self.epoch or row['sequence']!=self.after+1:
                        raise Fenced('event reordered')
                    self.after += 1
                    self.events.append(row)
                self.events = self.events[-256:]
            if not draining and not status['parked']:
                for row in self.authority.dispatch(self.host_id,self.epoch):
                    self.call('command',dict(row,source=self.authority.command(row['id'])['source']))
            return status

    def loop(self):
        try:
            while not self.done.is_set():
                self.sync()
                self.wake.wait(.5)
                self.wake.clear()
        except Exception as e:
            self.failure = e
            self.done.set()

    def submit(self,action_id,payload,source,revision):
        if self.done.is_set() or not self.current():
            raise Fenced('no active command channel')
        order = self.authority.enqueue(action_id,payload,source=source,revision=revision,
                                       host_id=self.host_id,epoch=self.epoch)
        self.wake.set()
        return order

    def drain(self,timeout=90):
        with self.lock:
            self.call('drain',{})
            until = time.monotonic()+timeout
            while time.monotonic()<until:
                status = self.sync(True)
                if status['parked'] and self.authority.status()['sequence']==status['sequence']:
                    self.authority.parked(self.host_id,self.epoch,status['sequence'],status['queued'])
                    self.done.set()
                    return status
                time.sleep(.15)
            raise TimeoutError('no consistent handoff boundary')

    def eye(self,*,after,not_before,max_age):
        """A retained preview is never usable as a new model observation."""
        raw = self.call('eye',dict(after=after,notBefore=not_before,maxAge=max_age),raw=True)
        if not raw:
            return None
        n = int.from_bytes(raw[:4],'big')
        meta,image = json.loads(raw[4:4+n]),raw[4+n:]
        if (meta['epoch']!=self.epoch or meta['host']!=self.host_id or meta['pending']
                or meta['sha256']!=host.digest(image) or meta['capturedAt']<not_before
                or not 0<=time.time()-meta['capturedAt']<=max_age
                or not self.current() or not self.authority.admit(self.host_id,self.epoch,'eye',
                                                meta['sequence'],meta['sequence'])):
            raise Fenced('stale observation')
        return meta,image


@contextlib.contextmanager
def local(config,epoch,browser_command=None,physical_opener=None,physical_device="portable",physical_memory=None):
    with tempfile.TemporaryDirectory(prefix='room-local-') as tmp:
        r = host.Room(Path(tmp),config,epoch)
        if physical_opener:
            r.bind_physical(physical_opener,physical_device,memory_bytes=physical_memory)
        service = host.HostServer(r,browser_command=browser_command)
        worker = threading.Thread(target=service.run,daemon=True)
        worker.start()
        try:
            yield 'http://127.0.0.1:%d'%r.port, r
        finally:
            r.stop.set()
            worker.join(15)
            if worker.is_alive():
                raise Fenced('local process not stopped')


class Director:
    def __init__(self,authority,source,*,model=None,settings=None,files=None,root=ROOT):
        self.authority,self.source,self.model = authority,source,model
        self.settings,self.files,self.root = settings,files,root

    def local_physics(self,physical_catalog=None,local_physical_catalog=None,device="automatic",gpu_idle=None):
        if device not in ('automatic','portable','metal'):
            raise ValueError("Unknown local physical device")
        if local_physical_catalog is None and device!='metal' and self.settings is not None and sys.platform=='darwin':
            from textile_cpu_local import configured,CATALOG
            if configured(self.settings.data):local_physical_catalog=Path(self.settings.data)/CATALOG
        catalog=local_physical_catalog or physical_catalog
        if not catalog:
            if device!='automatic':raise SessionUnavailable("Explicit local physical catalog unavailable")
            return None,'portable',None
        # stage() is a deployment archive of the page and Python; the
        # local runtime still uses the imported exact JS/worker source.
        # Verify the archived page before selecting that source.
        numerical_root=self.root
        try:
            if not (numerical_root/'textile_session_worker.mjs').is_file():
                from browser_page import owner_page
                if (numerical_root/'host_bundle.html').read_bytes()!=owner_page():
                    raise SessionUnavailable("Staged renderer differs")
                numerical_root=ROOT
            if device=='metal':
                if not callable(gpu_idle):raise ValueError("Trusted local primary-work check required")
                from textile_local_service import metal_opener
                return metal_opener(numerical_root,catalog,gpu_idle),'metal',None
            from textile_cpu_local import PortableCatalog
            portable=PortableCatalog(numerical_root,catalog)
            return portable.open_asset,'portable',portable.memory
        except (OSError,ValueError,RuntimeError):
            if device!='automatic':raise
            # Complete browser CPU fallback stays available on missing or
            # mismatched exact portable artifacts.
            return None,'portable',None

    @contextlib.contextmanager
    def run(self,candidate=None,*,ttl=45,browser_command=None,batch=False,timeout=120,physical_catalog=None,gpu_idle=None,local_device="automatic",local_physical_catalog=None,retained_fixture=False):
        """Use an isolated grant. No automatic promotion based on availability."""
        a = self.authority
        name = candidate.key if candidate else 'local'
        config = dict(host_id=name,key=secrets.token_urlsafe(32),source=self.source,
                      view_key=secrets.token_urlsafe(32),sense_key=secrets.token_urlsafe(32),
                      mode='remote' if candidate else 'batch' if batch else 'local')
        physical_opener=physical_memory=None
        physical_device='portable'
        if retained_fixture:
            if candidate or batch:raise ValueError('retained capture origin is isolated local qualification only')
            config['retained_fixture']=True
        if batch and (physical_catalog or local_physical_catalog):
            raise ValueError("Dependent colocated physics is not WAN batch")
        if candidate and physical_catalog:
            from execution_cuda import configuration
            config['colocated_physical'] = configuration(self.root,physical_catalog,candidate)
        elif not candidate and not batch:
            physical_opener,physical_device,physical_memory=self.local_physics(
                physical_catalog,local_physical_catalog,local_device,gpu_idle)
        epoch = a.acquire(name,ttl=ttl)
        channel = endpoint = room = None
        threads = []
        try:
            with contextlib.ExitStack() as stack:
                if candidate:
                    port = 20000+secrets.randbelow(30000)
                    config['local_url']='http://127.0.0.1:%d'%port
                    endpoint = stack.enter_context(placement.launch(self.settings,candidate,
                        source=self.root,files=self.files,port=port,
                        epoch=epoch,stdin=json.dumps(config).encode(),authority=a,
                        expected_sha256=self.source))
                    url = endpoint.url
                else:
                    url, room = stack.enter_context(local(config,epoch,browser_command,physical_opener,physical_device,physical_memory))
                    config['local_url']=url
                    if batch and self.settings is not None:
                        from textile_session_service import TextileSessions
                        from textile_session_placement import Placement
                        class IsolatedBatch(TextileSessions):
                            def _placement(service):
                                if service.placement is None:
                                    catalog = self.settings.data/'vast-compute'/'textile-session-runtime'
                                    release = json.loads((catalog/'release.json').read_text())
                                    service.placement = Placement(self.settings, ROOT, catalog,
                                        memory_bytes=release['memory_bytes'],pids=release['pids'],
                                        timeout=release.get('transport_timeout_s'))
                                return service.placement
                        room.textile_sessions = IsolatedBatch(room.data, ROOT)
                channel = Channel(url,config,epoch,a,endpoint)
                try:
                    channel.pulse(ttl)
                    pulse = threading.Thread(target=channel.heartbeat,args=(ttl,),daemon=True)
                    pulse.start()
                    threads.append(pulse)
                    head = a.restore(name,epoch)
                    channel.loaded = {k:head[k] for k in ('sha256','sequence','clock')}
                    if self.model:
                        data = Path(self.model).read_bytes()
                        if host.unpack(head['snapshot'])['portrait']!=host.digest(data):
                            raise Fenced('enrolled model changed')
                        channel.call('model',data,verb='PUT',headers={'X-Model-Sha256':host.digest(data)},timeout=90)
                    channel.call('start',head['snapshot'],timeout=90)
                    until = time.monotonic()+timeout
                    while time.monotonic()<until:
                        if channel.failure:
                            raise channel.failure
                        state = channel.sync(True)
                        if (state['ready'] and state['device'] and
                                (not candidate or endpoint.hardware_ready(state['device']))):
                            break
                        time.sleep(.2)
                    else:
                        raise TimeoutError('no renderer proof')
                    if candidate and not placement.hardware_verified(state['device'],endpoint.telemetry(),candidate.device):
                        raise Fenced('unverified graphics path')
                    channel.hardware_bound = bool(candidate)
                    sync = threading.Thread(target=channel.loop,daemon=True)
                    threads.append(sync)
                    sync.start()
                    yield channel
                    if channel.failure:
                        raise channel.failure
                    if not channel.done.is_set():
                        channel.drain()
                finally:
                    channel.done.set()
                    channel.wake.set()
                    with contextlib.suppress(Exception):
                        channel.call('stop',{},timeout=2)
                    for thread in threads:
                        thread.join(4)
        finally:
            # Only a stopped local tree or an authenticated remote reap receipt
            # can shorten the grant. A partition must run out the old epoch.
            if ((not candidate and (not room or (room.stop.is_set() and (not room.child or room.child.poll() is not None))))
                    or (endpoint and endpoint.quiescent)):
                with contextlib.suppress(Fenced):
                    a.release(name,epoch)

    def monitor(self,bind,stop,*,local_trial=None,trials=(),horizon_s=0,drain_margin_s=90,physical_catalog=None):
        """Bind consumers once per epoch. The caller owns a durable input queue.

        bind installs read handles and returns immediately. The host continues
        even while the owner is disconnected. No callback replays an input.
        """
        def watch(channel):
            bind(channel)
            while not stop.is_set():
                if channel.done.wait(.25):
                    if channel.failure:
                        raise channel.failure
                    raise Fenced('lost execution owner')
                if channel.endpoint:
                    left = channel.endpoint.candidate.host.row['deadline']-time.time()
                    if left <= drain_margin_s:
                        channel.drain(timeout=max(1,left-1))
                        raise Fenced('scheduled return')
        return self.serve(watch,local_trial=local_trial,trials=trials,horizon_s=horizon_s,physical_catalog=physical_catalog)

    def serve(self,consume,*,local_trial=None,trials=(),horizon_s=0,physical_catalog=None):
        """Run until consume returns. Recover on loss or scheduled preemption."""
        target = (placement.choose(local_trial,trials,horizon_s=horizon_s)
                  if local_trial and local_trial.source_sha256 == self.source else None)
        if target:
            try:
                with self.run(target,physical_catalog=physical_catalog) as channel:
                    return consume(channel)
            except (Fenced,TimeoutError,RuntimeError,OSError,ValueError,KeyError,http.client.HTTPException):
                pass
        while self.authority.status()['active']:
            time.sleep(.25)
        with self.run() as channel:
            return consume(channel)
