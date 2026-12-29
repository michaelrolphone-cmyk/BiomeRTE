"""Read-only native PackageManager labels; never derive app identity from UI text."""
import base64
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid
import atexit
from functools import lru_cache
import handset
from concurrent.futures import ThreadPoolExecutor

SOURCE = "android-package-manager"

def parse(raw, requested):
    labels = {}
    for line in raw.splitlines():
        pkg, sep, encoded = line.partition(b"\t")
        if not sep:
            continue
        try:
            package = pkg.decode("ascii")
            label = base64.b64decode(encoded, validate=True).decode("utf-8").strip()
        except (ValueError, UnicodeError):
            continue
        if (package in requested and handset.PACKAGE.fullmatch(package) and label
                and label != package and all(ord(ch) >= 32 for ch in label)):
            labels[package] = label
    return labels

@lru_cache(maxsize=1)
def _built_helper(sdk):
    d8 = sdk/"build-tools/35.0.0/d8"
    if not d8.is_file():
        d8 = sdk/"cmdline-tools/latest/bin/d8"
    if not d8.is_file():
        return None
    source = Path(__file__).with_name("RoomAppIdentity.java")
    directory=tempfile.TemporaryDirectory(prefix="biome-app-identity-")
    work=Path(directory.name)
    jar=work/"identity.jar"
    try:
        subprocess.run(["javac","--release","11","-d",str(work),str(source)],timeout=30,check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run([str(d8),"--min-api","26","--output",str(jar),str(work/"RoomAppIdentity.class")],
                       timeout=45,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except BaseException:
        directory.cleanup()
        raise
    atexit.register(directory.cleanup)
    return jar

def query(adb, requested, previous_signature=None):
    """Read labels when actual installed version/locale or requested identities change."""
    sdk = os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT")
    if not sdk:
        return None, None, None
    requested=sorted(p for p in requested if handset.PACKAGE.fullmatch(p))
    if not requested:
        return {},time.time(),((),b"",b"")
    # Version and locale metadata determine whether the expensive resource lookup
    # needs repeating. No screen, action or label is made fresh by merely polling.
    versions=adb("shell","cmd","package","list","packages","--show-versioncode","--user","current")
    locale=adb("shell","getprop","persist.sys.locale")
    signature=(tuple(requested),tuple(sorted(versions.splitlines())),locale.strip())
    if signature==previous_signature:
        return None,None,signature
    jar=_built_helper(Path(sdk))
    if jar is None:
        return None,None,None
    remote="/data/local/tmp/BiomeRoomIdentity-"+uuid.uuid4().hex+".jar"
    try:
        adb("push",str(jar),remote,timeout=20)
        raw=adb("shell","CLASSPATH="+remote,"app_process","/system/bin","RoomAppIdentity",
                *requested,timeout=45)
        return parse(raw,set(requested)),time.time(),signature
    finally:
        try:adb("shell","rm","-f",remote,timeout=5)
        except (OSError,RuntimeError,subprocess.SubprocessError):pass

class Inventory:
    """Independent optional metadata worker; no touch/input request waits for labels."""
    def __init__(self, adb):
        self.adb=adb
        self.worker=ThreadPoolExecutor(max_workers=1,thread_name_prefix="app-labels")
        self.job=None
        self.labels={}
        self.observed_at=None
        self.requested=frozenset()
        self.pending=frozenset()
        self.refresh_generation=None
        self.signature=None

    def update(self, state, apps, generation):
        # Never expose non-launcher private foreground metadata.
        window=state.get("focusWindow") or {}
        foreground=state.get("package") if not state.get("sensitive") else None
        resumed=window.get("resumedPackage") if not state.get("sensitive") else None
        installed={p for p in apps if isinstance(p,str) and handset.PACKAGE.fullmatch(p)}
        targets=installed|{p for p in (foreground,resumed) if isinstance(p,str) and handset.PACKAGE.fullmatch(p)}
        if self.job is not None and self.job.done():
            try:
                labels,stamp,signature=self.job.result()
                if signature is not None:self.signature=signature
                if stamp is not None:
                    self.labels=labels
                    self.observed_at=stamp
            except (OSError,RuntimeError,ValueError,subprocess.SubprocessError):
                pass # keep last measured metadata; don't forge a label or disrupt input
            self.requested=self.pending
            self.job=None
        if self.job is None and (frozenset(targets)!=self.requested or generation!=self.refresh_generation):
            self.pending=frozenset(targets)
            self.refresh_generation=generation
            self.job=self.worker.submit(query,self.adb,self.pending,self.signature)
        def identity(package):
            label=self.labels.get(package)
            return {"package":package,"label":label,"source":SOURCE} if label else None
        if self.observed_at is not None:
            state["appIdentitiesObservedAt"]=self.observed_at
            state["appIdentities"]=[identity(pkg) for pkg in sorted(installed) if pkg in self.labels]
            for key,pkg in (("foregroundAppIdentity",foreground),("resumedAppIdentity",resumed)):
                value=identity(pkg)
                if value:state[key]=value
        return state

    def close(self):
        self.worker.shutdown(wait=False,cancel_futures=True)
