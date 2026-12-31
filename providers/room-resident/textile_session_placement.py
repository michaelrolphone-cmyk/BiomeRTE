"""Exact active-solver catalog and asynchronous existing-rental preparation.

Only signed/pushed code bundles staged by the owner are eligible; no new
rental or arbitrary executable is accepted. The regular CPU provider remains
the source of current lease identity and dynamically measured capacity.
"""
import hashlib,json,pathlib,re,shlex,shutil,subprocess,threading,time
import rental_cpu as cpu
import textile_gpu_local as metal
import vast_compute as vast
from textile_session import Channel,RemoteChannel,Coordinator,SessionUnavailable,wire
from textile_session_install import NODE_ARCHIVE,NODE_BINARY

def sha(b):return hashlib.sha256(b).hexdigest()

def runtime_file(name):
    return name.startswith(("web/","node_modules/","native/textile_gpu/")) or name in (
        "package.json","textile_gpu.mjs","textile_session_worker.mjs",
        "textile_session_guard.py","rental_cpu_sandbox.py","benchmarks/metal_shell_source.py","benchmarks/metal_precision.py")

class Placement:
    def __init__(self,settings,source,catalog,*,memory_bytes,pids,timeout):
        self.gpu_idle=lambda:False
        self.settings=settings;self.source=pathlib.Path(source);self.catalog=pathlib.Path(catalog)
        self.memory=memory_bytes;self.pids=pids;self.timeout=timeout;self.lock=threading.Lock();self.prepared=set();self.pending=set()
        self.warm=None;self.warming=False;self.generation=0;self.warm_report={};self.warm_asset=None
        self.release=json.loads((self.catalog/"release.json").read_text())
        self.bundle=self.release["bundle"];self.kernel=self.release["kernel"]
        manifest=(self.catalog/"manifest.json").read_bytes()
        if sha(manifest)!=self.bundle:raise ValueError("Unverified owner bundle")
        self.manifest=json.loads(manifest)
        if self.manifest["kernel"]!=self.kernel:raise ValueError("Solver catalog identity differs")
        # Fresh local source is authoritative; no remote session can run
        # stale kernel bytes after a solver deployment.
        self.exact=self._matches()
    def _matches(self):
        try:return all(sha((self.source/n).read_bytes())==h for n,h in self.manifest["files"].items() if runtime_file(n))
        except OSError:return False
    def local(self,epoch):
        node=shutil.which("node") or ("/usr/local/bin/node" if pathlib.Path("/usr/local/bin/node").is_file() else None)
        if not node:raise SessionUnavailable("Local textile worker runtime unavailable")
        return Channel([node,str(self.source/"textile_session_worker.mjs")],memory_bytes=self.memory,timeout=self.timeout)
    def local_physical_memory(self):
        if not self.exact or not self._matches():raise SessionUnavailable("Active numerical source differs")
        spec=metal.eligible(self.manifest,self.memory,metal.machine_name(),explicit=True)
        if not spec or spec.get("protocol")!="variational-v2":raise SessionUnavailable("No qualified local numerical device")
        return self.memory-(spec.get("host_reserve_bytes") or 0)

    def open_local_physical(self,asset,body_frame):
        """Explicit colocated GPU candidate; never selects or contacts a rental."""
        if not self.exact or not self._matches():raise SessionUnavailable("Active numerical source differs")
        spec=metal.eligible(self.manifest,self.memory,metal.machine_name(),explicit=True)
        if (not spec or spec.get("protocol")!="variational-v2" or
                not self.gpu_idle()):
            raise SessionUnavailable("No exact qualified colocated device for this physical asset")
        def local(epoch):
            return metal.MetalChannel(self.source,self.catalog,spec,self.gpu_idle,
                memory_bytes=self.memory,timeout=None,physical_local=True,physical_asset=sha(wire(asset)))
        return Coordinator(asset,self.kernel,local,body_frame=body_frame,checkpoint_frames=self.release["checkpoint_frames"])

    def _stage_cuda(self,host,argv):
        # The ordinary CPU installer and its pinned digest stay unchanged.
        # Staging alone never grants admission. The remote guard rechecks
        # the actual UUID, driver, primary, source closure and measurements.
        spec=self.manifest.get("cuda")
        pin=self.release.get("cuda_installer_sha256")
        if not pin or not isinstance(spec,dict) or spec.get("protocol")!="variational-v2":return
        digest=spec.get("sha256")
        if not isinstance(digest,str) or not re.fullmatch("[a-f0-9]{64}",digest):return
        installer=(self.source/"textile_device_install.py").read_text()
        if sha(installer.encode())!=pin:return
        folder=self.catalog/"gpu";binary=folder/digest
        if folder.is_symlink() or binary.is_symlink() or not binary.is_file():return
        if not 0<binary.stat().st_size<=self.memory:return
        raw=binary.read_bytes()
        if sha(raw)!=digest or not cpu.current(self.settings,host):return
        reply=json.loads(vast.run_ssh(argv,"python3 -B -c "+shlex.quote(installer)+" "+self.bundle+" "+digest,
                                      data=raw,timeout=180))
        if reply!=dict(installed=True,sha256=digest):raise ValueError("CUDA stage differs")

    def _stage(self,host):
        key=host.key
        try:
            if not cpu.current(self.settings,host) or not self._matches():return
            limits=cpu.measure(self.settings,host,["wasm"])
            if not limits or limits["pressure"] or limits["cpu"]<=0 or limits["memory"]<self.memory:return
            root="/workspace/biome-rental-cpu-runtime"
            # Fixed verified paths only. Existing cached bytes need no upload.
            probe="import pathlib,json; r=pathlib.Path("+repr(root)+");print(json.dumps({'node':(r/'node-v24.22.2-linux-x64/node').is_file(),'bundle':(r/'textile'/"+repr(self.bundle)+"/'manifest.json').is_file()}))"
            argv=vast.ssh_args(host.instance,self.settings)
            existing=json.loads(vast.run_ssh(argv,"python3 -B -c "+shlex.quote(probe),data=b"",timeout=20))
            installer=(self.source/"textile_session_install.py").read_text()
            if sha(installer.encode())!=self.release["installer_sha256"]:return
            for kind,present,name,extra in [("node",existing["node"],"node-v24.22.2-linux-x64.tar.xz",""),("bundle",existing["bundle"],"bundle.tar.gz"," "+self.bundle)]:
                if present:continue
                if not cpu.current(self.settings,host):return
                raw=(self.catalog/name).read_bytes()
                expected=NODE_ARCHIVE if kind=="node" else self.release["archive_sha256"]
                if sha(raw)!=expected:return
                receipt=json.loads(vast.run_ssh(argv,"python3 -B -c "+shlex.quote(installer)+" "+kind+extra,data=raw,timeout=180))
                if receipt.get("installed") is not True:return
            try:self._stage_cuda(host,argv)
            except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
                # The GPU is optional. The already verified CPU bundle remains usable.
                pass
            if not cpu.current(self.settings,host):return
            with self.lock:self.prepared.add(key)
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):pass
        finally:
            with self.lock:self.pending.discard(key)
    def remote(self,epoch):
        if not self._matches():raise SessionUnavailable("Active solver version changed; use exact local solver")
        eligible=cpu.inventory(self.settings)
        live={h.key for h in eligible}
        with self.lock:self.prepared.intersection_update(live)
        for host in eligible:
            limits=cpu.measure(self.settings,host,["wasm"])
            if not limits or limits["pressure"] or limits["cpu"]<=0 or limits["memory"]<self.memory:continue
            with self.lock:
                if host.key in self.prepared:
                    channel=RemoteChannel(self.settings,host,bundle=self.bundle,kernel=self.kernel,memory_bytes=self.memory,pids=self.pids,timeout=self.timeout,session=epoch)
                    channel.placement_limits={k:limits[k] for k in ("cpu","memory","pressure") if k in limits};return channel
                if host.key not in self.pending:
                    self.pending.add(host.key);threading.Thread(target=self._stage,args=(host,),daemon=True).start()
        raise SessionUnavailable("Existing rental locality being prepared; local computation continues")
    def _current(self,channel):
        if isinstance(channel,metal.MetalChannel):return channel.current()
        return channel.proc.poll() is None and cpu.current(self.settings,channel.host)

    def _accelerated(self,epoch):
        # Absence of device-specific approval keeps the ordinary CPU path.
        if getattr(self,"manifest",{}).get("metal") and self._matches():
            try:
                spec=metal.eligible(self.manifest,self.memory,metal.machine_name())
                if metal.local_preferred(spec,self.release.get("rental_measurement")):
                    return metal.MetalChannel(self.source,self.catalog,spec,self.gpu_idle,
                                              memory_bytes=self.memory,timeout=self.timeout)
            except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
                pass
        return self.remote(epoch)

    def prepare(self,asset=None):
        """One guarded import-warm worker; never wait on the renderer thread."""
        with self.lock:
            if asset is not None:self.warm_asset=wire(asset).decode()
            if self.warm:
                if self._current(self.warm):
                    return dict(self.warm_report,ready=True)
                self.warm.close();self.warm=None
            if self.warming:return dict(self.warm_report,ready=False,pending=True)
            self.warming=True;generation=self.generation
            threading.Thread(target=self._warm,args=(generation,),daemon=True).start()
            return dict(self.warm_report,ready=False,pending=True)
    def _warm(self,generation):
        import uuid
        start=time.perf_counter();channel=None;report={}
        try:
            channel=self._accelerated(uuid.uuid4().hex)
            selected=time.perf_counter();nonce=uuid.uuid4().hex
            with self.lock:prime=getattr(self,"warm_asset",None)
            packet=dict(kind="warm",nonce=nonce,kernel=self.kernel)
            expected={"kind":"warm","protocol":"textile-session/2","nonce":nonce}
            if prime:
                packet.update(asset=prime,assetHash=sha(prime.encode()));expected["assetHash"]=packet["assetHash"]
            reply=channel.call(packet)
            if reply!=expected:
                raise SessionUnavailable("Warm worker identity differs")
            channel.primed_asset=prime
            report=dict(warmMs=(time.perf_counter()-start)*1000,selectionMs=(selected-start)*1000,primeMs=(time.perf_counter()-selected)*1000,bytesOut=channel.sent,bytesIn=channel.received,spare=getattr(channel,"placement_limits",{}))
            with self.lock:
                if generation==self.generation and self._current(channel):
                    self.warm=channel;channel=None;self.warm_report=report
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as e:
            report=dict(reason=str(e)[:200],retryAfterMs=1000*vast.VAST_STATUS_INTERVAL)
        finally:
            if channel:channel.close()
            with self.lock:
                self.warming=False
                if generation==self.generation and self.warm is None:self.warm_report=report
    def cancel_warm(self):
        with self.lock:
            self.generation+=1
            warm=self.warm;self.warm=None;self.warm_asset=None
        if warm:warm.close()
    def claim_warm(self,epoch):
        with self.lock:
            warm=self.warm;self.warm=None;self.warm_asset=None
        if not warm:raise SessionUnavailable("No guarded warm worker")
        if not self._current(warm):
            warm.close();raise SessionUnavailable("Warm worker evicted")
        return warm
    def open(self,asset,*,body_frame,checkpoint_frames,state_path=None,adaptive=False):
        # If source differs, derive a distinct local kernel identity; never
        # restore a previous remote checkpoint beneath changed solver bytes.
        kernel=self.kernel
        if not self._matches():
            files={n:sha((self.source/n).read_bytes()) for n in self.manifest["files"] if runtime_file(n)}
            kernel=sha(json.dumps(files,sort_keys=True,separators=(",",":")).encode())
        remote=(self.claim_warm if adaptive else self.remote) if kernel==self.kernel else None
        return Coordinator(asset,kernel,self.local,remote,
            body_frame=body_frame,checkpoint_frames=checkpoint_frames,state_path=state_path,remote_only=adaptive)
