"""Exact active-solver catalog and asynchronous existing-rental preparation.

Only signed/pushed code bundles staged by the owner are eligible; no new
rental or arbitrary executable is accepted. The regular CPU provider remains
the source of current lease identity and dynamically measured capacity.
"""
import hashlib,json,pathlib,shlex,shutil,subprocess,threading,time
import rental_cpu as cpu
import vast_compute as vast
from textile_session import Channel,RemoteChannel,Coordinator,SessionUnavailable
from textile_session_install import NODE_ARCHIVE,NODE_BINARY

def sha(b):return hashlib.sha256(b).hexdigest()
class Placement:
    def __init__(self,settings,source,catalog,*,memory_bytes,pids,timeout):
        self.settings=settings;self.source=pathlib.Path(source);self.catalog=pathlib.Path(catalog)
        self.memory=memory_bytes;self.pids=pids;self.timeout=timeout;self.lock=threading.Lock();self.prepared=set();self.pending=set()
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
        try:return all(sha((self.source/n).read_bytes())==h for n,h in self.manifest["files"].items() if n.startswith(("web/","node_modules/")) or n=="package.json")
        except OSError:return False
    def local(self,epoch):
        node=shutil.which("node") or ("/usr/local/bin/node" if pathlib.Path("/usr/local/bin/node").is_file() else None)
        if not node:raise SessionUnavailable("Local textile worker runtime unavailable")
        return Channel([node,str(self.source/"textile_session_worker.mjs")],memory_bytes=self.memory,timeout=self.timeout)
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
            existing=json.loads(vast.run_ssh(argv,"python3 -B -c "+shlex.quote(probe),timeout=20))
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
                    return RemoteChannel(self.settings,host,bundle=self.bundle,kernel=self.kernel,memory_bytes=self.memory,pids=self.pids,timeout=self.timeout,session=epoch)
                if host.key not in self.pending:
                    self.pending.add(host.key);threading.Thread(target=self._stage,args=(host,),daemon=True).start()
        raise SessionUnavailable("Existing rental locality being prepared; local computation continues")
    def open(self,asset,*,body_frame,checkpoint_frames,state_path=None):
        # If source differs, derive a distinct local kernel identity; never
        # restore a previous remote checkpoint beneath changed solver bytes.
        kernel=self.kernel
        if not self._matches():
            files={n:sha((self.source/n).read_bytes()) for n in self.manifest["files"] if n.startswith(("web/","node_modules/")) or n=="package.json"}
            kernel=sha(json.dumps(files,sort_keys=True,separators=(",",":")).encode())
        return Coordinator(asset,kernel,self.local,self.remote if kernel==self.kernel else None,
            body_frame=body_frame,checkpoint_frames=checkpoint_frames,state_path=state_path)
