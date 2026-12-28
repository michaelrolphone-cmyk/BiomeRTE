// Native entry point: exact swept hand capsules plus bounded grip, release
// and shared state transaction. Controlled probes, not autonomous reach.
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {capsule} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240,V=(...v)=>new Vector3(...v);
function sample(){
 const n=4,p=[],uv=[],faces=[];
 for(let j=0;j<=n;j++)for(let i=0;i<=n;i++){
   p.push([(i-2)*.015,.5,(j-2)*.015]);uv.push([i*.015,j*.015]);
   if(i&&j){const k=j*(n+1)+i;faces.push([k-n-2,k-1,k],[k-n-2,k,k-n-1]);}
 }
 const m=assemblePattern({panels:[{id:'cloth',p,uv,faces,material:'cotton'}],seams:[]},'worn',PRESETS.cotton);m.stepSeconds=dt;
 softContacts([m],constraints,dt,null,{},null,true);
 return m;
}
function run(device,kind,handoff=false){
 setVariationalDevice(device);const m=sample(),snap=[],dispatch=[];
 // A 3 mm native spherical fingertip and a 2.5 mm swept segment,
 // moving through the actual cloth contact margin from outside.
 const r=.003,z=-.004;
 function hand(y,oldY,x=0,oldX=x){
   const a=V(x,y,z),b=kind==='sphere'?a:V(x+.006,y,z+.001),oldA=V(oldX,oldY,z),oldB=kind==='sphere'?oldA:V(oldX+.006,oldY,z+.001);
   return capsule('handR',a,b,r,oldA,oldB);
 }
 const steps=[[hand(.50325,.5035)], [hand(.50315,.50325,.00005,0)], []];
 for(const [i,shapes] of steps.entries()){
   // Exercise an actual CPU-owned grip between native intervals. On
   // resumption the worker needs the new checkpoint. Request release
   // substep geometry to exercise the observed, noncompact retry path.
   if(handoff)setVariationalDevice(i===1?null:device);
   const before={...device?.stats};
   const h=i===1?{id:m.id,binding:{f:[12],w:[1]},origin:m.p[12].clone(),goal:m.p[12].clone().add(V(.00001,0,0)),capacityN:.001,stiffnessNPerM:3000}:null;
   const r=stepCloth([m],shapes,m.links,h?[h]:[],{dt,passes:6,gravity:0,preferIterations:true,
     captureMaterialSubsteps:handoff&&i===2?new Set([m.id]):undefined});
   assert.ok(r.checked&&!r.rejected&&(i!==0||r.unresolvedJ===0),kind+" interval "+i+" "+JSON.stringify(r));
   const row={r,force:m.contactEstimate.forceN,nodes:Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]])),contacts:m.contacts,
     p:m.p.flatMap(p=>p.toArray()),prev:m.prev.flatMap(p=>p.toArray()),history:[...m.relaxedStrain],energy:shellEnergy(constraints(m),dt),h:h&&{force:h.forceEstimateN,slip:h.slipM}};
   if(device){
     const key=device.stats.device==='cuda'?'deviceIntervals':'portableIntervals';
     dispatch.push({native:device.stats[key]-before[key],fallback:device.stats.fallbacks-before.fallbacks,rollbacks:device.stats.rollbacks-before.rollbacks,outer:r.nativeOuter??null});
     assert.equal(device.stats.faults-before.faults,0);
   }
   snap.push(row);
 }
 assert.ok(snap[0].nodes.handR?.length>0&&snap[0].force>0&&snap[0].r.workBoundJ>0);
 assert.ok(snap[1].h.force>0&&snap[1].h.force<=.001&&snap[1].h.slip>0);
 assert.equal(snap[2].nodes.handR,undefined);
 return {snap,dispatch};
}
const backend=process.argv.includes('--reference')?null:await variationalDevice();
if(!process.argv.includes('--reference'))assert.ok(backend);
const results=[],cases=[['sphere',false],['segment',false]];
if(process.argv.includes('--check-handoff'))cases.push(['sphere',true]);
for(const [kind,handoff] of cases){
 const cpu=run(null,kind,handoff),native=backend&&run(backend,kind,handoff),error={};
 if(native)for(const [i,x] of cpu.snap.entries()){
   const y=native.snap[i];
   assert.deepEqual(y.nodes,x.nodes);assert.deepEqual(y.contacts,x.contacts);
   const compare=(k,a,b,tol=1e-12)=>{const e=Math.abs(a-b);error[k]=Math.max(error[k]??0,e);assert.ok(e<=tol,kind+' '+k+' '+e)};
   for(const k of ['p','prev','history'])x[k].forEach((v,j)=>compare(k,v,y[k][j]));
   compare('force',x.force,y.force,1e-10);
   for(const k of ['workBoundJ','capsuleWorkJ','unresolvedJ','substeps'])compare(k,x.r[k],y.r[k]);
   for(const k of Object.keys(x.energy))compare(k,x.energy[k],y.energy[k]);
   if(x.h)for(const k of Object.keys(x.h))compare('grip'+k,x.h[k],y.h[k],1e-10);
 }
 if(native){
   assert.deepEqual(native.dispatch.map(r=>r.native),handoff?[1,0,1]:[1,1,1]);
   assert.ok(native.dispatch.every(r=>r.fallback===0),JSON.stringify(native.dispatch));
   for(const [i,d] of native.dispatch.entries()){
     if(handoff&&i>0){assert.equal(d.outer,null);continue;}
     assert.equal(d.outer?.acceptedSubsteps,cpu.snap[i].r.substeps);
     if(i>0)assert.ok(d.outer.trials>d.outer.acceptedSubsteps,'Expected real native retries');
   }
 }
 results.push({kind,handoff,error,dispatch:native?.dispatch,control:cpu.snap.map(x=>({work:x.r.workBoundJ,signedWork:x.r.capsuleWorkJ,force:x.force,nodes:x.nodes,substeps:x.r.substeps,unresolvedJ:x.r.unresolvedJ,grip:x.h}))});
}
setVariationalDevice(null);console.log(JSON.stringify({scope:'Actual native swept capsule, bounded grip, release via stepCloth',device:backend?.stats,results}));
