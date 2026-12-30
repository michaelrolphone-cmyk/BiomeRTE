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

// A room frame and a material substep have different clocks. Never add
// simultaneous advances together, or count sleeping cloth as a new step.
export function quiltProgress(previous,current,awake){
  const steps=current.acceptedSteps-previous.acceptedSteps;
  const attempted=current.attemptedSteps-previous.attemptedSteps;
  const accepted=Number.isSafeInteger(steps)&&steps>=0&&attempted===steps&&(steps>0||!awake);
  return {attempted,steps,awake,accepted};
}

export function persistentSummary(rows){
  const warm=rows.slice(1);
  const times=new Map(),kernels=new Map();
  const add=(map,name,ms)=>map.set(name,(map.get(name)??0)+ms);
  for(const row of warm){
    // Host scopes nest inside body and room wall time. Scope timers on
    // the GPU overlap the host and must remain an independent ranking.
    let accounted=0;
    for(const [name,s] of Object.entries(row.host?.stages??{})){
      if(s.calls&&s.exclusiveMs>0){add(times,name,s.exclusiveMs);accounted+=s.exclusiveMs;}
    }
    for(const {phase,deviceMs} of row.kernels??[])if(deviceMs>0)add(kernels,phase,deviceMs);
    // Only split the JavaScript body when there were no nested native
    // body scopes. Native room work remains inside the unassigned budget.
    if(!row.nativeBody&&row.timing){
      for(const name of ['poseMs','integrateMs','deformMs','hairMs','faceMs','garmentMs','finishMs']){
        const ms=row.timing[name];
        if(ms>0&&accounted+ms<=row.ms){add(times,'body.'+name,ms);accounted+=ms;}
      }
    }
    if(row.ms>accounted)add(times,'outside native scopes',row.ms-accounted);
  }
  const top=map=>[...map].sort((a,b)=>b[1]-a[1]).slice(0,5)
    .map(([name,ms])=>({name,msPerAttempt:ms/warm.length}));
  const seconds=warm.reduce((n,r)=>n+(r.accepted?r.seconds:0),0);
  const ms=warm.reduce((n,r)=>n+r.ms,0);
  return {firstAttemptMs:rows[0]?.ms??null,topWall:top(times),topDeviceInclusive:top(kernels),
    nativeBodyUpdates:warm.filter(r=>r.accepted&&r.nativeBody).length,
    allBodiesNative:warm.some(r=>r.accepted)&&warm.every(r=>!r.accepted||r.nativeBody),
    simulatedSecondsPerWallSecond:ms?1000*seconds/ms:null,
    quiltSteps:warm.reduce((n,r)=>n+(r.accepted?r.quilt.steps:0),0)};
}
