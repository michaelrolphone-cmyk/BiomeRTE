"""Owner-side persistent textile placement; the controller is not used per frame.

Every session uses an existing exact rental lease and the shared auxiliary
process/epoch controls. The fixed trusted textile worker accepts data only.
"""
from __future__ import annotations
import base64,zlib,hashlib,json,os,pathlib,select,shlex,subprocess,threading,time,uuid
import rental_cpu as cpu
import vast_compute as vast

def wire(x):return json.dumps(x,separators=(",",":"),allow_nan=False).encode()
def digest(x):return hashlib.sha256(x).hexdigest()

def xor_bytes(data,base):
    # Bounded native word operations instead of one Python dispatch per
    # byte. Little endian zero-extension preserves unequal-length tails.
    view,prior=memoryview(data),memoryview(base)
    out=bytearray(len(view))
    block=65536
    for start in range(0,len(view),block):
        chunk=view[start:start+block]
        value=int.from_bytes(chunk,'little') ^ int.from_bytes(prior[start:start+len(chunk)],'little')
        out[start:start+len(chunk)]=value.to_bytes(len(chunk),'little')
    return out

PROTOCOL="textile-session/2"
class SessionUnavailable(RuntimeError):pass
class PhysicalRejected(SessionUnavailable):category="physics_rejection"
class NativePhysicalRejected(PhysicalRejected):
    category="native_physics_rejection"
    def __init__(self,reason,detail=None,numerical=None):
        super().__init__(reason)
        self.detail=detail if isinstance(detail,dict) else {}
        self.numerical=numerical if isinstance(numerical,dict) else {}

