"""Trusted Mac CPU numerical peer for renderer-owned physical intervals.

The same binary64 native solver and local worker are used as the measured
portable reference. No browser input selects an executable or resource
budget. Missing capacity, a stale source, or a failed candidate leaves the
original complete renderer CPU solver authoritative.
"""
from __future__ import annotations
import hashlib,json,os,pathlib,platform,re,shutil,stat,subprocess,threading
from textile_session import Channel,Coordinator,SessionUnavailable,wire,digest

CATALOG="textile-native-cpu-runtime"
HEX=re.compile(r"[0-9a-f]{64}")
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def configured(data):return platform.system()=="Darwin" and (pathlib.Path(data)/CATALOG/"release.json").is_file()
def host_memory():
    if platform.system()!="Darwin":raise SessionUnavailable("Mac CPU numerical host required")
    try:return int(subprocess.check_output(["/usr/sbin/sysctl","-n","hw.memsize"],text=True,timeout=2).strip())
    except (OSError,ValueError,subprocess.SubprocessError) as e:raise SessionUnavailable("Mac physical memory unavailable") from e
def available_memory():
    try:
        raw=subprocess.check_output(["/usr/bin/memory_pressure","-Q"],text=True,timeout=2)
        m=re.search(r"System-wide memory free percentage:\s*(\d+)%",raw)
        if not m:raise SessionUnavailable("Current Mac memory pressure unavailable")
        return host_memory()*int(m.group(1))//100
    except (OSError,ValueError,subprocess.SubprocessError) as e:raise SessionUnavailable("Mac memory pressure unavailable") from e

def checked_file(path,expected,executable=False):
    if not isinstance(expected,str) or not HEX.fullmatch(expected):raise SessionUnavailable("Invalid exact local artifact identity")
    mode=path.lstat().st_mode
    if not stat.S_ISREG(mode) or mode&0o022 or executable and not mode&0o111 or sha(path)!=expected:
        raise SessionUnavailable("Exact local numerical artifact differs: "+path.name)
    return path

class PortableCatalog:
    def __init__(self,source,catalog):
        self.source=pathlib.Path(source);self.catalog=pathlib.Path(catalog)
        self.reservations=threading.RLock();self.channels=[]
        try:
            self.release=json.loads((self.catalog/"release.json").read_bytes())
            raw=(self.catalog/"manifest.json").read_bytes();self.manifest=json.loads(raw)
            spec=self.manifest["cpu"];self.spec=spec
            files=self.manifest["files"]
            kernel=digest(json.dumps(files,sort_keys=True,separators=(",",":")).encode())
            if (digest(raw)!=self.release["bundle"] or kernel!=self.release["kernel"] or kernel!=self.manifest["kernel"]
                or spec["protocol"]!="variational-v2" or spec["precision"]!="binary64"
                or spec["platform"]!=platform.system() or spec["architecture"]!=platform.machine()
                or type(self.release["memory_bytes"]) is not int or type(spec["buffer_bytes"]) is not int
                or not 0<spec["buffer_bytes"]<=self.release["memory_bytes"]<host_memory()
                or type(self.release["checkpoint_frames"]) is not int or self.release["checkpoint_frames"]<=0
                or spec["source_sha256"]!=files["native/textile_gpu/solver.cpp"]
                or not all(n in files for n in ("textile_session_worker.mjs","textile_gpu.mjs","web/textile_physics.js","web/textile_device_solver.js"))):
                raise SessionUnavailable("Local CPU release identity differs")
            self.kernel=kernel;self.memory=self.release["memory_bytes"]
            self.binary=checked_file(self.catalog/"cpu"/spec["sha256"],spec["sha256"],True)
            node=pathlib.Path(spec["node_path"])
            if not node.is_absolute():raise SessionUnavailable("Unverified local Node path")
            self.node=checked_file(node.resolve(),spec["node_sha256"],True)
            self.matches()
        except (OSError,KeyError,ValueError,TypeError,subprocess.SubprocessError) as e:
            raise SessionUnavailable("Local CPU catalog unavailable: "+str(e)) from e
    def matches(self):
        for name,h in self.manifest["files"].items():
            f=(self.source/name).resolve()
            # The project pins node_modules separately. No arbitrary
            # traversal or browser-supplied content is accepted.
            if pathlib.PurePosixPath(name).is_absolute() or ".." in pathlib.PurePosixPath(name).parts or not f.is_file() or sha(f)!=h:
                raise SessionUnavailable("Active CPU numerical source differs: "+name)
        return True
    def _outstanding(self):
        # Actual resident bytes are already reflected by memory_pressure.
        # Only executing requests reserve possible growth. The authoritative
        # dispatcher serializes physical work; idle contexts consume their
        # measured resident bytes (already charged by system pressure).
        self.channels[:]=[c for c in self.channels if c.current()]
        return sum(max(0,self.memory-c.sample_rss()) for c in self.channels if c.active.is_set())
    def _admit(self):
        if available_memory()<self.memory+self._outstanding():
            raise SessionUnavailable("Mac memory pressure cannot admit native CPU session")
    def begin(self,channel):
        with self.reservations:
            if available_memory()<max(0,self.memory-channel.sample_rss())+self._outstanding():
                raise SessionUnavailable("Mac memory pressure cannot admit active CPU interval")
            channel.active.set()
    def _open_channel(self,asset_sha256):
        with self.reservations:
            self._admit()
            channel=PortableChannel(self,asset_sha256=asset_sha256)
            self.channels.append(channel)
            return channel
    def open_asset(self,asset,frame):
        self.matches()
        with self.reservations:self._admit()
        def local(epoch):
            return self._open_channel(digest(wire(asset)))
        return Coordinator(asset,self.kernel,local,body_frame=frame,checkpoint_frames=self.release["checkpoint_frames"])

