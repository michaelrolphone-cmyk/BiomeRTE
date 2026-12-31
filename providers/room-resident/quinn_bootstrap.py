"""Owned provisioning and native llama.cpp server, run inside a selected lease.
Only immutable public weights/runtime are downloaded. No vendor code changes.
"""
from __future__ import annotations
import argparse,hashlib,json,os,platform,shutil,subprocess,time,urllib.request,uuid
from pathlib import Path
import quinn_config as config

def run(args,**kw):
    return subprocess.run([str(x) for x in args],check=True,**kw)

def capture(args):
    return subprocess.check_output([str(x) for x in args],text=True,stderr=subprocess.STDOUT).strip()

def file_digest(p):
    with Path(p).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def verified(path,record):
    p=Path(path)
    return p.is_file() and p.stat().st_size==record["bytes"] and file_digest(p)==record["sha256"]

def downloaded(root,record):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    dest=root/record["name"]
    if verified(dest,record):return dest
    # Reuse partial downloads only by their exact pinned artifact identity.
    # An invalid complete artifact is preserved diagnostically, never accepted.
    if dest.exists():dest.rename(root/(dest.name+".invalid-"+uuid.uuid4().hex))
    part=dest.with_suffix(".part")
    if part.exists() and part.stat().st_size>=record["bytes"] and not verified(part,record):
        part.rename(root/(part.name+".invalid-"+uuid.uuid4().hex))
    if not verified(part,record):
        url="https://huggingface.co/"+config.MODEL_REPO+"/resolve/"+config.MODEL_REV+"/"+record["name"]
        args=["curl","--fail","--location","--retry","3","--output",str(part)]
        if part.exists():args+=["--continue-at","-"]
        run(args+[url])
    if not verified(part,record):raise ValueError("Pinned public model artifact SHA/size differs: "+record["name"])
    os.replace(part,dest);return dest

def fingerprint():
    caps=capture(["nvidia-smi","--query-gpu=compute_cap","--format=csv,noheader"]).splitlines()
    arch=sorted({s.strip().replace(".","") for s in caps if s.strip()})
    if not arch or any(not a.isdigit() for a in arch):raise ValueError("Cannot verify actual CUDA GPU architecture")
    return dict(runtime=config.RUNTIME_REV,cuda=capture(["nvcc","--version"]),compiler=capture(["c++","--version"]),
        cmake=capture(["cmake","--version"]),arch=arch,machine=platform.machine(),system=platform.system(),
        libc=list(platform.libc_ver()),nativeCPU=False,build="Release;GGML_CUDA=ON;LLAMA_BUILD_SERVER=ON;LLAMA_CURL=OFF")

def binary_files(build):
    paths=sorted(p for p in (Path(build)/"bin").iterdir() if p.is_file() and (p.name=="llama-server" or ".so" in p.name))
    if not any(p.name=="llama-server" for p in paths):raise ValueError("Missing native llama-server")
    return {p.name:dict(bytes=p.stat().st_size,sha256=file_digest(p)) for p in paths}

