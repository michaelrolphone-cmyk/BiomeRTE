"""Public synthetic long-context benchmark. Never reads resident files or images."""
from __future__ import annotations
import argparse,base64,concurrent.futures,hashlib,json,math,struct,threading,time,urllib.request,uuid,zlib
from pathlib import Path
import quinn_config as config

def call(endpoint,route,body=None):
    req=urllib.request.Request(endpoint+route,data=None if body is None else json.dumps(body).encode(),
                               headers={"Content-Type":"application/json"})
    return json.load(urllib.request.urlopen(req))

def png_uri(rgb):
    def chunk(tag,data):return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data)&0xffffffff)
    w=h=96
    raw=b"".join(b"\0"+bytes(rgb)*w for _ in range(h))
    png=b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(raw))+chunk(b"IEND",b"")
    return "data:image/png;base64,"+base64.b64encode(png).decode()

def schema(properties):
    return {"type":"json_schema","json_schema":{"name":"qualification","strict":True,"schema":
       {"type":"object","properties":properties,"required":list(properties),"additionalProperties":False}}}

def smoke_body(model,vision):
    if vision:
        content=[{"type":"text","text":"Name the solid color in this synthetic image. Use the JSON schema."},
                 {"type":"image_url","image_url":{"url":png_uri((0,0,255))}}]
        fmt=schema({"color":{"type":"string","enum":["blue","red","green"]}})
        wanted={"color":"blue"}
    else:
        content="The public test ledger identifier is KESTREL-42. Return that identifier."
        fmt=schema({"identifier":{"type":"string"}});wanted={"identifier":"KESTREL-42"}
    return dict(model=model,messages=[dict(role="system",content="Return only the requested structured JSON."),
                 dict(role="user",content=content)],temperature=0,stream=False,reasoning_effort="none",
                 thinking_budget_tokens=0,max_tokens=96,response_format=fmt),wanted

def warmup(endpoint,model,vision=True):
    results=[]
    for mode in ([False,True] if vision else [False]):
        body,wanted=smoke_body(model,mode);t=time.monotonic();reply=call(endpoint,"/v1/chat/completions",body);elapsed=time.monotonic()-t
        choice=reply["choices"][0];result=json.loads(choice["message"]["content"])
        results.append(dict(vision=mode,correct=result==wanted and choice.get("finish_reason")!="length",
                       wallSeconds=elapsed,usage=reply.get("usage"),timings=reply.get("timings")))
    return dict(correct=all(x["correct"] for x in results),results=results)

def sample_messages(n,nonce):
    """Unique, realistic-length synthetic telemetry records and exact evidence.
    No actual resident data, names, photos, files, prompts or model logs."""
    early="A-"+nonce[:12];late="B-"+nonce[-12:]
    rows=[f"Reference dispatch accepted: exact early identifier {early}. This decision is not completed."]
    for i in range(n):
        if i==n//2:rows.append(f"Later verified transition: exact late identifier {late}.")
        rows.append(f"Record {i:06d}: component {i%31:02d}, revision {(i*17)%997:03d}, measured displacement {(i*23)%1000/1000:.3f} metres, "
                    f"observation {'unchanged' if i%3 else 'changed'}, receipt {'confirmed' if i%5 else 'uncertain'}, "
                    "review the evidence before selecting a new action.")
    if n==0:rows.append(f"Later verified transition: exact late identifier {late}.")
    rows.append("Return the early and late identifiers exactly, and explain in four short sentences why accepted input alone does not prove completion.")
    return [dict(role="system",content="You are a neutral equipment ledger analyst. Return one JSON object conforming to the requested schema."),
            dict(role="user",content="\n".join(rows))],{"early":early,"late":late}

def token_count(endpoint,messages):
    formatted=call(endpoint,"/apply-template",{"messages":messages,"reasoning_effort":"none"})["prompt"]
    return len(call(endpoint,"/tokenize",{"content":formatted,"add_special":False,"parse_special":True})["tokens"])

def near_context(endpoint,context,reserve,nonce):
    goal=context-reserve
    if goal<=0:raise ValueError("Benchmark output reserve exceeds context")
    lo=0;hi=1
    while token_count(endpoint,sample_messages(hi,nonce)[0])<=goal:
        lo=hi;hi*=2
    while hi-lo>1:
        middle=(lo+hi)//2
        if token_count(endpoint,sample_messages(middle,nonce)[0])<=goal:lo=middle
        else:hi=middle
    messages,wanted=sample_messages(lo,nonce);measured=token_count(endpoint,messages)
    return messages,wanted,measured

