"""Keep the stock upstream Q8 worker alive. All model input is private by default."""
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace


class WorkerFailure(RuntimeError):
    pass


class WorkerInputError(ValueError):
    pass


class NativeWorker:
    """One model initialization; serialize NDJSON transactions, never replay a lost one."""
    def __init__(self, argv):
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

    def _drain(self):
        # Never echo model inputs or file names. Retain recognized actionable error categories.
        categories = {"out of memory":"out_of_memory","cuda error":"cuda_error",
                      "no kernel image":"incompatible_cuda_kernel","invalid device function":"incompatible_cuda_kernel",
                      "could not load vision model":"projector_load_failed",
                      "could not load language model":"language_load_failed",
                      "invalid gguf":"invalid_gguf","ggml_assert":"native_assertion"}
        for line in self.process.stderr:
            line=line.lower()
            for token,code in categories.items():
                if token.encode() in line and code not in self.diagnostics:
                    self.diagnostics.append(code)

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
            try:
                self.process.stdin.write(wire)
                self.process.stdin.flush()
                result=self._read()
                if "error" in result:
                    if result.get("status")==400:raise WorkerInputError("native worker rejected request")
                    code="out_of_memory" if result.get("code")=="out_of_memory" else "native_inference_error"
                    raise WorkerFailure(f"{code}; worker {self.instance}, request {ident}")
                if not isinstance(result.get("answers"),dict):
                    raise WorkerFailure("missing native decision answers")
            except WorkerInputError:
                self.requests=ident
                raise
            except (OSError,WorkerFailure) as e:
                # A partially sent request cannot be matched to a later response. Fail closed,
                # do not respawn/replay or re-use this stream. Upstream supervisor owns recovery.
                self.last_error=type(e).__name__
                self.close()
                raise self._unavailable(f"native request {ident} interrupted: {e}" if isinstance(e,WorkerFailure) else f"native request {ident} transport interrupted") from None
            self.requests=ident
            result["providerMetrics"]={"mode":"official-embedded-persistent","workerInstance":self.instance,
                "workerPid":self.process.pid,"sequence":ident,"includesModelLoad":False,
                "modelLoadSeconds":self.load_seconds,"wallSeconds":time.monotonic()-start}
            return result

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
    engine=NativeWorker([upstream/"build/cuda/bin/sensenova-decision-infer",packed,"--worker"])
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