def build_native(root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    for tool in ("git","curl","cmake","ninja","c++","nvcc"):
        if not shutil.which(tool):break
    else:tool=None
    if tool is not None:
        run(["apt-get","update"]);run(["apt-get","install","-y","--no-install-recommends","ca-certificates","curl","git","cmake","ninja-build","build-essential"])
    keydata=fingerprint();key=config.digest(keydata);src=root/"source"/config.RUNTIME_REV;build=root/"build"/key
    receipt=build/"build-receipt.json"
    if receipt.exists():
        old=json.loads(receipt.read_text())
        if old.get("fingerprint")==keydata and old.get("files")==binary_files(build):
            print("Verified retained native build",key,flush=True);return build/"bin"/"llama-server",old
        raise ValueError("Existing native build receipt differs; explicit repair required")
    if not src.exists():
        src.mkdir(parents=True);run(["git","init",src]);run(["git","-C",src,"remote","add","origin",config.RUNTIME_REPO])
    if not (src/"CMakeLists.txt").is_file():
        run(["git","-C",src,"fetch","--depth=1","origin",config.RUNTIME_REV])
        run(["git","-C",src,"checkout","--detach",config.RUNTIME_REV])
    if capture(["git","-C",src,"rev-parse","HEAD"])!=config.RUNTIME_REV:raise ValueError("Native pinned runtime revision differs")
    if capture(["git","-C",src,"status","--porcelain","--untracked-files=no"]):raise ValueError("Native upstream tracked source modified")
    run(["cmake","-S",src,"-B",build,"-G","Ninja","-DCMAKE_BUILD_TYPE=Release","-DGGML_CUDA=ON",
         "-DGGML_NATIVE=OFF","-DLLAMA_BUILD_SERVER=ON","-DLLAMA_BUILD_TESTS=OFF","-DLLAMA_BUILD_EXAMPLES=OFF",
         "-DLLAMA_CURL=OFF","-DCMAKE_CUDA_ARCHITECTURES="+";".join(keydata["arch"])])
    run(["cmake","--build",build,"--target","llama-server","-j",str(max(1,os.cpu_count() or 1))])
    row=dict(schema=1,key=key,fingerprint=keydata,files=binary_files(build),verifiedAt=time.time())
    config.write_json(receipt,row);return build/"bin"/"llama-server",row

def request(url,body=None):
    req=urllib.request.Request(url,data=None if body is None else json.dumps(body).encode(),headers={"Content-Type":"application/json"})
    return json.load(urllib.request.urlopen(req,timeout=10))

def gpu():
    raw=capture(["nvidia-smi","--query-gpu=uuid,name,memory.total,memory.used,compute_cap","--format=csv,noheader,nounits"])
    return [dict(uuid=a.strip(),name=b.strip(),totalMiB=int(c),usedMiB=int(d),computeCap=e.strip()) for a,b,c,d,e in (line.split(",",4) for line in raw.splitlines())]

def check_ready(port,serving,proc):
    endpoint="http://127.0.0.1:"+str(port)
    while proc.poll() is None:
        try:
            h=request(endpoint+"/health")
            if h.get("status")!="ok":raise ValueError("loading")
            rows=request(endpoint+"/slots")
            if not isinstance(rows,list) or len(rows)!=serving["slots"]:
                raise RuntimeError("Native physical server slot count differs from chosen configuration")
            ctx=[x.get("n_ctx") for x in rows]
            if ctx!=[serving["contextPerSlot"]]*serving["slots"]:
                raise RuntimeError("Native per-slot context differs from chosen configuration: "+str(ctx))
            return dict(slots=len(rows),contexts=ctx,health=h,gpu=gpu())
        except (OSError,ValueError,urllib.error.URLError):time.sleep(.5)
    raise RuntimeError("Native llama-server exited before readiness: "+str(proc.returncode))

def serve(root,cache,selected,*,port=18778,benchmark=False,benchmark_only=False,hourly=None):
    root=Path(root);cache=Path(cache);root.mkdir(parents=True,exist_ok=True)
    cfg=config.validate(selected);profile=cfg["servers"]["rented"]
    binary,build=build_native(cache)
    weights={k:downloaded(cache/"weights"/config.MODEL_REV,v) for k,v in config.ARTIFACTS.items()
             if k!="projector" or profile["vision"]}
    # This is a native cache-aware server launch, with exact slot count/context
    # and no auto-fit shrink. Repeated startup re-verifies retained immutable bytes.
    args=[str(binary),*config.server_args(cfg,"rented",weights["model"],weights.get("projector",""),port=port)]
    ready=root/"ready.json";ready.unlink(missing_ok=True)
    before=gpu()
    config.write_json(root/"launch.json",dict(configSHA256=config.digest(cfg),runtime=config.RUNTIME_REV,
        modelRevision=config.MODEL_REV,buildKey=build["key"],args=args,gpuBefore=before))
    env=dict(os.environ,LD_LIBRARY_PATH=str(binary.parent)+":"+os.environ.get("LD_LIBRARY_PATH",""))
    with (root/"server.log").open("ab",buffering=0) as log:
        proc=subprocess.Popen(args,stdout=log,stderr=log,stdin=subprocess.DEVNULL,env=env)
        try:
            info=check_ready(port,profile,proc)
            # Fresh public text/vision JSON-schema smoke before serving.
            import quinn_benchmark as bench
            warm=bench.warmup("http://127.0.0.1:"+str(port),cfg["model"],vision=profile["vision"])
            if not warm["correct"]:raise RuntimeError("Native public format/vision smoke failed")
            after=gpu();initial={g["uuid"]:g["usedMiB"] for g in before}
            delta={g["uuid"]:g["usedMiB"]-initial[g["uuid"]] for g in after if g["uuid"] in initial}
            if profile["gpuLayers"]!=0 and not any(v>0 for v in delta.values()):
                raise RuntimeError("No measured resident CUDA device allocation")
            info.update(gpuAfterWarmup=after,deviceAllocationDeltaMiB=delta,
                        gpuAttribution="sampled device memory; not process-attributed")
            proof=dict(status="ready",workerPid=proc.pid,configSHA256=config.digest(cfg),
                runtime=config.RUNTIME_REV,modelRevision=config.MODEL_REV,buildKey=build["key"],artifactPins=config.ARTIFACTS,
                native=info,warmup=warm,preparedAt=time.time())
            config.write_json(ready,proof);config.write_json(root/"qualification.json",proof)
            if benchmark:
                bench.run_profile("http://127.0.0.1:"+str(port),cfg,root/"benchmark.json",hourly=hourly)
            if benchmark_only:return 0
            return proc.wait()
        finally:
            if proc.poll() is None:
                proc.terminate();proc.wait()
            ready.unlink(missing_ok=True)

def run_matrix(root,cache,cases,*,port=18778,hourly=None):
    """Run only the explicitly requested cases, using one verified cache and
    one provider contract. A failed capacity case is evidence, not a rebid."""
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    results=[];began=time.monotonic()
    for i,case in enumerate(cases):
        selected=config.validate(case["config"]);native=selected["servers"]["rented"]
        run_root=root/f"case-{i:03d}"
        row=dict(index=i,configSHA256=config.digest(selected),contextPerSlot=native["contextPerSlot"],slots=native["slots"])
        started=time.monotonic()
        try:
            rc=serve(run_root,cache,selected,port=port,benchmark=True,benchmark_only=True,hourly=hourly)
            if rc!=0:raise RuntimeError("Native case exited "+str(rc))
            row.update(status="complete",result=json.loads((run_root/"benchmark.json").read_text()),
                       qualification=json.loads((run_root/"qualification.json").read_text()))
        except Exception as exc:
            row.update(status="failed",errorType=type(exc).__name__,error=str(exc))
        row["wallSeconds"]=time.monotonic()-started
        row["estimatedComputeCost"]=None if hourly is None else hourly*row["wallSeconds"]/3600
        results.append(row)
        config.write_json(root/"matrix.json",dict(status="matrix-progress",cases=results,totalCases=len(cases)))
    elapsed=time.monotonic()-began
    config.write_json(root/"matrix.json",dict(status="matrix-complete",cases=results,totalCases=len(cases),
                       totalWallSeconds=elapsed,estimatedComputeCost=None if hourly is None else hourly*elapsed/3600))
    return 0


def main():
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("--cache",type=Path,required=True)
    p.add_argument("--config",type=Path,required=True);p.add_argument("--port",type=int,default=18778);p.add_argument("--benchmark",action="store_true")
    p.add_argument("--matrix-file",type=Path);p.add_argument("--hourly",type=float)
    a=p.parse_args();cfg=json.loads(a.config.read_text())
    try:
        if a.matrix_file:rc=run_matrix(a.root,a.cache,json.loads(a.matrix_file.read_text()),port=a.port,hourly=a.hourly)
        else:rc=serve(a.root,a.cache,cfg,port=a.port,benchmark=a.benchmark,hourly=a.hourly)
    except Exception as exc:
        # Public runtime/bootstrap only; no user payload is logged here.
        config.write_json(a.root/"failure.json",dict(type=type(exc).__name__,error=str(exc),at=time.time()));raise
    finally:config.write_json(a.root/"done.json",dict(at=time.time()))
    raise SystemExit(rc)
if __name__=="__main__":main()