def stream(endpoint,body,wanted,measured,barrier=None):
    req=urllib.request.Request(endpoint+"/v1/chat/completions",data=json.dumps(body).encode(),
                               headers={"Content-Type":"application/json"})
    if barrier:barrier.wait()
    t=time.monotonic();first=None;content=[];usage=None;timings=None;finish=None
    with urllib.request.urlopen(req) as response:
        for raw in response:
            line=raw.decode().strip()
            if not line.startswith("data:"):continue
            value=line[5:].strip()
            if value=="[DONE]":break
            row=json.loads(value)
            if row.get("error"):raise RuntimeError("Native benchmark stream failed")
            usage=row.get("usage") or usage;timings=row.get("timings") or timings
            for choice in row.get("choices",[]):
                delta=choice.get("delta",{})
                if delta.get("content") or delta.get("reasoning_content"):
                    if first is None:first=time.monotonic()-t
                if delta.get("content"):content.append(delta["content"])
                finish=choice.get("finish_reason") or finish
    elapsed=time.monotonic()-t
    try:
        parsed=json.loads("".join(content))
        correct=all(parsed.get(k)==v for k,v in wanted.items()) and finish!="length"
        schema_ok=set(parsed)=={"early","late","explanation"} and isinstance(parsed["explanation"],str)
    except (ValueError,TypeError):correct=schema_ok=False
    return dict(tokenizerPrompt=measured,usage=usage,timings=timings,ttftSeconds=first,wallSeconds=elapsed,
                finishReason=finish,correct=correct,schemaValid=schema_ok)

def run_profile(endpoint,cfg,output,*,hourly=None,output_tokens=512):
    cfg=config.validate(cfg);s=cfg["servers"]["rented"]
    context,slots=s["contextPerSlot"],s["slots"]
    output_tokens=min(output_tokens,context-1) # benchmark answer reservation, not serving limit
    fmt=schema({"early":{"type":"string"},"late":{"type":"string"},"explanation":{"type":"string"}})
    import quinn_bootstrap as native
    samples=[];max_active=[0];stop=threading.Event()
    def sample():
        while not stop.wait(.25):
            try:
                rows=call(endpoint,"/slots");max_active[0]=max(max_active[0],sum(bool(r.get("is_processing")) for r in rows))
                samples.append(native.gpu())
            except Exception:pass
    results=[]
    # Distinguish isolated throughput from concurrent lane throughput.
    for concurrency in sorted({1,slots}):
        jobs=[]
        for n in range(concurrency):
            nonce=uuid.uuid4().hex
            msgs,wanted,count=near_context(endpoint,context,output_tokens+64,nonce)
            body=dict(model=cfg["model"],messages=msgs,response_format=fmt,temperature=0,stream=True,
                stream_options={"include_usage":True},timings_per_token=True,reasoning_effort="none",
                thinking_budget_tokens=0,max_tokens=output_tokens,cache_prompt=False)
            jobs.append((body,wanted,count))
        max_active[0]=0;samples.clear();stop.clear()
        watcher=threading.Thread(target=sample,daemon=True);watcher.start();barrier=threading.Barrier(concurrency)
        began=time.monotonic()
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
                futures=[pool.submit(stream,endpoint,*job,barrier) for job in jobs]
                rows=[f.result() for f in futures]
        finally:
            elapsed=time.monotonic()-began;stop.set();watcher.join()
        peak={}
        for measurement in samples:
            for d in measurement:peak[d["uuid"]]=max(peak.get(d["uuid"],0),d["usedMiB"])
        result=dict(concurrency=concurrency,observedActiveSlots=max_active[0],wallSeconds=elapsed,requests=rows,
                    sampledPeakGpuMiB=peak,estimatedComputeCost=None if hourly is None else hourly*elapsed/3600)
        results.append(result)
        config.write_json(output,dict(schema=1,configSHA256=config.digest(cfg),slotContext=context,physicalSlots=slots,
                          results=results,benchmarkOnly=True))
    return results

def matrix(base,contexts=(32768,65536,131072),slots=(1,2)):
    """Exactly requested Cartesian hardware test cases; no rental or calls."""
    result=[]
    for context in contexts:
        for count in slots:
            cfg=config.validate(base)
            cfg["servers"]["rented"].update(contextPerSlot=context,slots=count)
            result.append(dict(config=config.validate(cfg),memory=config.memory_estimate(cfg,"rented")))
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument("--config",type=Path,required=True);p.add_argument("--endpoint",default="http://127.0.0.1:18778")
    p.add_argument("--output",type=Path);p.add_argument("--hourly",type=float);p.add_argument("--matrix",action="store_true")
    p.add_argument("--contexts",nargs="+",type=int,default=[32768,65536,131072]);p.add_argument("--slots",nargs="+",type=int,default=[1,2])
    a=p.parse_args();cfg=json.loads(a.config.read_text())
    if a.matrix:print(json.dumps(matrix(cfg,a.contexts,a.slots),indent=2));return
    if not a.output:p.error("Provide benchmark output receipt")
    run_profile(a.endpoint,cfg,a.output,hourly=a.hourly)
if __name__=="__main__":main()
