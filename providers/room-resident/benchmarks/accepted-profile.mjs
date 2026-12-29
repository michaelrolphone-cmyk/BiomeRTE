// Stages are nested native wall-clock measurements. Rank by exclusive cost,
// keeping attempt zero (setup), accepted work and failures distinguishable.
const caller={
  outerInterval:'NativeOuter::run / interval',trial:'NativeOuter::interval',
  solve:'NativeOuter::trial / native dispatch',lineSearch:'Worker::descend',
  solveSkin:'Worker::projectExternal',refitContact:'solveContact / coupled stepPrepared',
  crossContact:'coupled stepPrepared / crossClock',prepare:'native dispatch / NativeOuter::run',
  input:'native dispatch / input buffers',output:'native dispatch / emit',
  allocation:'buffer allocation',upload:'buffer upload',download:'buffer download',copy:'buffer copy',
  orchestration:'native dispatch',
};
export function intervalSummary(rows){
  const warm=rows.slice(1);
  function totals(sample){
    const ms=sample.reduce((v,r)=>v+r.ms,0),accepted=sample.filter(r=>r.accepted);
    return {attempts:sample.length,accepted:accepted.length,wallMs:ms,
      rejectedMs:sample.filter(r=>!r.accepted).reduce((v,r)=>v+r.ms,0),
      advancedS:accepted.reduce((v,r)=>v+r.seconds,0),
      acceptedPerS:ms?1000*accepted.length/ms:null};
  }
  const stages=new Map(),work={};
  for(const {host,attempted,sweeps,rejected} of warm){
    for(const [key,v] of Object.entries({attempted,sweeps,rejected,...host})){
      if(typeof v==='number'&&!['liveBytes','retainedReadbackBytes','peakLiveBytes','skinLodEnabled'].includes(key))
        work[key]=(work[key]??0)+v;
    }
    for(const [name,v] of Object.entries(host?.stages??{})){
      const t=stages.get(name)??{name,caller:caller[name]??'stepPrepared / worker',calls:0,inclusiveMs:0,exclusiveMs:0,bytes:0};
      for(const key of ['calls','exclusiveMs','inclusiveMs','bytes'])t[key]+=v[key]??0;
      stages.set(name,t);
    }
  }
  return {all:totals(rows),warm:totals(warm),work,
    topWarm:[...stages.values()].filter(r=>r.calls).sort((a,b)=>b.exclusiveMs-a.exclusiveMs).slice(0,5)};
}
