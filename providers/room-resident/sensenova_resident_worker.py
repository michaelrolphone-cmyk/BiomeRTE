"""Keep the stock upstream Q8 worker alive. All model input is private by default."""
import json
import base64
import io
import re
import tempfile
import struct
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace


REQUEST_IDS = re.compile(r"[0-9a-f]{32}\Z")
_REQUEST_CONTEXT = threading.local()


def request_id(value):
    return value if isinstance(value, str) and REQUEST_IDS.fullmatch(value) else uuid.uuid4().hex


def _image_dimensions(encoded):
    try:
        raw=base64.b64decode(encoded,validate=True)
        if raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw)>=24:
            return list(struct.unpack_from(">II",raw,16))
        if raw.startswith(b"\xff\xd8"):
            i=2
            while i+3<len(raw):
                if raw[i]!=255:break
                while i<len(raw) and raw[i]==255:i+=1
                if i>=len(raw):break
                marker=raw[i];i+=1
                if marker in (0x01,0xD8,0xD9) or 0xD0<=marker<=0xD7:continue
                if marker==0xDA or i+2>len(raw):break
                n=struct.unpack_from(">H",raw,i)[0]
                if n<2 or i+n>len(raw):break
                if marker in (0xC0,0xC1,0xC2,0xC3,0xC5,0xC6,0xC7,0xC9,0xCA,0xCB,0xCD,0xCE,0xCF) and n>=7:
                    height,width=struct.unpack_from(">HH",raw,i+3);return [width,height]
                i+=n
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as im:return list(im.size)
    except Exception:return None


def request_shape(request, byte_count):
    """Metadata only: never store prompt text, asset bytes, option labels or values."""
    request = request if isinstance(request,dict) else {}
    questions = request.get("questions") or {}
    rows = questions.values() if isinstance(questions, dict) else questions if isinstance(questions, list) else ()
    allowed = {"choice", "score", "box", "bbox", "noul", "temporal_grounding"}
    counts = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        kind = row.get("type")
        criteria = row.get("criteria") or {}
        counts.append({"type":kind if isinstance(kind,str) and kind in allowed else "other",
                       "choices":len(criteria) if isinstance(criteria,(dict,list)) else 0})
    assets = request.get("assets") or {}
    media = []
    for asset in assets.values() if isinstance(assets,dict) else ():
        item = {"dimensions":None}
        if isinstance(asset,dict):
            encoded = asset.get("data_base64")
            if isinstance(encoded,str):
                item["dimensions"]=_image_dimensions(encoded)  # No image content is retained.
        media.append(item)
    return {"serializedBytes":int(byte_count),"questionCount":len(counts),
            "questions":counts,"assetCount":len(media),"assets":media}


def persist_receipt(directory, row):
    """Atomic durable metadata, not a recording of the actual model input."""
    if directory is None:return False
    directory=Path(directory)
    try:
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix=".request-",dir=directory)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as f:
                json.dump(row,f,separators=(",",":"),allow_nan=False);f.write("\n")
                f.flush();os.fsync(f.fileno())
            os.replace(tmp,directory/(row["requestId"]+".json"))
            fd=os.open(directory,os.O_RDONLY)
            try:os.fsync(fd)
            finally:os.close(fd)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        return True
    except (OSError,ValueError,TypeError,RuntimeError):
        return False  # Diagnostics must not create an unrelated inference failure.


def native_numeric(line):
    """Recognized allocator/context integers only; never persist raw stderr."""
    line=line.lower()
    result={}
    if "llama_context" in line:
        m=re.search(r"\b(n_ctx|n_ctx_per_seq|n_batch|n_ubatch|n_outputs_max)\s*=\s*(\d+)",line)
        if m:result[m.group(1)]=int(m.group(2))
    m=re.search(r"\b(model|compute|output|kv|state) buffer size\s*=\s*([0-9.]+)\s*mib",line)
    if m:result[m.group(1)+"BufferMiB"]=float(m.group(2))
    backend=re.search(r"\b(cuda[0-9]+|cpu_host|cpu|metal[0-9]*|vulkan[0-9]+)\s+(model|compute|output|kv|state) buffer size\s*=\s*([0-9.]+)\s*mib",line)
    if backend:result[backend.group(1)+"."+backend.group(2)+"BufferMiB"]=float(backend.group(3))
    m=re.search(r"\ballocat(?:ing|e)\s+([0-9.]+)\s*mib",line)
    if m and any(x in line for x in ("cuda","ggml","buffer")):result["allocationRequestedMiB"]=float(m.group(1))
    return result


