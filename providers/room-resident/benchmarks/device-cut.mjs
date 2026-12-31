import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {panel,cut,mass} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240,V=(...a)=>new Vector3(...a);
function run(device,scenario){
 setVariationalDevice(device);
 let meshes;
 const source=panel({id:'original',width:.08,length:.06,center:[0,.5,0],pitch:.015,material:PRESETS.cotton});
 if(scenario.reference){
   // Actual authored nonflat metric, inherited by the physical cut.
   for(const p of source.p)p.y+=.001*Math.cos(p.x*20);source.prev=source.p.map(v=>v.clone());source.referenceP=source.p.map(v=>v.clone());
 }
 const originalMass=mass(source);
 if(scenario.separate){
   const other=panel({id:'unrelated',width:.08,length:.06,center:[.01,.5007,0],pitch:.015,material:PRESETS.jersey});
   if(scenario.reference)other.referenceP=other.p.map(v=>v.clone());
   meshes=[source,other];
   for(const p of other.prev)p.y+=.0004;
 }else{
   meshes=cut(source,V(-.06,.5,0),V(.06,.5,0),V(0,1,0),.02,()=> 'child');
   assert.equal(meshes.length,2);assert.equal(meshes[0].root,meshes[1].root);
   assert.ok(Math.abs(meshes.reduce((a,m)=>a+mass(m),0)-originalMass)<1e-9);
   if(scenario.approach){
     const other=meshes[1],z=Math.sign(other.p.reduce((a,p)=>a+p.z,0));
     for(const p of other.p)p.z+=z*.00015;
     for(const p of other.prev)p.z+=z*.00045;
   }
 }
 for(const m of meshes){m.stepSeconds=dt;m.contactNodes={};}
 softContacts(meshes,constraints,dt,null,{},null,true);
 const before={...device?.stats};
 const prior=meshes.map(m=>({p:m.p.map(v=>v.clone()),prev:m.prev.map(v=>v.clone()),q:[...m.relaxedStrain]}));
 let r,error;
 try{r=stepCloth(meshes,[],[],[],{dt,passes:6,gravity:0,preferIterations:true});}catch(e){error=e.message;}
 if(error)meshes.forEach((m,i)=>{assert.deepEqual(m.p,prior[i].p);assert.deepEqual(m.prev,prior[i].prev);assert.deepEqual(m.relaxedStrain,prior[i].q);});
 const rows=meshes.map(m=>({p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain],energy:shellEnergy(constraints(m),m.stepSeconds),contacts:m.contacts,nodes:Object.fromEntries(Object.entries(m.contactNodes??{}).map(([k,v])=>[k,[...v]])),force:m.contactEstimate?.forceN??0}));
 return {r,error,rows,dispatch:device&&{attempts:device.stats.attempts-before.attempts,coupled:(device.stats.coupledAttempts??0)-(before.coupledAttempts??0),fallbacks:device.stats.fallbacks-before.fallbacks,faults:device.stats.faults-before.faults}};
}
const backend=process.argv.includes('--reference')?null:await variationalDevice(),results=[];
const scenarios=[{reference:false},{reference:true},{reference:false,approach:true},{reference:true,approach:true},{reference:false,separate:true},{reference:true,separate:true}];
const caseIndex=process.argv.indexOf('--case');
if(caseIndex>=0)assert.ok(Number.isInteger(+process.argv[caseIndex+1])&&scenarios[+process.argv[caseIndex+1]],'Invalid exact benchmark case');
for(const scenario of caseIndex>=0?[scenarios[+process.argv[caseIndex+1]]]:scenarios){
 const cpu=run(null,scenario),native=backend&&run(backend,scenario),errors={};
 if(native){
   assert.equal(native.error,cpu.error);assert.equal(native.dispatch.faults,0);assert.equal(native.dispatch.fallbacks,0);assert.ok(native.dispatch.coupled>0,JSON.stringify(native.dispatch));
   const compare=(k,a,b,tol=1e-10)=>{let d=Math.abs(a-b);errors[k]=Math.max(errors[k]??0,d);assert.ok(d<=tol,k+' '+d)};
   for(const [i,x] of cpu.rows.entries()){
     const y=native.rows[i];assert.deepEqual(y.nodes,x.nodes);assert.deepEqual(y.contacts,x.contacts);
     for(const k of ['p','prev','history'])x[k].forEach((v,j)=>compare(k,v,y[k][j],1e-12));
     for(const k of Object.keys(x.energy))compare(k,x.energy[k],y.energy[k]);compare('force',x.force,y.force);
   }
   if(cpu.r)for(const k of ['unresolvedJ','workBoundJ','substeps','merges'])compare(k,cpu.r[k],native.r[k],1e-12);
 }
 results.push({scenario,errors,report:cpu.r,error:cpu.error,contacts:cpu.rows.map(x=>({nodes:x.nodes,contacts:x.contacts})),dispatch:native?.dispatch});
 console.error(JSON.stringify({completedCase:scenario,error:cpu.error,dispatch:native?.dispatch}));
}
setVariationalDevice(null);console.log(JSON.stringify({scope:'Actual cut fragments and independent legacy reference-metric sheets',results,device:backend?.stats}));
