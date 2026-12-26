import argparse, copy, json, random, statistics, time
from pathlib import Path
BATCHES=(1,2,4,8,16,32)
RUNS=(("baseline",1),("lowram-off",1),("optimized",1),("checkpoint-off",1),*(("optimized",n) for n in BATCHES[1:]))
def fixture_plan(hist,n=128):
    pairs=sorted((tuple(map(int,k.split("x"))),v) for k,v in hist.items())
    cumulative=[]
    for s,v in pairs:cumulative.append((s,v+(cumulative[-1][1] if cumulative else 0)))
    from bisect import bisect_right
    ends=[i[1] for i in cumulative]
    if n<len(pairs):raise ValueError("fixture count cannot cover input dimensions")
    remain=n-len(pairs)
    sizes=[s for s,v in pairs]+[cumulative[bisect_right(ends,(i+.5)*ends[-1]/remain)][0] for i in range(remain)]
    random.Random(4).shuffle(sizes)
    return sizes
def caption_lengths(hist,n):
    seq=[int(k) for k,c in sorted(hist.items(),key=lambda item:int(item[0])) for _ in range(c)]
    if not seq:raise ValueError("no caption length observations")
    out=[seq[min(len(seq)-1,int((i+.5)*len(seq)/n))] for i in range(n)]
    random.Random(9).shuffle(out)
    return out
def fixtures(root):
    from PIL import Image,ImageDraw
    dst=root/"dataset";dst.mkdir(exist_ok=True)
    meta=json.loads((root/"dimensions.json").read_text())
    words=["geometric blocks","paper shapes","colored rectangles","vertical lines","matte gray background","flat studio light","contrast along edges","layered blue triangles","small red details","overlapping silhouettes","sharp diagonal contour","neutral test pattern"]
    sizes=fixture_plan(meta["sizes"]); lengths=caption_lengths(meta["captionWords"],len(sizes))
    for i,((w,h),target) in enumerate(zip(sizes,lengths)):
        r=random.Random(i)
        im=Image.new("RGB",(w,h),(35,55,75));d=ImageDraw.Draw(im)
        for _ in range(28):
            x,y=r.randrange(w),r.randrange(h)
            d.rectangle((x,y,min(w-1,x+r.randrange(1,w)),min(h-1,y+r.randrange(1,h))),fill=tuple(r.randrange(256) for _ in range(3)))
        f=dst/(f"{i:032x}_0.jpg");im.save(f,quality=87)
        target=max(1,target)
        ws=" ".join(r.choice(words) for _ in range(target)).split()
        f.with_suffix(".txt").write_text(" ".join(ws[:target]))
def config_for(base, root, batch):
    d=copy.deepcopy(base)
    d.update(data=str(root.parent/"dataset"),model_path=str(root.parent/"model"))
    d["training_loop"]["batch_size"]=batch
    d["training_loop"]["num_epochs"]=2 if batch>=8 else 1
    d["checkpoint"]={"save_frequency":1000000,"output_path":str(root/"output")}
    return d
def result_row(rows, warm, baseline=.4620556, baseline_seconds=1.87):
    timed=rows[warm:]; seconds=sum(x["seconds"] for x in timed)
    if not timed or seconds<=0: raise ValueError("no recorded updates")
    images=sum(x["images"] for x in timed)
    applied=sum(x["delta"] for x in timed)
    if any(x["delta"]!=1 for x in rows):raise ValueError("native optimizer did not apply one update per batch")
    points=[x["seconds"]/x["images"] for x in timed]
    return {"sampleStdevSecPerImage":statistics.stdev(points) if len(points)>1 else None,"rangeSecPerImage":[min(points),max(points)],"timedImages":images,"timedUpdates":applied,"allUpdates":sum(x["delta"] for x in rows),"seconds":seconds,"imagesPerSecond":images/seconds,"secPerImage":seconds/images,"reference5090Per1000":baseline*baseline_seconds/3.6}
class Window:
    def __init__(self,it,step,limit,rows,callback=lambda _:None,clock=time.perf_counter,extend=lambda _:False):
        self.it,self.step,self.limit,self.rows,self.callback,self.clock,self.extend=it,step,limit,rows,callback,clock,extend
    def __getattr__(self,k):return getattr(self.it,k)
    def total_number_of_steps(self):return self.limit
    def __iter__(self):
        while len(self.rows)<self.limit:
            t=self.clock();before=self.step();batch=next(self.it)
            yield batch
            delta=self.step()-before
            row=dict(seconds=self.clock()-t,images=len(batch.data),delta=delta,iteration=self.it.num_iterations)
            self.rows.append(row);self.callback(row)
            if len(self.rows)==self.limit and self.extend(self.rows):self.limit+=3
def trial(root,mode,batch,beat):
    import importlib.metadata
    from mflux_cuda_runtime import configure
    cfg=root/"config.json";configure(str(cfg),None,root)
    import mlx.core as mx
    from mflux.models.common.training.state.training_state import TrainingState
    from mflux_warm_start import run_training
    rows=[];warm=3 if batch<=4 else 1; measured=12 if batch<=4 else 3
    begin=time.perf_counter();state_started=[None]
    def record(row):
        with (root/"updates.jsonl").open("a") as f:
            f.write(json.dumps(row)+"\n")
    def promising(samples):
        return batch>=8 and len(samples)==warm+measured and beat is not None and result_row(samples,warm)["secPerImage"]<.95*beat
    class BenchState(TrainingState):
        def __init__(self,*a,**k):
            super().__init__(*a,**k)
            self.iterator=Window(iter(self.iterator),lambda:int(self.optimizer.optimizer.step.item()),warm+measured,rows,record,extend=promising)
            state_started[0]=time.perf_counter()-begin
            (root/"started.json").write_text(json.dumps({"prepSeconds":state_started[0],"mlx":importlib.metadata.version("mlx"),"mflux":importlib.metadata.version("mflux")}))
        def should_save(self,spec):
            super().should_save(spec)
            return False
        def save(self,adapter,spec):
            return None
    run_training(config=str(cfg),root=root,cache_root=root.parent/"encoded-cache-v1",policy_path=root/"policy.json",state_type=BenchState)
    assert len(rows) in (warm+measured,warm+measured+3) and all(r["images"]==batch for r in rows), "unexpected actual native batch sizes"
    result=result_row(rows,warm);result.update(batch=batch,mode=mode,prepSeconds=state_started[0],processSeconds=time.perf_counter()-begin,mlxPeakBytes=mx.get_peak_memory(),warmupUpdates=warm)
    (root/"metrics.json").write_text(json.dumps(result,indent=2))
if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("command",choices=("fixture","trial"));a.add_argument("root",type=Path);a.add_argument("--mode");a.add_argument("--batch",type=int);a.add_argument("--beat",type=float);o=a.parse_args()
    if o.command=="fixture": fixtures(o.root)
    else: trial(o.root,o.mode,o.batch,o.beat)