class PortableChannel(Channel):
    def __init__(self,catalog,*,asset_sha256):
        self.catalog=catalog;self.stopped=threading.Event();self.device=None;self.stop_lock=threading.Lock()
        self.active=threading.Event();self.peak_rss=0
        if available_memory()<catalog.memory:raise SessionUnavailable("Mac memory pressure before native CPU launch")
        trace=os.getenv("TEXTILE_NATIVE_HOST_PROFILE")=="1" and os.getenv("TEXTILE_NATIVE_ENERGY_TRACE")=="1"
        self.device=subprocess.Popen([str(catalog.binary)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=None,
            env={"PATH":"/usr/bin:/bin","TEXTILE_GPU_BUFFER_BYTES":str(catalog.spec["buffer_bytes"]),
                 "TEXTILE_NATIVE_ENERGY_TRACE":"1" if trace else "0",
                  "TEXTILE_NATIVE_RETRY_TELEMETRY":"1",
                  "TEXTILE_NATIVE_STAGNATION_PRUNE":"1",
                 "TEXTILE_NATIVE_BLOCK_RETRY":"0" if os.getenv("TEXTILE_NATIVE_BLOCK_RETRY")=="0" else "1",
                 "TEXTILE_NATIVE_REPLAY_PREFIX":"1" if os.getenv("TEXTILE_NATIVE_REPLAY_PREFIX")=="1" else "0",
                 "ROOM_SKIN_COHERENCE":"0" if os.getenv("ROOM_SKIN_COHERENCE")=="0" else "1",
                 "ROOM_SKIN_THREADS":os.getenv("ROOM_SKIN_THREADS",""),
                 "ROOM_PHYSICAL_SKIN_LOD":"1" if os.getenv("ROOM_PHYSICAL_SKIN_LOD","1")=="1" else "0",
                 "TEXTILE_NATIVE_HOST_PROFILE":"1" if os.getenv("TEXTILE_NATIVE_HOST_PROFILE")=="1" else "0"})
        try:
            fds=self.device.stdout.fileno(),self.device.stdin.fileno()
            env=dict(TEXTILE_PHYSICAL_LOCAL="1",TEXTILE_GPU_DEVICE="portable",TEXTILE_GPU_POLICY="qualified",
                ROOM_PROFILE_SKIN_LOD="1" if os.getenv("TEXTILE_NATIVE_HOST_PROFILE")=="1" else "0",
                TEXTILE_GPU_PROTOCOL="variational-v2",TEXTILE_GPU_ASSET=asset_sha256,
                TEXTILE_GPU_READ_FD=str(fds[0]),TEXTILE_GPU_WRITE_FD=str(fds[1]))
            super().__init__([str(catalog.node),str(catalog.source/"textile_session_worker.mjs")],
                memory_bytes=catalog.memory,timeout=None,pass_fds=fds,device_env=env)
        except BaseException:
            self._stop_device();raise
        finally:
            self.device.stdin.close();self.device.stdout.close()
        self.placement_limits={"device":"portable","bufferBytes":catalog.spec["buffer_bytes"]}
        threading.Thread(target=self._watch,daemon=True).start()
    def current(self):
        return not self.stopped.is_set() and self.device.poll() is None and self.proc.poll() is None
    def _stop_device(self):
        self.stopped.set()
        with self.stop_lock:
            if self.device and self.device.poll() is None:
                self.device.terminate()
                try:self.device.wait(timeout=2)
                except subprocess.TimeoutExpired:self.device.kill();self.device.wait()
    def rss(self):
        try:
            raw=subprocess.check_output(["/bin/ps","-o","rss=","-p",f"{self.device.pid},{self.proc.pid}"],text=True,timeout=1)
            return sum(int(v) for v in raw.split())*1024
        except (OSError,ValueError,subprocess.SubprocessError):return 0
    def sample_rss(self):
        value=self.rss()
        self.peak_rss=max(self.peak_rss,value)
        return value
    def _watch(self):
        while not self.stopped.wait(1) and self.current():
            try:
                rss=self.sample_rss()
                # The remaining reservation is what still needs to fit;
                # the already resident working set is not counted twice.
                if rss<=0 or rss>self.catalog.memory:break
                with self.catalog.reservations:
                    required=self.catalog._outstanding()
                    if self.active.is_set() and available_memory()<required:break
            except (OSError,ValueError,SessionUnavailable,subprocess.SubprocessError):break
        if not self.stopped.is_set():
            self._stop_device()
            if self.proc.poll() is None:self.proc.terminate()
    def call(self,q):
        if not self.current():raise SessionUnavailable("Native CPU reservation unavailable")
        self.catalog.begin(self)
        try:
            r=super().call(q)
            rss=self.sample_rss()
            if not self.current() or rss<=0 or rss>self.catalog.memory:
                raise SessionUnavailable("Native CPU reservation changed before acceptance")
            return r
        finally:self.active.clear()
    def interrupt(self):
        self._stop_device()
        super().interrupt()
    def close(self):
        self.stopped.set()
        super().close()
        self._stop_device()
