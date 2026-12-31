import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {panel} from '../web/textile_mesh.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {exportContactOrder,deferredContactTopology,importContactOrder,initializeDeferredContactOrder} from '../web/textile_contact.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240;
function example(coupled){
 const make=(id,z)=>assemblePattern({panels:[{id,p:[[0,.5,z],[.039,.501,z],[.002,.538,z+.0001],[.041,.541,z-.0002]],uv:[[0,0],[.039,0],[0,.038],[.039,.038]],faces:[[0,1,2],[1,3,2]],material:'cotton'}],seams:[]},id,PRESETS.cotton);
 if(coupled){
   const a=make('a',0),b=make('b',.0012);for(const p of b.prev)p.z+=.0004;
   return [a,b];
 }
 const m=panel({id:'fresh',material:PRESETS.jersey,width:.08,length:.06,pitch:.02,center:[0,.5,0]});
 for(let i=0;i<m.p.length;i++){m.p[i].x+=i*.000001;m.p[i].z+=i*i*.0000001;m.prev[i].copy(m.p[i]).add(new Vector3(.0001,0,-.0001));}
 return [m];
}
function run(device,coupled,partial=false){
 setVariationalDevice(device);const meshes=example(coupled),out=[];
 for(const m of meshes){
   m.stepSeconds=dt;constraints(m);assert.ok(!exportContactOrder(m)?.triangles);
   if(partial){
     const prior=deferredContactTopology(m,constraints),order={...prior,triangles:prior.topology.faces.map((_,i)=>i).reverse(),edges:null};
     importContactOrder(m,constraints,order);
     const before=exportContactOrder(m);
     assert.throws(()=>initializeDeferredContactOrder(m,constraints,null,[NaN]),/Invalid|identity/);
     assert.deepEqual(exportContactOrder(m),before,'Rejected metadata mutated retained order');
   }
 }
 const prior={...device?.stats};
 for(let i=0;i<2;i++){
   let report,error;try{report=stepCloth(meshes,[],[],[],{dt,passes:6,gravity:0,preferIterations:true});}catch(e){error=e.message;}
   out.push({report,error,order:meshes.map(exportContactOrder),rows:meshes.map(m=>({p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain],force:m.contactEstimate?.forceN??0,nodes:Object.fromEntries(Object.entries(m.contactNodes??{}).map(([k,v])=>[k,[...v]]))})),initializations:(device?.stats.nativeContactOrderInitializations??0)-(prior.nativeContactOrderInitializations??0),fallbacks:(device?.stats.fallbacks??0)-(prior.fallbacks??0),faults:(device?.stats.faults??0)-(prior.faults??0)});
 }
 return out;
}
const backend=await variationalDevice();assert.ok(backend);
const results=[];
for(const [coupled,partial] of [[false,false],[true,false],[false,true]]){
 const reference=run(null,coupled,partial),native=run(backend,coupled,partial);let maxError=0;
 for(let i=0;i<2;i++){
   const a=reference[i],b=native[i];assert.equal(b.error,a.error,JSON.stringify({coupled,i,a:a.error,b:b.error}));assert.equal(b.fallbacks,0,JSON.stringify({coupled,i,stats:backend.stats}));assert.equal(b.faults,0,JSON.stringify({coupled,i,stats:backend.stats}));
   assert.deepEqual(b.order,a.order,'First actual persistent tree permutation changed');
   for(const [j,x] of a.rows.entries()){
     const y=b.rows[j];for(const k of ['p','prev','history'])x[k].forEach((v,t)=>maxError=Math.max(maxError,Math.abs(v-y[k][t])));
     assert.ok(Math.abs(x.force-y.force)<=1e-10);assert.deepEqual(y.nodes,x.nodes);
   }
 }
 assert.ok(maxError<=1e-12,maxError);assert.equal(native[0].initializations,coupled?2:1);assert.equal(native[1].initializations,native[0].initializations);
 results.push({coupled,partial,maxError,initializations:native.map(r=>r.initializations),accepted:native.map(r=>!!r.report?.checked),fallbacks:native[1].fallbacks});
}
setVariationalDevice(null);console.log(JSON.stringify({scope:'Fresh exact first-contact V8 metadata on native numerical geometry, no physical CPU preparation',results,device:backend.stats}));
