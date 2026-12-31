// Run on the durable browser source side. No frame counts, geometry logging,
// live state writes or synthetic replacement of an unavailable material state.
import * as T from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {buildBody} from '../web/body.js';
import {LocalPhysicalDriver} from '../web/textile_local_trial.js';
import {decodePhysicalValue,encodePhysicalValue,equalPhysicalValue} from '../web/host_checkpoint.js';
import {prepareObserverMaterials} from '../web/observer_scene.js';

const read=url=>fetch(url).then(r=>r.json());
const send=(url,value)=>fetch(url,{method:'POST',body:JSON.stringify(value)}).then(r=>r.json());
async function run(){
  const compressed=await fetch('pack');
  const pack=await new Response(compressed.body.pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
  const header=new DataView(pack),m=12+header.getUint32(0,true),p=m+header.getUint32(4,true);
  const script=URL.createObjectURL(new Blob([pack.slice(p)],{type:'text/javascript'}));
  const [gltf,kit]=await Promise.all([new GLTFLoader().parseAsync(pack.slice(12,m),''),import(script)]);
  const scene=new T.Scene(),body=buildBody(scene),renderer=new T.WebGLRenderer(),cam=new T.PerspectiveCamera(43,1,.03,65);
  const eye=new T.PerspectiveCamera(79,1,.045,40),phone=new T.PerspectiveCamera(83,9/16,.012,35);
  body.eyes.add(eye);body.phone.add(phone);phone.position.set(-.023,.057,-.008);
  let sim;
  class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
  await body.loadPortrait(gltf,pack.slice(m,p),{...kit,Mechanics:Measured,surfaceFibres:null});
  prepareObserverMaterials(body.root,renderer,cam,scene);
  const [state,...states]=await read('states'),encoded=await read('checkpoint');
  const start=performance.now();
  await body.updateAsync({...state,wardrobeCheckpoint:decodePhysicalValue(encoded)},state.clock);
  const recovery=body.wardrobeRecovery();
  if(recovery?.material.reconstructionIntervalS!==0||recovery.checkpointDigest!==state.wardrobeCheckpointDigest)
    throw Error('Unverified cold recovery');
  const normalize=x=>{
    delete x.controller.wall;delete x.controller.garment.previous;
    delete x.controller.garment.settleUntil;delete x.controller.tissue.lastTime;return x;
  };
  if(!equalPhysicalValue(normalize(encoded),normalize(encodePhysicalValue(body.wardrobeCheckpoint()))))
    throw Error('Durable readback differs');
  const restoreMs=performance.now()-start,rows=[],events=[];
  let revision=body.wardrobeCheckpointRevision();
  const driver=new LocalPhysicalDriver(q=>send('physical',q),e=>{
    const n=e.numerical??{};
    events.push({mode:e.mode,seq:e.seq,device:n.device,attempts:n.attempts,skin:n.skinLod,portableIntervals:n.portableIntervals,outer:n.nativeOuterSweeps,
      fallbacks:n.fallbacks,faults:n.faults,reason:e.reason});
  });
  body.setLocalPhysicalDriver(driver);
  try{
    for(const s of states){
      events.length=0;
      const t=performance.now();let error;
      try{await body.updateAsync(s,s.clock);}catch(e){error=e.message.slice(0,240);}
      const wallMs=performance.now()-t,r=sim.wardrobeTextiles.pattern.report,n=body.wardrobeCheckpointRevision();
      const frame=body.wardrobeCheckpointFrame(),e=events.at(-1);
      const physical=!!(!error&&n>revision&&r.dt>0&&r.accepted&&r.result?.checked&&r.result.unresolvedJ===0&&
        r.audit?.body===0&&r.audit.self===0&&r.audit.between===0&&frame?.id===s.actionId&&
        frame.epoch===s.physicalEpoch&&frame.clock===s.clock&&frame.elapsed===s.physicalElapsed);
      const accepted=physical&&e?.mode==='local-device'&&e.device==='portable'&&e.portableIntervals>0&&!e.faults&&!e.fallbacks;
      const row={accepted:!!accepted,physical,wallMs,elapsed:s.physicalElapsed,dt:r.dt,error,events:events.slice(),
        lod:body.inspectPhysicalLOD(),solveMs:r.solveMs,profile:r.profile,adaptive:r.adaptive,
        unresolvedJ:r.result?.unresolvedJ,raw:[r.audit?.body,r.audit?.self,r.audit?.between],
        material:r.readings?.map(x=>({extension:x.peakExtension,forceN:x.forceEstimateN,gapM:x.excessSeamGapM}))};
      rows.push(row);await send('progress',row);
      if(!accepted)break;
      revision=n;
    }
  }finally{driver.invalidate();body.setLocalPhysicalDriver(null);}
  const warm=rows.slice(1),ms=warm.reduce((s,r)=>s+r.wallMs,0),accepted=warm.filter(r=>r.accepted).length;
  const simulated=warm.reduce((s,r)=>s+(r.accepted?r.dt:0),0);
  return {restoreMs,rows,warmAccepted:accepted,warmAcceptedPerS:ms?1000*accepted/ms:null,
    warmWallMs:ms,warmMsPerAccepted:accepted?ms/accepted:null,
    warmSimulatedS:simulated,warmSimulatedPerWallS:ms?1000*simulated/ms:null};
}
try{await send('done',await run());}catch(e){await send('done',{error:e.message,stack:e.stack?.slice(0,460)});}
