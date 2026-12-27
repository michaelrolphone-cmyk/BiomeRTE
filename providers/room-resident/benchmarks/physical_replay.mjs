// Private read-only fixture. The canvas stub suppresses texture painting only.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {registerHooks} from 'node:module';
import {createHash} from 'node:crypto';
import {Scene} from 'three';

const [path,count='8',mode='fixed']=process.argv.slice(2),n=Number(count);
const bytes=readFileSync(path),state=JSON.parse(bytes),q=state.quiltSurface;
assert(q?.dynamics?.format==='f64le-v1'&&state.silk&&state.objects&&state.portraitDigest);
assert(state.textiles&&Number.isSafeInteger(q.seq)&&Number.isFinite(state.clock),'incomplete room state');
assert(n>0&&Number.isInteger(n)&&['fixed','live'].includes(mode));
const sha=b=>createHash('sha256').update(b).digest('hex');
const packed=readFileSync(process.env.PORTRAIT_PACK);
assert.equal(sha(packed),state.portraitDigest,'wrong enrolled rig');
let current;
const profile=!!process.env.PHYSICAL_PROFILE;
globalThis.__measureRoomTrial=(meshes,opts)=>{
 if(!current||!meshes.some(m=>m.id==='quilt'))return opts;
 const row={ms:-performance.now(),profile:profile?{}:undefined,trials:0};
 current.push(row);
 return {...opts,profile:row.profile,trace:e=>{
   if(!e.decision&&e.ids?.includes('quilt'))row.trials++;
   opts.trace?.(e);
 }};
};
// Same observational probe on control and candidate. One call per outer interval.
registerHooks({load(url,ctx,next){
 if(!url.endsWith('/web/textile_physics.js'))return next(url,ctx);
 const marker='function* stepClothSteps(meshes,shapes,seams,handles,options={}){';
 const source=readFileSync(new URL(url),'utf8');
 assert(source.includes(marker));
 return {shortCircuit:true,format:'module',source:source.replace(marker,marker+
   '\n options=globalThis.__measureRoomTrial(meshes,options);')};
}});
const {loadRig}=await import('../train_movement.mjs');
const {buildBedroom}=await import('../web/bedroom.js');
const {buildBody}=await import('../web/body.js');
const {Sheet,H}=await import('../web/room_fabric.js');
const {shellEnergy}=await import('../web/textile_shell.js');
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
let acceptedSubstepWorkJ=0,attemptMs=0,failedMs=0;
const finish=Sheet.prototype.finish;
Sheet.prototype.finish=function(r){
 finish.call(this,r);
 const row=current.at(-1),m=this.mesh,report=this.integration;
 row.ms+=performance.now();
 assert.equal(typeof report,'object');
 row.ok=report.accepted!==false&&!!report.checked;
 assert(row.ok||report.accepted===false,'unknown acceptance');
 attemptMs+=row.ms;
 if(row.ok){
   accepted++;substeps+=report.substeps;acceptedTimes.push(row.ms);
   acceptedSubstepWorkJ+=report.unresolvedJ??0;
 }else{rejectedTimes.push(row.ms);failedMs+=row.ms;}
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
assert(attempted>0,'no quilt trials');
console.log(JSON.stringify({fixture:sha(bytes),rig:state.portraitDigest,mode,n,setupMs,
 materialBytes:Buffer.from(q.dynamics.data,'base64').length,initialRefinement:q.dynamics.refinement,
 initialSeq:q.seq,publications:observed,sequence,attempted,accepted,rejected:attempted-accepted,
 trials,substeps,simulatedS:accepted*H,wallS,rate:accepted*H/wallS,
 cpuS:(used.system+used.user)/1e6,maxRSSKiB:process.resourceUsage().maxRSS,
 attemptMs,failedMs,acceptedMs:percentiles(acceptedTimes),rejectedMs:percentiles(rejectedTimes),
 checkpointBytes,solverMs:percentiles(timings),updateGapMs:percentiles(delays),serializedMs,
 peakStrain,peakSupportN,peakOverlapM,unresolvedJ:acceptedSubstepWorkJ,final:shellEnergy(control.sheet.shell,control.sheet.mesh.stepSeconds),
 trajectory:hash.digest('hex'),stats,updates:results}));
