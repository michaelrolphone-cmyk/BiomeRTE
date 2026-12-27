// Private read-only fixture. The canvas stub suppresses texture painting only.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {registerHooks} from 'node:module';
import {createHash} from 'node:crypto';
import {Scene} from 'three';

const [path,count='8',mode='fixed']=process.argv.slice(2),n=Number(count);
const bytes=readFileSync(path),state=JSON.parse(bytes),q=state.quiltSurface;
assert(q?.dynamics?.format==='f64le-v1'&&state.silk&&state.objects&&state.portraitDigest);
// A live room without a workshop still owns and advances its saved quilt.
assert(Number.isSafeInteger(q.seq)&&Number.isFinite(state.clock),'incomplete room state');
assert(n>0&&Number.isInteger(n)&&['fixed','live'].includes(mode));
const sha=b=>createHash('sha256').update(b).digest('hex');
const packed=readFileSync(process.env.PORTRAIT_PACK);
assert.equal(sha(packed),state.portraitDigest,'wrong enrolled rig');
let current;
const profile=!!process.env.PHYSICAL_PROFILE;
const reconstruct=process.env.PHYSICAL_RECONSTRUCT==='1';
const audit=reconstruct||process.env.PHYSICAL_AUDIT==='1',intervals=[];
globalThis.__measureRoomTrial=(meshes,shapes,opts)=>{
 const m=current&&meshes.find(m=>m.id==='quilt');
 if(!m)return;
 const row={before:sample(m,shapes,true),shapes,profile:profile?{}:undefined,trials:0,ms:-performance.now()};
 current.push(row);
 const options={...opts,reconstruct,profile:row.profile,trace:e=>{
   // No energy evaluation or contact query inside a speculative trial.
   if(!e.decision&&e.ids?.includes('quilt')){
     row.trials++;
     if(!Number.isFinite(e.gain))row.nonfiniteTrials=(row.nonfiniteTrials??0)+1;
     else if(!row.worstTrial||e.gain>row.worstTrial.gain){
       const {from,to,level,passes,gain,work}=e;
       row.worstTrial={from,to,level,passes,gain,work};
     }
   }
   opts.trace?.(e);
 }};
 return {options,row};
};
// Same observational probe on control and candidate. One call per outer interval.
registerHooks({load(url,ctx,next){
 if(!url.endsWith('/web/textile_physics.js'))return next(url,ctx);
 const marker='function* stepClothSteps(meshes,shapes,seams,handles,options={}){';
 let source=readFileSync(new URL(url),'utf8');
 if(audit){
   // Capture stored and kinetic energy before catastrophic rollback.
   // This hook reads a private copy and never mutates live trial caches.
   const balance='const gain=energy-initialEnergy-report.workBoundJ;';
   assert(source.includes(balance));
   source=source.replace(balance,balance+
     '\n globalThis.__roomBalance(meshes,gain,report.workBoundJ,restart);');
 }
 assert(source.includes(marker));
 // Capture a rejection reason before a legacy receiver drops the message.
 // Forward the original generator's yields and exceptions unchanged.
 return {shortCircuit:true,format:'module',source:source.replace(marker,marker+`
   const probe=globalThis.__measureRoomTrial(meshes,shapes,options);
   try{return yield* measuredSteps(meshes,shapes,seams,handles,probe?.options??options);}
   catch(error){if(probe)probe.row.failure=error.message;throw error;}
 }
 function* measuredSteps(meshes,shapes,seams,handles,options){`)};
}});
const {loadRig}=await import('../train_movement.mjs');
const {buildBedroom}=await import('../web/bedroom.js');
const {buildBody}=await import('../web/body.js');
const {Sheet,H,capsule,saveDynamics}=await import('../web/room_fabric.js');
const {shellEnergy,makeShell}=await import('../web/textile_shell.js');
const {softContacts,projectCapsules}=await import('../web/textile_contact.js');
const {staticSelfIntersections}=audit?await import('../web/textile_static_contact.js'):{};
// Use an independent owner even for a read-only query. In particular, a
// static triangle query installs zero inverse masses in the owner's BVH.
function sample(m,shapes,start){
 const p=m.p.map(v=>v.clone()),copy={...m,p,prev:m.prev.map(v=>v.clone()),
   relaxedStrain:m.relaxedStrain?.slice(),contacts:{},contactNodes:{}};
 const shell=makeShell(copy),dt=m.stepSeconds??H,energy=shellEnergy(shell,dt);
 const momentumNs=[0,0,0];
 let massKg=0,peakSpeedMps=0;
 for(let i=0;i<p.length;i++)if(shell.inv[i]){
   const mass=1/shell.inv[i],v=p[i].clone().sub(copy.prev[i]).divideScalar(dt);
   massKg+=mass;peakSpeedMps=Math.max(peakSpeedMps,v.length());
   for(let j=0;j<3;j++)momentumNs[j]+=mass*v.getComponent(j);
 }
 const data=Buffer.from(saveDynamics(m).data,'base64');
 const result={energy,momentumNs,massKg,peakSpeedMps,stepSeconds:dt,
   refinement:m.refinement??0,refinementPhase:m.refinementPhase??0,
   geometry:sha(data.subarray(0,24*p.length)),material:sha(data)};
 if(!audit)return result;
 // Pose and cloth are both frozen at the corresponding endpoint. Reusing
 // a moving capsule here would mix CCD impacts with existing penetrations.
 copy.prev=p;
 const frozen=shapes.filter(o=>o.segment).map(({id,segment:s})=>
   capsule(id,start?s.oldA:s.a,start?s.oldB:s.b,s.r));
 const deficits=r=>{
   assert(Array.isArray(r.witnesses),'audit requires collect-only contact support');
   let count=0,maxM=0;
   for(const hit of r.witnesses){
     if(hit.depth>1e-8)count++;
     maxM=Math.max(maxM,hit.depth);
   }
   return {above10nm:count,maxM,uncertain:r.uncertain};
 };
 const self=deficits(softContacts([copy],()=>shell,H,undefined,undefined,undefined,true));
 const capsules=deficits(projectCapsules(copy,frozen,shell.inv,H,undefined,true));
 let solidM=0;
 for(const v of p){
   solidM=Math.max(solidM,m.material.thickness/2-v.y);
   for(const o of shapes)if(!o.segment&&o.distance&&(!o.bounds||o.bounds.containsPoint(v)))
     solidM=Math.max(solidM,-o.distance(v));
 }
 result.static={self,capsules,solidM,crossings:staticSelfIntersections([copy])};
 return result;
}
globalThis.__roomBalance=(meshes,gain,workBoundJ,restart)=>{
 const m=meshes.find(m=>m.id==='quilt'),row=current?.at(-1);
 if(!m||!row)return;
 const shell=makeShell({...m,relaxedStrain:m.relaxedStrain?.slice()});
 const energy=shellEnergy(shell,m.stepSeconds??H);
 const delta=Object.fromEntries(Object.keys(energy).map(k=>[k,energy[k]-row.before.energy[k]]));
 (row.balances??=[]).push({restart:!!restart,energy,delta,gain,workBoundJ});
};
const {gltf,physics,kit}=await loadRig(packed);
const scene=new Scene(),body=buildBody(scene);
const setup=performance.now();
await body.updateAsync(state,state.clock);
await body.loadPortrait(gltf,physics,kit);
await body.updateAsync(state,state.clock);
const pose=body.fabricBody(),setupMs=performance.now()-setup;
assert(pose.joints.Pelvis&&pose.pads.left&&pose.pads.right);
const ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})});
globalThis.document={createElement:()=>({getContext:()=>ctx})};
const room=buildBedroom(scene,{domElement:{dataset:{}},shadowMap:{}});
room.usePrivateWardrobe('Portrait');
const control=room.quiltPhysics,results=[],stats={},delays=[];
let sequence=q.seq,serializedMs=0,observed=0,accepted=0,attempted=0,substeps=0,trials=0;
const hash=createHash('sha256'),timings=[],acceptedTimes=[],rejectedTimes=[];
let reconstructions=0,acceptedResidualJ=0,peakRejectedGainJ=null,attemptMs=0,failedMs=0;
const finish=Sheet.prototype.finish;
Sheet.prototype.finish=function(r){
 finish.call(this,r);
 const row=current.at(-1),m=this.mesh,report=this.integration;
 row.ms+=performance.now();
 assert.equal(typeof report,'object');
 row.ok=report.accepted!==false&&!!report.checked;
 assert(row.ok||report.accepted===false,'unknown acceptance');
 const after=sample(m,row.shapes,false),before=row.before;
 const rollbackIntact=before.material===after.material&&before.stepSeconds===after.stepSeconds&&
   before.refinement===after.refinement&&before.refinementPhase===after.refinementPhase;
 intervals.push({attempt:attempted+1,accepted:row.ok&&!report.reconstructed,reconstructed:!!report.reconstructed,trials:row.trials,solverMs:row.ms,
   balances:row.balances,worstTrial:row.worstTrial,nonfiniteTrials:row.nonfiniteTrials??0,before,after,
   deltaShellJ:after.energy.totalJ-before.energy.totalJ,supportN:row.ok?m.contactEstimate?.forceN:null,
   ...(!row.ok&&{reason:row.failure??report.reason??'integration-rejected',rollbackIntact}),
   report,rigContact:r.rigContact});
 attemptMs+=row.ms;
 if(report.reconstructed){reconstructions++;row.ok=false;}else if(row.ok){
   accepted++;substeps+=report.substeps;acceptedTimes.push(row.ms);
   acceptedResidualJ+=report.unresolvedJ??0;
 }else{
   if(Number.isFinite(report.gain))peakRejectedGainJ=Math.max(peakRejectedGainJ??-Infinity,report.gain);
   rejectedTimes.push(row.ms);failedMs+=row.ms;
 }
 attempted++;trials+=row.trials;timings.push(row.ms);
 for(const [k,v] of Object.entries(row.profile??{}))if(Number.isFinite(v))stats[k]=(stats[k]??0)+v;
 hash.update(JSON.stringify([m.p,m.prev,m.relaxedStrain,m.stepSeconds,m.refinement,m.refinementPhase,report,m.tension,m.contactEstimate,
   Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]])]));
};
const cpu=process.cpuUsage(),start=performance.now();
let last=start,peakStrain=0,peakSupportN=0,peakOverlapM=0,checkpointBytes=0;
for(let i=0;i<n;i++){
 current=[];
 const wall=mode==='fixed'?i*(H+1e-10):(performance.now()-start)/1000;
 const s={...state,clock:state.clock+wall};
 const begin=performance.now();
 if(room.updateAsync)await room.updateAsync(s,{wall},()=>pose,true);
 else room.update(s,{wall},()=>pose,true);
 const elapsed=performance.now()-begin;
 const packet=control.pending();
 if(packet){
   const at=performance.now(),wire=JSON.stringify(packet);serializedMs+=performance.now()-at;
   checkpointBytes+=Buffer.byteLength(wire);
   sequence=packet.seq;observed++;control.acknowledge(sequence);
 }
 const m=control.sheet.mesh;
 peakStrain=Math.max(peakStrain,m.tension||0);
 peakSupportN=Math.max(peakSupportN,m.contactEstimate?.forceN||0);
 for(const shape of room.contactShapes(s))if(shape.distance)
   for(const p of m.p)if(!shape.bounds||shape.bounds.containsPoint(p))peakOverlapM=Math.max(peakOverlapM,-shape.distance(p));
 const now=performance.now();
 delays.push(now-last);last=now;
 results.push([+elapsed.toFixed(2),current.length,current.filter(r=>r.ok).length,sequence]);
 if(process.env.PROGRESS)console.error(JSON.stringify(results.at(-1)));
 if(mode==='live')await new Promise(r=>setTimeout(r,Math.max(1,50-elapsed)));
}
const wallS=(performance.now()-start)/1000,used=process.cpuUsage(cpu);
function percentiles(xs){
 xs.sort((a,b)=>a-b);
 return [.5,.95,.99].map(q=>xs[Math.ceil(xs.length*q)-1]??null);
}
if(reconstruct)assert(reconstructions>0,'expected explicit inverse solve');
assert(attempted>0,'no quilt trials');
console.log(JSON.stringify({fixture:sha(bytes),rig:state.portraitDigest,mode,n,setupMs,
 materialBytes:Buffer.from(q.dynamics.data,'base64').length,initialRefinement:q.dynamics.refinement,
 initialSeq:q.seq,publications:observed,sequence,attempted,accepted,reconstructions,rejected:attempted-accepted-reconstructions,
 trials,substeps,simulatedS:accepted*H,wallS,rate:accepted*H/wallS,
 cpuS:(used.system+used.user)/1e6,maxRSSKiB:process.resourceUsage().maxRSS,
 attemptMs,failedMs,acceptedMs:percentiles(acceptedTimes),rejectedMs:percentiles(rejectedTimes),
 checkpointBytes,solverMs:percentiles(timings),updateGapMs:percentiles(delays),serializedMs,
 peakStrain,peakSupportN,peakOverlapM,acceptedResidualJ,peakRejectedGainJ,unresolvedJ:acceptedResidualJ,final:shellEnergy(control.sheet.shell,control.sheet.mesh.stepSeconds),
 trajectory:hash.digest('hex'),stats,updates:results,audit,intervals}));
