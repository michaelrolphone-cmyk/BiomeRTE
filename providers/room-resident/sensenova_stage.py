"""Durable public bootstrap for one SenseNova lease. No credentials or resident inputs."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time
import uuid

REV = "6320962c3725325120cf174a84d2b77f2eb7ddbe"
WEIGHTS_REV = "24011ff4d5b20d55bdca65e3febbade836070d24"
MODEL = Path("weights/model.gguf")
PROJECTOR = Path("weights/projector.gguf")
PACKED = Path("weights/packed.gguf")
BUILD = Path("upstream/build/cuda")
NATIVE = BUILD/"bin/sensenova-decision-infer"
VERIFY = BUILD/"bin/biome-verify-gguf"
REPAIRABLE = frozenset({"native-cuda-build", "native-verifier-build", "pack-and-hash", "native-byte-verification", "public-split-vs-packed-qualification", "persistent-worker-load"})

# Bump only the stages whose behavior changes; do not invalidate every multi-GB
# artifact merely because a later worker-stage implementation changed.
RECIPE = {name:1 for name in ("prerequisites","source-checkout","native-cuda-build","native-verifier-build",
                              "pinned-model-fetch","pack-and-hash","native-byte-verification",
                              "public-split-vs-packed-qualification")}

def atomic(path, body):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix="."+path.name+".", delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(body); out.flush(); os.fsync(out.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True); raise
    try:
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)

def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()

def run(*args):
    sp.run([str(x) for x in args], check=True)

class InterruptedTransfer(sp.CalledProcessError):
    """A detached job explicitly observed a recoverable transport interruption."""

def is_transfer_fault(exe, rc, tail):
    if exe=="curl" and rc in {5,6,7,16,18,28,52,55,56,92}: return True
    text=tail.lower()
    return any(s in text for s in (
        "temporary failure resolving", "could not resolve host", "connection timed out",
        "connection reset", "connection refused", "failed to connect", "the remote end hung up",
        "early eof", "connection closed", "network is unreachable",
        "the requested url returned error: 429", "the requested url returned error: 502",
        "the requested url returned error: 503", "the requested url returned error: 504"))

def run_transfer(*args):
    cmd=[str(x) for x in args]; tail=""
    with sp.Popen(cmd,stdout=sp.PIPE,stderr=sp.STDOUT,text=True,errors="replace",bufsize=1) as proc:
        for line in proc.stdout:
            print(line,end="",flush=True);tail=(tail+line)[-16384:]
        rc=proc.wait()
    if rc:
        error=InterruptedTransfer if is_transfer_fault(cmd[0],rc,tail) else sp.CalledProcessError
        raise error(rc,cmd)

def output(*args):
    return sp.check_output([str(x) for x in args], text=True).strip()

class Journal:
    def __init__(self, root, attempt=None):
        self.root = Path(root)
        self.attempt = attempt or uuid.uuid4().hex
        if not re.fullmatch("[0-9a-f]{32}", self.attempt):
            raise ValueError("Invalid attempt ID")
        self.stage = "prerequisites"
        self.hashes = {}

    def digest(self, name):
        name = self.root/name
        st = name.stat()
        key = (str(name), st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        if key not in self.hashes:
            d = hashlib.sha256()
            with name.open("rb") as f:
                for chunk in iter(lambda: f.read(8<<20), b""): d.update(chunk)
            self.hashes[key] = d.hexdigest()
        return self.hashes[key]

    def event(self, phase, detail):
        self.stage = phase
        with (self.root/"phases.log").open("a") as out:
            # Existing supervisor understands lines ending in the stage ID.
            out.write(f"{int(time.time())} {phase}\n")
        print(f"phase: {phase} ({detail})", flush=True)

    def step(self, phase, inputs, artifacts, action, cache=True):
        self.stage = phase
        if not re.fullmatch(r"[a-z][a-z0-9-]*", phase): raise ValueError("bad phase")
        signature = hashlib.sha256(encode({"recipe":RECIPE.get(phase,1),"inputs":inputs})).hexdigest()
        marker = self.root/"stages"/(phase+".ok.json")
        names = [str(x) for x in artifacts]
        try:
            cached = json.loads(marker.read_bytes())
            if (cache and cached.get("schema")==1 and cached.get("stage")==phase and
                cached.get("inputSHA256")==signature and
                cached["outputs"] == {n:self.digest(n) for n in names}):
                self.event(phase, "verified retained output"); return cached
        except (OSError, KeyError, TypeError, ValueError):
            pass
        self.event(phase, "running")
        started = time.time()
        action()
        row = dict(schema=1, stage=phase, inputSHA256=signature, outputs={n:self.digest(n) for n in names},
                   attempt=self.attempt, startedAt=started, finishedAt=time.time())
        atomic(marker, encode(row)); return row

    def failure(self, exc):
        rc = exc.returncode if isinstance(exc, sp.CalledProcessError) else 1
        rc = max(1, min(255, rc if rc>0 else 128-rc))
        transfer=isinstance(exc,InterruptedTransfer) and self.stage in {"prerequisites","source-checkout","pinned-model-fetch"}
        if self.stage in REPAIRABLE or transfer:
            row=dict(schema=1, attempt=self.attempt, stage=self.stage, exitCode=rc, failedAt=time.time())
            if transfer: row["kind"]="transfer-interruption"
            atomic(self.root/"repairable.json", encode(row))
        # Never advertise terminal status before the actionable receipt is durable.
        atomic(self.root/"done", f"{rc}\n".encode())
        return rc

def get_source():
    run("git","init","-q","upstream")
    url = "https://github.com/OpenSenseNova/SenseNova-Decision.git"
    if sp.run(["git","-C","upstream","cat-file","-e",REV+"^{commit}"], stdout=sp.DEVNULL, stderr=sp.DEVNULL).returncode:
        run_transfer("git","-C","upstream","fetch","--depth=1",url,REV)
    run("git","-C","upstream","checkout","--detach",REV)
    if output("git","-C","upstream","rev-parse","HEAD") != REV:
        raise RuntimeError("Unverified source revision")
    run("git","-C","upstream","diff","--exit-code","HEAD","--",".")

def fetch_one(j, name, remote, expected):
    if name.is_file():
        if j.digest(name) == expected: return
        raise RuntimeError(f"Existing model artifact does not match published digest: {name}")
    part = name.with_suffix(".gguf.part")
    # If transfer completed just before a disconnect/process exit, the remote
    # server may now reject the requested range as HTTP 416. Publish locally
    # only when all bytes already match the pinned release digest.
    if part.is_file() and j.digest(part)==expected:
        os.replace(part,name); return
    url = "https://huggingface.co/sensenova/SenseNova-Decision-4B-GGUF-Q8/resolve/"+WEIGHTS_REV+"/"+remote
    run_transfer("curl","--silent","--show-error","--fail","--location","--retry","3","--retry-all-errors","--continue-at","-","-o",part,url)
    if j.digest(part) != expected: raise RuntimeError(f"Published weight SHA mismatch: {name}")
    os.replace(part,name)

def main(j):
    # Install through Bash before Python only on base images that actually lack it.
    packages = ["ca-certificates","curl","git","cmake","ninja-build","build-essential","python3"]
    def deps():
        run_transfer("apt-get","update","-qq")
        run_transfer("apt-get","install","-y","-qq",*packages)
    j.step("prerequisites",packages,[],deps)
    from sensenova_cache import fingerprint,activate
    if (j.root/"public-cache"/"builds").is_dir() and activate(j.root,fingerprint()):
        print("Verified exact public native ABI cache candidate",flush=True)
    j.step("source-checkout",REV,[],get_source,cache=False)
    cc = output("nvidia-smi","--query-gpu=compute_cap","--format=csv,noheader").splitlines()[0].replace(".","")
    if not cc.isdecimal(): raise RuntimeError("GPU compute capability unavailable")
    compiler = output("nvcc","--version")
    config = ["cmake","-S","upstream","-B",BUILD,"-G","Ninja","-DCMAKE_BUILD_TYPE=Release",
              "-DCMAKE_CUDA_ARCHITECTURES="+cc,
              "-DCMAKE_PROJECT_INCLUDE="+str(Path("sensenova_verify.cmake").resolve()),
              "-DBIOME_GGUF_VERIFY_SOURCE="+str(Path("tests/sensenova_gguf_check.cpp").resolve())]
    def build(target):
        run(*config)
        run("cmake","--build",BUILD,"--target",target,"-j","4")
    identity = [REV,cc,compiler,output("c++","--version").splitlines()[0]]
    j.step("native-verifier-build",identity+[j.digest("sensenova_verify.cmake"),j.digest("tests/sensenova_gguf_check.cpp")],
           [VERIFY],lambda:build("biome-verify-gguf"))
    j.step("native-cuda-build",identity,[NATIVE],lambda:build("sensenova-decision-infer"))
    j.stage = "pinned-model-fetch"
    from sensenova_gguf_pack import Q8_SHA, PROJECTOR_SHA, pack
    Path("weights").mkdir(exist_ok=True);Path("empty-media").mkdir(exist_ok=True)
    def weights():
        fetch_one(j, MODEL, "SenseNova-Decision-4B-Q8_0.gguf", Q8_SHA)
        fetch_one(j, PROJECTOR, "mmproj-SenseNova-Decision-4B-F16.gguf", PROJECTOR_SHA)
    pins = [WEIGHTS_REV,Q8_SHA,PROJECTOR_SHA]
    j.step("pinned-model-fetch",pins,[MODEL,PROJECTOR],weights)
    # The packer independently checks official hashes and uses atomic publication.
    def packit(): atomic("packed-receipt.json",encode(pack(MODEL,PROJECTOR,PACKED)))
    j.step("pack-and-hash",pins+[j.digest("sensenova_gguf_pack.py")],[PACKED,"packed-receipt.json"],packit)
    j.step("native-byte-verification",[j.digest(p) for p in (VERIFY,MODEL,PROJECTOR,PACKED)],[],
           lambda:run(VERIFY,MODEL,PROJECTOR,PACKED,"bytes"))
    cfg=json.loads(Path("session-config.json").read_bytes())
    ctx=cfg.get("contextTokens")
    if ctx:os.environ["SENSENOVA_DECISION_MAX_CTX"]=str(ctx)
    else:os.environ.pop("SENSENOVA_DECISION_MAX_CTX",None)
    if cfg.get("qualifyPersistent") is True:
        names = [NATIVE,MODEL,PROJECTOR,PACKED,"sensenova_qualify_worker.py","sensenova_resident_worker.py",
                 "tests/fixtures/sensenova_public_room_capacity.json"]
        j.step("public-split-vs-packed-qualification",[ctx]+[j.digest(p) for p in names],["qualification.json"],
               lambda:run(sys.executable,"sensenova_qualify_worker.py","upstream",MODEL,PROJECTOR,PACKED,"qualification.json"))
    j.event("persistent-worker-load","starting server; process liveness is never cached")
    run(sys.executable,"sensenova_resident_worker.py",Path("upstream").resolve(),PACKED.resolve(),Path("ready.json").resolve())
    # Returning without error is an orderly exit, unlike a worker failure.
    atomic("done",b"0\n")

if __name__=="__main__":
    journal=Journal(Path.cwd(),os.environ.get("BIOME_SENSENOVA_ATTEMPT"))
    try:
        main(journal)
    except Exception as error:
        print(f"{journal.stage}: {type(error).__name__}: {error}",file=sys.stderr,flush=True)
        sys.exit(journal.failure(error))