def _local_splice(delta, base, length):
    """Rebuild one local candidate with a single allocation for its state."""
    offset, count, at = (delta.get(k) for k in ("offset", "count", "at"))
    if (any(type(v) is not int or v < 0 for v in (offset, count, at))
            or offset + count > len(base) or at + count > length):
        raise SessionUnavailable("Invalid local checkpoint splice bounds")
    size = length - count
    data = delta.get("data")
    if not isinstance(data, str) or len(data) != 4 * ((size + 2) // 3):
        raise SessionUnavailable("Invalid local checkpoint literal size")
    try:
        literal = memoryview(base64.b64decode(data, validate=True))
    except ValueError as exc:
        raise SessionUnavailable("Invalid local checkpoint literal") from exc
    if len(literal) != size:
        raise SessionUnavailable("Local checkpoint literal length differs")
    # validate=True checks alphabet and padding. Verify the unused bits
    # in the final quartet without encoding the full payload a second time.
    tail = size % 3
    if tail and base64.b64encode(literal[-tail:]).decode() != data[-4:]:
        raise SessionUnavailable("Noncanonical local checkpoint literal")
    return b"".join((literal[:at], memoryview(base)[offset:offset + count], literal[at:]))

def _renderer_state(raw, delta, parent):
    """Select the verified dynamic fields without reparsing a retained seed.

    The local worker splices the entire quoted seed between these two
    canonical members. Only skip a known range from a previously parsed
    parent. A legacy worker or a different layout uses the full decode.
    """
    before, after = b',"seedInput":', b',"shapes":'
    seed = None
    if delta["codec"] == "local-splice-v1" and parent is not None:
        at, count = delta["at"], delta["count"]
        if ((delta["offset"], count) == parent and at >= len(before)
                and raw.startswith(before, at-len(before)) and raw.startswith(after, at+count)):
            seed = (at, count)
            view = memoryview(raw)
            parsed = json.loads(b"".join((view[:at], b"null", view[at+count:])))
            if "seedInput" not in parsed or parsed["seedInput"] is not None:
                # The range named another object's member.
                seed = None
    if seed is None:
        parsed = json.loads(raw)
        # A delimiter inside a quoted input has an escaped quote. Decline
        # ambiguous boundaries in user-defined nested objects altogether.
        if isinstance(parsed.get("seedInput"), str) and raw.count(before) == raw.count(after) == 1:
            start = raw.index(before) + len(before)
            end = raw.index(after)
            if end > start and raw[start:start+1] == raw[end-1:end] == b'"':
                seed = (start, end-start)
    return {k:parsed[k] for k in ("meshes","fine") if k in parsed}, seed

class Channel:
    def __init__(self,argv,*,memory_bytes,timeout,pass_fds=(),device_env=None):
        env={k:v for k,v in os.environ.items() if not k.startswith("TEXTILE_GPU_") and k!="TEXTILE_PHYSICAL_LOCAL"}
        if device_env:env.update(device_env)
        self.proc=subprocess.Popen(argv,env=env,pass_fds=pass_fds,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
        os.set_blocking(self.proc.stdin.fileno(),False);os.set_blocking(self.proc.stdout.fileno(),False)
        self.limit=memory_bytes//4;self.timeout=timeout;self.buf=bytearray();self.sent=0;self.received=0
    def call(self,q):
        b=wire(q)+b"\n"
        if len(b)>self.limit:raise SessionUnavailable("Session message exceeds declared allocation")
        if self.proc.poll() is not None:raise SessionUnavailable("Session process ended")
        end=time.monotonic()+self.timeout if self.timeout is not None else None
        try:
            view=memoryview(b)
            while view:
                if not select.select([], [self.proc.stdin], [], None if end is None else max(0,end-time.monotonic()))[1]:raise SessionUnavailable("Session input deadline")
                try:n=os.write(self.proc.stdin.fileno(),view[:65536])
                except BlockingIOError:continue
                view=view[n:];self.sent+=n
            # Only scan each incoming byte once, even for large checkpoints.
            offset=self.buf.find(b"\n")
            while offset<0:
                if not select.select([self.proc.stdout], [], [], None if end is None else max(0,end-time.monotonic()))[0]:raise SessionUnavailable("Session response deadline")
                try:chunk=os.read(self.proc.stdout.fileno(),65536)
                except BlockingIOError:continue
                if not chunk:raise SessionUnavailable("Session disconnected")
                start=len(self.buf);self.buf.extend(chunk);self.received+=len(chunk)
                offset=self.buf.find(b"\n",start)
                if len(self.buf)>self.limit:raise SessionUnavailable("Session response allocation exceeded")
            line=self.buf
            self.buf=line[offset+1:]
            del line[offset:]
            r=json.loads(line)
            if r.get("kind")=="error":
                if r.get("category")=="native_physics_rejection":
                    raise NativePhysicalRejected(r.get("reason","Physical worker rejected frame"),r.get("detail"),r.get("numerical"))
                fault=PhysicalRejected if r.get("category")=="physics_rejection" else SessionUnavailable
                raise fault(r.get("reason","Physical worker rejected frame"))
            return r
        except (OSError,ValueError,subprocess.SubprocessError) as exc:raise SessionUnavailable(type(exc).__name__) from exc
    def interrupt(self):
        # Terminate the exact owned process first so the blocking reader
        # observes EOF; close its descriptors only after the caller returns.
        if self.proc.poll() is None:self.proc.terminate()
        try:self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()

    def close(self):
        for s in (self.proc.stdin,self.proc.stdout):
            if s:
                try:s.close()
                except OSError:pass
        try:self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()

class RemoteChannel(Channel):
    def __init__(self,settings,host,*,bundle,kernel,memory_bytes,pids,timeout,session):
        if not cpu.current(settings,host):raise SessionUnavailable("Exact existing rental unavailable")
        if not bundle or any(c not in '0123456789abcdef' for c in bundle) or len(bundle)!=64:raise ValueError("Exact verified bundle digest required")
        self.settings=settings;self.host=host
        root="/workspace/biome-rental-cpu-runtime/textile/"+bundle
        config=dict(lease=host.key,operation=cpu.identity(["textile-session",session,host.key]),deadline=host.row["deadline"],
                    memory_bytes=memory_bytes,pids=pids,primary_reserve_bytes=cpu.primary_reserve(host),bundle=bundle,kernel=kernel)
        argv=vast.ssh_args(host.instance,settings)
        # Encrypted transport liveness, independent of long valid solver work.
        argv[1:1]=["-o","ServerAliveInterval=1","-o","ServerAliveCountMax=3"]
        argv+=["python3 -B "+shlex.quote(root+"/textile_session_guard.py")+" "+shlex.quote(wire(config).decode())]
        super().__init__(argv,memory_bytes=memory_bytes,timeout=min(timeout,max(0,host.row['deadline']-time.time())) if timeout is not None else max(0,host.row['deadline']-time.time()))
    def call(self,q):
        if q.get("kind") in ("propose","commit","reject-local"):
            raise SessionUnavailable("Use a coherent remote batch or solve locally")
        if not cpu.current(self.settings,self.host):raise SessionUnavailable("Rental or balance fence changed")
        r=super().call(q)
        if not cpu.current(self.settings,self.host):raise SessionUnavailable("Rental ended before acceptance")
        return r

def placement(settings,*,bundle,kernel,memory_bytes,pids,timeout,session,client=None):
    """No rental, no provider mutation: select a currently measured ready host."""
    for host in cpu.inventory(settings,client):
        limits=cpu.measure(settings,host,["wasm"])
        if limits and not limits["pressure"] and limits["cpu"]>0 and limits["memory"]>=memory_bytes:
            return RemoteChannel(settings,host,bundle=bundle,kernel=kernel,memory_bytes=memory_bytes,pids=pids,timeout=timeout,session=session)
    raise SessionUnavailable("No measured eligible existing rental")

class Coordinator:
    """One contact set, one accepted state, one in-flight physical frame.

    A remote candidate is never a sensory/visual publication. Commit is a
    single frame-level socket acknowledgement (not per solver iteration).
    Lost acknowledgement is safe: the unaccepted candidate has no effects.
    Checkpoints plus accepted input journal reconstruct the exact local state.
    """
    def __init__(self,asset,kernel,local,remote=None,*,body_frame,checkpoint_frames,state_path=None,remote_only=False):
        self.remote_only=remote_only
        if type(checkpoint_frames) is not int or checkpoint_frames<=0:raise ValueError("Positive recovery journal interval required")
        self.asset=wire(asset).decode();self.asset_hash=digest(self.asset.encode());self.kernel=kernel
        self.local=local;self.remote=remote;self.interval=checkpoint_frames;self.path=pathlib.Path(state_path) if state_path else None
        self.lock=threading.RLock();self.channel=None;self.mode="local";self.epoch=None;self.seq=0;self.body_frame=body_frame;self.local_physical=bool(isinstance(asset,dict) and asset.get("localPhysical"));self.local_pending=None
        self.checkpoint=None;self.journal=[];self.state_hash=None;self.stats=[];self.next_placement=time.monotonic()+vast.VAST_STATUS_INTERVAL
        if self.path and self.path.exists():
            saved=json.loads(self.path.read_text())
            if saved.get("protocol")!=PROTOCOL or saved["kernel"]!=kernel or saved["assetHash"]!=self.asset_hash:raise SessionUnavailable("Saved session topology differs")
            self.checkpoint=saved["checkpoint"];self.journal=saved["journal"];self.seq=saved["seq"];self.body_frame=saved["bodyFrame"];self.state_hash=saved["stateHash"]
        if self.local_physical and (self.remote_only or self.remote):raise SessionUnavailable("Local physical candidate cannot use WAN placement")
        if self.remote_only:
            if not self.remote:raise SessionUnavailable("No prepared remote channel")
            self._start(self.remote,"remote");return
        self._start(self.local,"local")
        if self.remote:
            try:self._start(self.remote,"remote")
            except (SessionUnavailable,OSError,ValueError,zlib.error,subprocess.SubprocessError):self._start(self.local,"local")
    def _id(self):return dict(protocol=PROTOCOL,epoch=self.epoch,kernel=self.kernel,assetHash=self.asset_hash)
    def _check(self,r,kind,**fields):
        wanted=dict(kind=kind,**self._id(),**fields)
        if any(r.get(k)!=v for k,v in wanted.items()):raise SessionUnavailable("Stale/mismatched textile receipt")
    def _persist(self):
        if self.path:vast.atomic_json(self.path,dict(protocol=PROTOCOL,kernel=self.kernel,assetHash=self.asset_hash,checkpoint=self.checkpoint,
            journal=self.journal,seq=self.seq,stateHash=self.state_hash,bodyFrame=self.body_frame))
    def _start(self,factory,mode):
        self.local_pending=None
        self._verified_local=self._pending_local=None
        if self.channel:self.channel.close();self.channel=None
        self.epoch=uuid.uuid4().hex;self.mode=mode
        self.channel=factory(self.epoch)
        start=time.perf_counter();out,inc=self.channel.sent,self.channel.received
        try:
            if len(self.asset.encode())>self.channel.limit:raise SessionUnavailable("Asset exceeds declared allocation")
            q=dict(kind="init",**self._id(),asset=self.asset,bodyFrame=self.body_frame,checkpoint=self.checkpoint)
            prime=getattr(self.channel,"primed_asset",None)
            if prime:
                a=prime.encode();b=self.asset.encode();x=xor_bytes(b,a)
                delta=dict(baseHash=digest(a),length=len(b),data=base64.b64encode(zlib.compress(x)).decode())
                if len(wire(delta))<len(wire(self.asset)):
                    q.pop("asset");q["assetDelta"]=delta
                self.channel.primed_asset=None
            r=self.channel.call(q)
            self._check(r,"ready")
            if not self.checkpoint:
                self.checkpoint=r["checkpoint"];self.state_hash=r["stateHash"]
                self._persist()
            else:
                self._check(r,"ready",seq=self.checkpoint["seq"],stateHash=self.checkpoint["stateHash"],bodyFrame=self.checkpoint["bodyFrame"])
                for row in self.journal:
                    replay=self._candidate(row["input"],row["seq"],row["previousHash"])
                    self._check(replay,"candidate",stateHash=row["stateHash"])
                    self._commit(replay)
            self.stats.append(dict(kind="initialization",mode=mode,bytesOut=self.channel.sent-out,bytesIn=self.channel.received-inc,wallMs=(time.perf_counter()-start)*1000,assetBytes=len(self.asset.encode()),assetDeltaBytes=len(wire(q.get("assetDelta"))) if "assetDelta" in q else 0))
        except BaseException:
            self.channel.close();self.channel=None;raise
    def _candidate(self,input_string,seq,prev,*,body_frame=None,local_splice=False):
        input_hash=digest(input_string.encode())
        q=dict(kind="propose",**self._id(),seq=seq,previousHash=prev,input=input_string,inputHash=input_hash)
        # Transport negotiation must not change the physical input or its digest.
        if local_splice:q["localSplice"]=1
        r=self.channel.call(q)
        if body_frame is None:body_frame=json.loads(input_string)["bodyFrame"]
        self._check(r,"candidate",seq=seq,previousHash=prev,inputHash=input_hash,bodyFrame=body_frame)
        return r
    def _commit(self,r):
        a=self.channel.call(dict(kind="commit",**self._id(),seq=r["seq"],inputHash=r["inputHash"],stateHash=r["stateHash"]))
        self._check(a,"committed",seq=r["seq"],inputHash=r["inputHash"],stateHash=r["stateHash"],bodyFrame=r["bodyFrame"])
    def park_local_physical(self):
        """Release only the exact worker, retaining fully accepted custody.

        No pending endpoint may be interrupted as a context switch. The
        browser retains the same accepted checkpoint/hash and frame identity.
        """
        with self.lock:
            if not self.local_physical or self.local_pending or not self.checkpoint:
                raise SessionUnavailable("Physical context has no consistent park boundary")
            if self.channel:
                self.channel.close()
                self.channel=None
            self._verified_local=None

    def resume_local_physical(self):
        with self.lock:
            if not self.local_physical or self.local_pending or not self.checkpoint:
                raise SessionUnavailable("Physical context has no accepted checkpoint")
            if not self.channel:
                self._start(self.local,"local")

    def _local_physical_current(self):
        if not self.local_physical or isinstance(self.channel,RemoteChannel) or not self.channel:
            raise SessionUnavailable("Physical callback requires one colocated numerical host")
        current=getattr(self.channel,"current",None)
        if current and not current():raise SessionUnavailable("Colocated device reservation revoked")

    def propose_local(self,delta,*,renderer_projection=False):
        """Stage a dependent interval locally; do not change accepted custody.

        The renderer's actual geometric/material endpoint callback must
        approve this precise proposal before finish_local can commit it.
        Never use SSH or the existing WAN single-step transport here.
        """
        with self.lock:
            self._local_physical_current()
            if self.local_pending:raise SessionUnavailable("Unresolved local physical candidate")
            if not isinstance(delta,dict) or not isinstance(delta.get("bodyFrame"),str) or delta["bodyFrame"]==self.body_frame:
                raise ValueError("Distinct exact body-frame identity required")
            started=time.perf_counter();sent=self.channel.sent;received=self.channel.received
            value=dict(delta,previousBodyFrame=self.body_frame,geometry=False,checkpoint=True)
            text=wire(value).decode()
            encoded=time.perf_counter()
            r=self._candidate(text,self.seq+1,self.state_hash,body_frame=value["bodyFrame"],local_splice=True)
            responded=time.perf_counter()
            expected_seconds=0 if value.get("localPhysical",{}).get("crossClock") is not None else value.get("dt",1/45)
            if (type(r.get("seq")) is not int or r.get("acceptedSeconds")!=expected_seconds or not isinstance(r.get("localMaterial"),list)
                    or r.get("report",{}).get("accepted") is False or not r.get("report",{}).get("checked")
                    or r["report"].get("rejected")):
                raise SessionUnavailable("Invalid local physical candidate")
            d=r.get("stateDelta")
            if not isinstance(d,dict) or d.get("codec") not in ("local-splice-v1","xor-deflate-v1"):
                raise SessionUnavailable("Unknown local checkpoint codec")
            if d.get("baseHash")!=self.state_hash:
                raise SessionUnavailable("Local candidate delta base differs")
            # str and bytes are immutable. Only reuse the exact encoding
            # and digest promoted by finish_local after endpoint approval.
            cached=self._verified_local
            encoded_parent=self.checkpoint.get("stateBytes")
            reused=cached is not None and cached[0] is encoded_parent and cached[1]==self.state_hash
            if reused:
                base=cached[2]
            else:
                try:base=base64.b64decode(encoded_parent,validate=True)
                except (TypeError,ValueError) as exc:raise SessionUnavailable("Invalid local parent bytes") from exc
                if digest(base)!=self.state_hash:raise SessionUnavailable("Local candidate delta base differs")
            n=d.get("length")
            if type(n) is not int or n<=0 or n>self.channel.limit:raise SessionUnavailable("Local candidate allocation differs")
            splice=d["codec"]=="local-splice-v1"
            if splice:
                if "checkpoint" in r:raise SessionUnavailable("Unexpected full checkpoint with local splice")
                raw=_local_splice(d,base,n)
            else:
                # Older workers return both encodings. Require both to agree.
                dec=zlib.decompressobj()
                try:xor=dec.decompress(base64.b64decode(d["data"],validate=True),n+1)
                except (KeyError,TypeError,ValueError,zlib.error) as exc:raise SessionUnavailable("Invalid local candidate delta") from exc
                if len(xor)!=n or not dec.eof or dec.unused_data or dec.unconsumed_tail:raise SessionUnavailable("Invalid local candidate delta")
                raw=xor_bytes(xor,base)
            if digest(raw)!=r.get("stateHash"):raise SessionUnavailable("Local candidate digest differs")
            checkpoint=dict(protocol=PROTOCOL,kernel=self.kernel,assetHash=self.asset_hash,seq=r["seq"],stateHash=r["stateHash"],bodyFrame=r["bodyFrame"],stateBytes=base64.b64encode(raw).decode())
            if not splice and r.get("checkpoint")!=checkpoint:raise SessionUnavailable("Local full checkpoint disagrees with delta")
            pending=dict(receipt=r,checkpoint=checkpoint)
            seed=None
            validated=time.perf_counter()
            if renderer_projection:
                pending["renderState"],seed=_renderer_state(raw,d,cached[3] if reused else None)
            self._local_physical_current()
            self.last_local_profile=dict(inputMs=(encoded-started)*1000,workerAndPipeMs=(responded-encoded)*1000,
                validationMs=(validated-responded)*1000,projectionMs=(time.perf_counter()-validated)*1000,bytesOut=self.channel.sent-sent,
                bytesIn=self.channel.received-received,checkpointBytes=n,deltaCodec=d["codec"],
                reusedCheckpointBytes=d["count"] if splice else 0,reusedVerifiedParent=reused)
            # A legacy XOR decoder returns a mutable bytearray.
            self._pending_local=(checkpoint["stateBytes"],r["stateHash"],bytes(raw),seed)
            self.local_pending=pending
            return self.local_pending

    def finish_local(self,*,seq,state_hash,input_hash,accept):
        """Only renderer endpoint approval transfers candidate custody."""
        with self.lock:
            self._local_physical_current()
            row=self.local_pending
            if type(accept) is not bool or not row:raise SessionUnavailable("No owned local physical candidate")
            r=row["receipt"]
            if seq!=r["seq"] or state_hash!=r["stateHash"] or input_hash!=r["inputHash"]:
                raise SessionUnavailable("Stale local endpoint receipt")
            if not accept:
                reply=self.channel.call(dict(kind="reject-local",**self._id(),seq=seq,inputHash=input_hash,stateHash=state_hash))
                self._check(reply,"rejected",seq=self.seq,stateHash=self.state_hash,bodyFrame=self.body_frame)
                self.local_pending=self._pending_local=None
                return dict(accepted=False,seq=self.seq,stateHash=self.state_hash,bodyFrame=self.body_frame)
            self._commit(r)
            self._local_physical_current()
            checkpoint=row["checkpoint"]
            if self.path:vast.atomic_json(self.path,dict(protocol=PROTOCOL,kernel=self.kernel,assetHash=self.asset_hash,
                checkpoint=checkpoint,journal=[],seq=r["seq"],stateHash=r["stateHash"],bodyFrame=r["bodyFrame"]))
            self.checkpoint=checkpoint;self.journal=[];self.seq=r["seq"];self.state_hash=r["stateHash"];self.body_frame=r["bodyFrame"]
            self._verified_local=self._pending_local
            self.local_pending=self._pending_local=None
            return dict(accepted=True,seq=self.seq,stateHash=self.state_hash,bodyFrame=self.body_frame,
                        numerical=r.get("localNumerical"))

    def advance(self,delta,*,geometry=False,before_accept=None):
        with self.lock:
            if self.local_physical:raise SessionUnavailable("Use independent local endpoint approval")
            # Only local/test transports use the one-frame protocol. Existing
            # RemoteChannel instances return custody at the accepted checkpoint.
            if isinstance(self.channel,RemoteChannel):
                if self.remote_only:raise SessionUnavailable("A single frame requires the local solver")
                self._start(self.local,"local")
            delta=dict(delta,previousBodyFrame=self.body_frame,geometry=geometry,checkpoint=(self.seq+1)%self.interval==0)
            if not isinstance(delta.get("bodyFrame"),str):raise ValueError("Exact body-frame identity required")
            text=wire(delta).decode()
            while True:
                started=time.perf_counter();out,inc=self.channel.sent,self.channel.received;mode=self.mode
                try:
                    r=self._candidate(text,self.seq+1,self.state_hash)
                    if before_accept:before_accept(r,mode)
                    # Lossless per-frame custody handles floating-point
                    # differences between Mac arm64 and rented x86_64 without
                    # re-solving a previously accepted remote frame.
                    d=r.get("stateDelta",{});base=base64.b64decode(self.checkpoint["stateBytes"],validate=True)
                    if d.get("baseHash")!=self.state_hash or digest(base)!=self.state_hash or d.get("codec")!="xor-deflate-v1":raise SessionUnavailable("Delta base identity differs")
                    n=d.get("length")
                    if type(n) is not int or n<=0 or n>self.channel.limit:raise SessionUnavailable("Delta exceeds declared state allocation")
                    dec=zlib.decompressobj();xor=dec.decompress(base64.b64decode(d["data"],validate=True),n+1)
                    if len(xor)!=n or not dec.eof or dec.unused_data or dec.unconsumed_tail:raise SessionUnavailable("Invalid lossless state delta")
                    accepted=xor_bytes(xor,base)
                    if digest(accepted)!=r["stateHash"]:raise SessionUnavailable("Lossless state digest differs")
                    checkpoint=dict(protocol=PROTOCOL,kernel=self.kernel,assetHash=self.asset_hash,seq=r["seq"],stateHash=r["stateHash"],bodyFrame=r["bodyFrame"],stateBytes=base64.b64encode(accepted).decode())
                    if delta["checkpoint"] and r.get("checkpoint")!=checkpoint:raise SessionUnavailable("Full checkpoint disagrees with delta")
                    journal=[]
                    self._commit(r)
                    if self.path:vast.atomic_json(self.path,dict(protocol=PROTOCOL,kernel=self.kernel,assetHash=self.asset_hash,checkpoint=checkpoint,
                        journal=journal,seq=r["seq"],stateHash=r["stateHash"],bodyFrame=r["bodyFrame"]))
                    self.checkpoint=checkpoint;self.journal=journal;self.seq=r["seq"];self.state_hash=r["stateHash"];self.body_frame=r["bodyFrame"]
                    self.stats.append(dict(kind="frame",mode=mode,seq=self.seq,bytesOut=self.channel.sent-out,bytesIn=self.channel.received-inc,
                      computeMs=r["computeMs"],wallMs=(time.perf_counter()-started)*1000,geometry=geometry,checkpoint=delta["checkpoint"],
                      deltaBytes=len(wire(d)),stateBytes=len(accepted),geometryBytes=len(wire(r["geometry"])) if geometry else 0,
                      checkpointBytes=len(wire(r["checkpoint"])) if delta["checkpoint"] else 0,
                      sensoryBytes=len(wire(r["sensory"])),inputBytes=len(text.encode())))
                    return r
                except (SessionUnavailable,OSError,ValueError,zlib.error,subprocess.SubprocessError) as exc:
                    if mode!="remote" or self.remote_only:raise
                    self.stats.append(dict(kind="fallback",seq=self.seq,reason=str(exc),category=getattr(exc,"category","transport"),wallMs=(time.perf_counter()-started)*1000))
                    self.next_placement=time.monotonic()+vast.VAST_STATUS_INTERVAL
                    self._start(self.local,"local")
    def advance_batch(self,inputs,*,geometry=False,before_accept=None):
        """At most two WAN request/ack pairs for a complete coherent plan.
        No interval is owner-accepted until the entire verified prefix and
        outer commit acknowledgement pass the existing lease fence.
        """
        with self.lock:
            if self.local_physical:raise SessionUnavailable("Dependent callback cannot enter remote batch")
            if not isinstance(inputs,list) or len(inputs)<2:raise ValueError("Coherent multi-interval plan required")
            if self.mode=="local" and self.remote and time.monotonic()>=self.next_placement:
                self.next_placement=time.monotonic()+vast.VAST_STATUS_INTERVAL
                self.try_remote()
            if not self.channel:raise SessionUnavailable("Session disconnected")
            from_seq=self.seq+1;old_hash=self.state_hash;body=self.body_frame;packed=[]
            for i,row in enumerate(inputs):
                if not isinstance(row,dict) or not isinstance(row.get("bodyFrame"),str) or row["bodyFrame"]==body:raise ValueError("Distinct exact body-frame identity required")
                value=dict(row,previousBodyFrame=body,geometry=geometry and i==len(inputs)-1,
                    checkpoint=(from_seq+i)%self.interval==0)
                packed.append(wire(value).decode());body=row["bodyFrame"]
            plan=wire(packed).decode();plan_hash=digest(plan.encode())
            begin=time.perf_counter();out,inc=self.channel.sent,self.channel.received;mode=self.mode
            result=self.channel.call(dict(kind="batch",**self._id(),seq=from_seq,previousHash=old_hash,inputs=plan,inputsHash=plan_hash))
            self._check(result,"batch-candidate",inputsHash=plan_hash,fromSeq=from_seq,initialHash=old_hash)
            rows=result.get("frames");rejected=result.get("rejected")
            if not isinstance(rows,list) or len(rows)>len(inputs) or len(rows)<len(inputs) and not isinstance(rejected,dict) or len(rows)==len(inputs) and rejected is not None:raise SessionUnavailable("Invalid batch prefix")
            checkpoint=self.checkpoint;prior=old_hash;last_body=self.body_frame;verified=[];base=None
            for i,r in enumerate(rows):
                delta=json.loads(packed[i]);seq=from_seq+i
                self._check(r,"candidate",seq=seq,previousHash=prior,inputHash=digest(packed[i].encode()),bodyFrame=delta["bodyFrame"])
                if (r.get("acceptedSeconds")!=delta.get("dt",1/45) or r.get("report",{}).get("accepted") is False
                        or not r.get("report",{}).get("checked") or r["report"].get("rejected")):raise SessionUnavailable("Unaccepted physical interval")
                d=r.get("stateDelta",{})
                if d.get("baseHash")!=prior or d.get("codec")!="xor-deflate-v1":raise SessionUnavailable("Batch delta base identity differs")
                if base is None:
                    base=base64.b64decode(checkpoint["stateBytes"],validate=True)
                    if digest(base)!=prior:raise SessionUnavailable("Batch delta base identity differs")
                n=d.get("length")
                if type(n) is not int or n<=0 or n>self.channel.limit:raise SessionUnavailable("Batch delta exceeds declared allocation")
                dec=zlib.decompressobj();xor=dec.decompress(base64.b64decode(d["data"],validate=True),n+1)
                if len(xor)!=n or not dec.eof or dec.unused_data or dec.unconsumed_tail:raise SessionUnavailable("Invalid batch state delta")
                accepted=xor_bytes(xor,base)
                if digest(accepted)!=r["stateHash"]:raise SessionUnavailable("Batch state digest differs")
                checkpoint=dict(protocol=PROTOCOL,kernel=self.kernel,assetHash=self.asset_hash,seq=seq,stateHash=r["stateHash"],bodyFrame=r["bodyFrame"],stateBytes=base64.b64encode(accepted).decode())
                if delta["checkpoint"] and r.get("checkpoint")!=checkpoint:raise SessionUnavailable("Batch full checkpoint disagrees")
                verified.append({"receipt":r,"checkpoint":checkpoint})
                # The independently hashed prefix is still private to this
                # verification loop. No decode of our own encoding is needed.
                base=accepted;prior=r["stateHash"];last_body=r["bodyFrame"]
            final_seq=self.seq+len(rows)
            if rejected:
                i=len(rows);delta=json.loads(packed[i])
                if rejected.get("seq")!=from_seq+i or rejected.get("inputHash")!=digest(packed[i].encode()) or rejected.get("bodyFrame")!=delta["bodyFrame"] or rejected.get("report",{}).get("accepted") is not False:raise SessionUnavailable("Invalid batch rejected interval receipt")
            fields=dict(inputsHash=plan_hash,fromSeq=from_seq,initialHash=old_hash,seq=final_seq,stateHash=prior,bodyFrame=last_body)
            self._check(result,"batch-candidate",**fields)
            if before_accept:before_accept(result,mode)
            ack=self.channel.call(dict(kind="batchCommit",**self._id(),**fields));self._check(ack,"batch-committed",**fields)
            if self.path:vast.atomic_json(self.path,dict(protocol=PROTOCOL,kernel=self.kernel,assetHash=self.asset_hash,checkpoint=checkpoint,journal=[],seq=final_seq,stateHash=prior,bodyFrame=last_body))
            self.checkpoint=checkpoint;self.journal=[];self.seq=final_seq;self.state_hash=prior;self.body_frame=last_body
            metrics=dict(kind="batch",mode=mode,seq=final_seq,intervals=len(rows),requestedIntervals=len(inputs),rejected=bool(rejected),roundTrips=2,
                bytesOut=self.channel.sent-out,bytesIn=self.channel.received-inc,computeMs=sum(r["computeMs"] for r in rows),wallMs=(time.perf_counter()-begin)*1000,
                deltaBytes=sum(len(wire(r["stateDelta"])) for r in rows),geometryBytes=sum(len(wire(r["geometry"])) for r in rows if "geometry" in r),
                sensoryBytes=sum(len(wire(r["sensory"])) for r in rows),stateBytes=len(base) if base is not None else len(base64.b64decode(checkpoint["stateBytes"])),inputBytes=len(plan.encode()))
            if "accelerator" in result:metrics["accelerator"]=result["accelerator"]
            self.stats.append(metrics)
            return dict(frames=verified,rejected=rejected,metrics=metrics)
    def view(self):
        with self.lock:
            try:
                r=self.channel.call(dict(kind="view",**self._id(),seq=self.seq,stateHash=self.state_hash))
                self._check(r,"geometry",seq=self.seq,stateHash=self.state_hash,bodyFrame=self.body_frame);return r
            except SessionUnavailable:
                if self.mode!="remote":raise
                self._start(self.local,"local");return self.view()
    def try_remote(self):
        """At an accepted boundary, placement may recover without a new rental."""
        with self.lock:
            if not self.remote or self.mode=="remote":return False
            try:self._start(self.remote,"remote");return True
            except (SessionUnavailable,OSError,ValueError,zlib.error,subprocess.SubprocessError):self._start(self.local,"local");return False
    def close(self):
        with self.lock:
            if self.channel:self.channel.close();self.channel=None
            self._verified_local=self._pending_local=None