def native_error_metadata(result):
    code=result.get("code")
    info={"code":code if code in ("out_of_memory",) else ("invalid_input" if result.get("status")==400 else "native_inference_error")}
    # Only a pinned numerical diagnostic may be extracted from the error text.
    error=result.get("error")
    if isinstance(error,str):
        m=re.search(r"could not allocate inference context \((\d+) tokens\)",error)
        if m:
            capacity=int(m.group(1));info["contextAllocationTokens"]=capacity
        m=re.search(r"request requires (\d+) tokens",error)
        if m:info["inputTokens"]=int(m.group(1))
    return info


def usage_metadata(result):
    usage=result.get("usage") or {}
    return {k:int(usage[k]) for k in ("input_tokens","output_tokens") if type(usage.get(k)) is int and usage[k]>=0}


class GpuProbe:
    """One sampler per worker; never add an inference or block model progress."""
    def __init__(self,pid,sample=None):
        self.pid=pid;self.sample=sample;self.lock=threading.Lock()
        self.event=threading.Event();self.closed=threading.Event();self.current=None
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()

    def begin(self):
        token=uuid.uuid4().hex
        with self.lock:self.current={"token":token,"samples":0,"devices":{},"workerAllocations":{}}
        self.event.set()
        return token

    def run(self):
        while not self.closed.is_set():
            self.event.wait(.2)
            if self.closed.is_set():break
            with self.lock:token=(self.current or {}).get("token")
            if not token:continue
            try:snapshot=(self.sample or gpu_snapshot)(self.pid)
            except Exception:snapshot={}
            with self.lock:
                row=self.current
                if row and row["token"]==token:
                    for device in snapshot.get("devices",[]):
                        uid=device.get("uuid");used=device.get("deviceUsedMiB");total=device.get("deviceTotalMiB")
                        if not uid or type(used) is not int or type(total) is not int:continue
                        old=row["devices"].setdefault(uid,{"name":device.get("name"),"totalMiB":total,
                           "firstUsedMiB":used,"peakUsedMiB":used,"lastUsedMiB":used})
                        old["peakUsedMiB"]=max(old["peakUsedMiB"],used);old["lastUsedMiB"]=used
                    for process in snapshot.get("workerAllocations",[]):
                        uid=process.get("gpuUUID");used=process.get("usedMiB")
                        if uid and type(used) is int:row["workerAllocations"][uid]=max(row["workerAllocations"].get(uid,0),used)
                    row["samples"]+=1
            self.closed.wait(.2)

    def finish(self,token):
        with self.lock:
            row=self.current
            if row and row["token"]==token:
                self.current=None;self.event.clear()
                row=dict(row);row.pop("token",None)
                row["meaning"]="Device peak is a sampled lower bound; process allocation is separately attributed when available."
                row["available"]=bool(row["devices"])
                return row
        return {"available":False,"samples":0}

    def close(self):
        self.closed.set();self.event.set()


class WorkerFailure(RuntimeError):
    pass


class WorkerInputError(ValueError):
    pass


