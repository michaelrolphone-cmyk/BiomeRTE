"""Owned transport adapter: official pinned HTTP normalization + official split CLI.

The upstream quantized worker does not support separate projector paths in
persistent mode. This initial qualification deliberately executes one official
CLI inference per request. It does not patch vendor sources or pretend weights
are persistent. Bound to loopback; normal clients reach it only through SSH.
"""
import json,os,signal,subprocess,sys,threading,time
from pathlib import Path
from types import SimpleNamespace

def make_backend(upstream,model,projector):
    sys.path.insert(0,str(upstream))
    import serve_sensenova_decision as api
    args=SimpleNamespace(model_name=api.MODEL,media_root=Path.cwd()/"empty-media",max_request_mib=32)
    class OneShot(api.Backend):
        def available(self):return True
        def infer(self,request):
            start=time.monotonic()
            cmd=[str(upstream/"build/cuda/bin/sensenova-decision-infer"),str(model),str(projector)]
            running=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=upstream)
            peaks=[];finished=threading.Event()
            def sample():
                while not finished.is_set():
                    try:
                        r=subprocess.run(["nvidia-smi","--query-gpu=memory.used","--format=csv,noheader,nounits"],capture_output=True,text=True,timeout=2)
                        if r.returncode==0:peaks.extend(int(x.strip()) for x in r.stdout.splitlines() if x.strip().isdigit())
                    except (OSError,subprocess.SubprocessError):pass
                    finished.wait(.25)
            monitor=threading.Thread(target=sample,daemon=True);monitor.start()
            try:out,err=running.communicate(json.dumps(request,allow_nan=False).encode())
            finally:finished.set();monitor.join(timeout=3)
            if running.returncode:
                # Never write request text or raw model error to the remote logs.
                raise api.RequestError(500,"Official split Q8 inference failed")
            response=json.loads(out)
            response["providerMetrics"]=dict(mode="official-split-one-shot",wallSeconds=time.monotonic()-start,includesModelLoad=True,peakGpuMemoryMiB=max(peaks) if peaks else None)
            return response
        def close(self):pass
    return api,OneShot(args)

def main(upstream,model,projector,ready):
    api,worker=make_backend(upstream,model,projector)
    class Quiet(api.Handler):
        def log_message(self,*args):pass
    with api.ThreadingHTTPServer(("127.0.0.1",18777),Quiet) as server:
        server.worker=worker;server.limit=worker.limit;server.slots=threading.BoundedSemaphore(1)
        warm=worker.predict(api.ROUTING_EXAMPLE,{})
        if warm.get("answers",{}).get("route",{}).get("choice")!="review":raise RuntimeError("Official public text smoke fixture failed")
        receipt=dict(event="ready",mode="official-split-one-shot",warmup=warm.get("providerMetrics",{}),port=18777)
        tmp=ready.with_suffix(".tmp");tmp.write_text(json.dumps(receipt));tmp.replace(ready)
        def stop(*_):threading.Thread(target=server.shutdown,daemon=True).start()
        signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
        server.serve_forever()

if __name__=="__main__":main(*(Path(x).resolve() for x in sys.argv[1:]))