class NativeWorker:
    """One model initialization; serialize NDJSON transactions, never replay a lost one."""
    def __init__(self, argv, *, diagnostic_dir=None, session_id=None, attempt=None, model_identity=None):
        self.diagnostic_dir=Path(diagnostic_dir) if diagnostic_dir is not None else None
        self.session_id=session_id;self.attempt=attempt;self.model_identity=model_identity or {}
        self.diagnostic_lock=threading.Lock();self.active_diagnostic=None;self.gpu_probe=None;self.startup_allocator={}
        self.argv = list(map(str,argv))
        self.instance = uuid.uuid4().hex
        self.lock = threading.Lock()
        self.last_error = None
        self.requests = 0
        start = time.monotonic()
        self.process = subprocess.Popen(self.argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE,bufsize=-1)
        self.diagnostics = []
        self.stderr_thread = threading.Thread(target=self._drain,daemon=True)
        self.stderr_thread.start()
        try:
            if self._read().get("ready") is not True:
                raise WorkerFailure("model did not acknowledge initialization")
        except BaseException:
            self.close()
            raise
        self.load_seconds = time.monotonic()-start
        if self.diagnostic_dir is not None:self.gpu_probe=GpuProbe(self.process.pid)

    def _drain(self):
        # Never echo model inputs or file names. Retain recognized actionable error categories.
        categories = {"out of memory":"out_of_memory","cuda error":"cuda_error",
                      "no kernel image":"incompatible_cuda_kernel","invalid device function":"incompatible_cuda_kernel",
                      "could not load vision model":"projector_load_failed",
                      "could not load language model":"language_load_failed",
                      "invalid gguf":"invalid_gguf","ggml_assert":"native_assertion"}
        for line in self.process.stderr:
            line=line.lower()
            with self.diagnostic_lock:
                active=self.active_diagnostic
                for token,code in categories.items():
                    if token.encode() in line:
                        if code not in self.diagnostics:self.diagnostics.append(code)
                        if active is not None and code not in active["nativeDiagnostics"]:active["nativeDiagnostics"].append(code)
                numeric=native_numeric(line.decode(errors="replace"))
                if active is not None:active["nativeAllocator"].update(numeric)
                elif numeric:self.startup_allocator.update(numeric)

    def _unavailable(self,phase):
        code=self.process.poll()
        if code is not None:
            self.stderr_thread.join(timeout=.2)
        return WorkerFailure(f"{phase}; worker {self.instance}, exit={code}, diagnostics={','.join(self.diagnostics) or 'none'}")

    def _read(self):
        line=self.process.stdout.readline()
        if not line:
            raise self._unavailable("native worker closed response stream")
        try:
            val=json.loads(line)
            if not isinstance(val,dict):raise ValueError()
        except (ValueError,UnicodeError):
            raise WorkerFailure("native worker returned invalid JSON") from None
        return val

    def infer(self,request):
        wire=json.dumps(request,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()+b"\n"
        with self.lock:
            if self.last_error or not self.available():
                raise self._unavailable("native worker unavailable")
            ident=self.requests+1
            start=time.monotonic()
            rid=request_id(getattr(_REQUEST_CONTEXT,"request",None))
            did=request_id(getattr(_REQUEST_CONTEXT,"decision",None))
            row=None;token=None
            if self.diagnostic_dir is not None:
                row={"schema":1,"stage":"native-inference","status":"running","requestId":rid,"decisionTraceId":did,
                     "sessionId":self.session_id,"attempt":self.attempt,"workerInstance":self.instance,
                     "workerPid":self.process.pid,"sequence":ident,"startedAt":time.time(),
                     "model":self.model_identity,"shape":request_shape(request,len(wire)),
                     "nativeAllocator":{},"nativeDiagnostics":[],"startupAllocator":dict(self.startup_allocator)}
                with self.diagnostic_lock:self.active_diagnostic=row
                persist_receipt(self.diagnostic_dir,row)
                if self.gpu_probe:token=self.gpu_probe.begin()
            try:
                self.process.stdin.write(wire)
                self.process.stdin.flush()
                result=self._read()
                if "error" in result:
                    if row is not None:row["nativeError"]=native_error_metadata(result)
                    if result.get("status")==400:raise WorkerInputError("native worker rejected request")
                    code="out_of_memory" if result.get("code")=="out_of_memory" else "native_inference_error"
                    raise WorkerFailure(f"{code}; worker {self.instance}, request {ident}")
                if not isinstance(result.get("answers"),dict):
                    raise WorkerFailure("missing native decision answers")
                if row is not None:
                    row["status"]="complete";row["usage"]=usage_metadata(result)
                self.requests=ident
                result["providerMetrics"]={"mode":"official-embedded-persistent","workerInstance":self.instance,
                    "workerPid":self.process.pid,"sequence":ident,"includesModelLoad":False,
                    "modelLoadSeconds":self.load_seconds,"wallSeconds":time.monotonic()-start,
                    "requestId":rid,"decisionTraceId":did}
                return result
            except WorkerInputError:
                self.requests=ident
                if row is not None:row["status"]="rejected"
                raise
            except (OSError,WorkerFailure) as e:
                # Do not replay a possibly partially sent request.
                self.last_error=type(e).__name__
                if row is not None:
                    row["status"]="failed";row.setdefault("nativeError",{"code":type(e).__name__})
                    row["workerExitBeforeClose"]=self.process.poll()
                    row["failureDisposition"]="wrapper-terminates-stream-after-failed-transaction"
                self.close()
                raise self._unavailable(f"native request {ident} interrupted: {e}" if isinstance(e,WorkerFailure) else f"native request {ident} transport interrupted") from None
            finally:
                if row is not None:
                    with self.diagnostic_lock:self.active_diagnostic=None
                    row["finishedAt"]=time.time();row["elapsedSeconds"]=time.monotonic()-start
                    row["workerExitCode"]=self.process.poll()
                    if token and self.gpu_probe:row["gpu"]=self.gpu_probe.finish(token)
                    # Native stderr context values are actual; on a recognized
                    # allocation error the pinned runtime sets all three equal.
                    cap=(row.get("nativeError") or {}).get("contextAllocationTokens")
                    source="pinned runtime allocation-error token count"
                    if not cap and row["shape"]["questionCount"]==1:
                        tokens=(row.get("usage") or {}).get("input_tokens")
                        if tokens:
                            limit=self.model_identity.get("contextLimit") or 262144
                            try:cap=max(tokens,min(int(limit),max(256,((tokens+64+255)//256)*256)))
                            except (TypeError,ValueError):cap=None
                            source="pinned runtime formula from native single-question token count"
                    if cap:
                        row["inferredAllocation"]={"n_ctx":cap,"n_batch":cap,"n_ubatch":cap,"source":source}
                    written=persist_receipt(self.diagnostic_dir,row)
                    if row["status"]=="complete":
                        result["providerMetrics"]["diagnostic"]={k:row[k] for k in ("stage","status","attempt",
                            "shape","nativeAllocator","startupAllocator","nativeDiagnostics","nativeError","gpu","inferredAllocation",
                            "usage","workerExitCode","workerExitBeforeClose","failureDisposition","elapsedSeconds","startedAt","finishedAt") if k in row}
                        result["providerMetrics"]["diagnostic"]["persisted"]=written

    def available(self):
        return self.process.poll() is None and self.last_error is None

    def close(self):
        p=self.process
        if p.poll() is None:
            p.terminate()
            try:p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        for stream in (p.stdin,p.stdout):
            if stream:
                try:stream.close()
                except OSError:pass
        self.stderr_thread.join(timeout=1)
        p.stderr.close()


def gpu_snapshot(pid):
    """NVML via nvidia-smi. Do not mislabel device-wide usage as model-process usage."""
    procids={pid}
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("NSpid:"):procids.update(map(int,line.split()[1:]))
    except (OSError,ValueError):pass
    def rows(query):
        try:
            q=subprocess.run(["nvidia-smi",*query,"--format=csv,noheader,nounits"],capture_output=True,text=True,timeout=5)
            if q.returncode==0:return [r.strip().split(", ") for r in q.stdout.splitlines() if r.strip()]
        except (OSError,subprocess.SubprocessError):pass
        return []
    devices=rows(["--query-gpu=uuid,name,memory.used,memory.total"])
    processes=rows(["--query-compute-apps=pid,used_gpu_memory,gpu_uuid"])
    return {"devices":[{"uuid":r[0],"name":r[1],"deviceUsedMiB":int(r[2]),"deviceTotalMiB":int(r[3])}
                       for r in devices if len(r)==4 and r[2].isdigit() and r[3].isdigit()],
            "workerAllocations":[{"gpuUUID":r[2],"usedMiB":int(r[1])} for r in processes
                                 if len(r)==3 and r[0].isdigit() and int(r[0]) in procids and r[1].isdigit()]}


def backend(upstream,packed):
    sys.path.insert(0,str(upstream))
    import serve_sensenova_decision as api
    engine=NativeWorker([upstream/"build/cuda/bin/sensenova-decision-infer",packed,"--worker"],
        diagnostic_dir=Path.cwd()/"inference-receipts",session_id=Path.cwd().name,
        attempt=os.environ.get("BIOME_SENSENOVA_ATTEMPT"),
        model_identity={"model":"SenseNova-Decision-4B","quantization":"Q8_0","projector":"F16",
          "contextLimit":os.environ.get("SENSENOVA_DECISION_MAX_CTX"),"runtimeRevision":"6320962c3725325120cf174a84d2b77f2eb7ddbe"})
    class Persistent(api.Backend):
        def available(self):return engine.available()
        def infer(self,request):
            try:return engine.infer(request)
            except WorkerFailure as e:raise api.RequestError(503,str(e)) from None
            except WorkerInputError as e:raise ValueError(str(e)) from None
        def close(self):engine.close()
    args=SimpleNamespace(model_name=api.MODEL,media_root=Path.cwd()/"empty-media",max_request_mib=32)
    return api,engine,Persistent(args)


def main(upstream,packed,ready):
    api,e,worker=backend(upstream,packed)
    class Quiet(api.Handler):
        def log_message(self,*args):pass
        def do_POST(self):
            _REQUEST_CONTEXT.request=request_id(self.headers.get("X-Biome-SenseNova-Request-ID"))
            _REQUEST_CONTEXT.decision=request_id(self.headers.get("X-Biome-SenseNova-Decision-ID"))
            try:return super().do_POST()
            finally:
                _REQUEST_CONTEXT.request=None;_REQUEST_CONTEXT.decision=None
    try:
        with api.ThreadingHTTPServer(("127.0.0.1",18777),Quiet) as server:
            server.worker=worker;server.limit=worker.limit;server.slots=threading.BoundedSemaphore(1)
            sample=worker.predict(api.ROUTING_EXAMPLE,{})
            if sample.get("answers",{}).get("route",{}).get("choice")!="review":
                raise WorkerFailure("public routing fixture returned wrong decision")
            receipt={"event":"ready","mode":"official-embedded-persistent","warmup":sample["providerMetrics"],
                     "gpu":gpu_snapshot(e.process.pid),"port":18777}
            # Only public bootstrap/fixture data, never a resident observation.
            for source,key in (("packed-receipt.json","artifact"),("qualification.json","qualification")):
                path=ready.parent/source
                if path.is_file():receipt[key]=json.loads(path.read_text())
            phases=ready.parent/"phases.log"
            if phases.exists():receipt["setupPhases"]=[{"at":int(line.split(" ",1)[0]),"stage":line.split(" ",1)[1]}
                                                       for line in phases.read_text().splitlines()]
            tmp=ready.with_suffix(".tmp");tmp.write_text(json.dumps(receipt));os.replace(tmp,ready)
            def stop(*_):threading.Thread(target=server.shutdown,daemon=True).start()
            signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
            def observe_exit():
                e.process.wait()
                if not stopping.is_set():server.shutdown()
            stopping=threading.Event()
            threading.Thread(target=observe_exit,daemon=True).start()
            try:
                server.serve_forever()
                if not e.available():raise e._unavailable("persistent model exited while serving")
            finally:stopping.set()
    finally:
        ready.unlink(missing_ok=True)
        worker.close()


if __name__=="__main__":main(*(Path(x).resolve() for x in sys.argv[1:]))
