// Run "node benchmarks/device-box.mjs --reference" for the JS control or
// "python3 -B tests/test_device_box.py" to compare with the portable helper.
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {box,describeCollider} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';

const dt=1/240,yaw=.67,center=[.2,.3,-.15],size=[.08,.1,.1],id='rotated support';
const rotate=v=>v.applyAxisAngle(new Vector3(0,1,0),yaw);
function sample(side){
 const n=4,p=[],uv=[],faces=[];
 const normal=rotate(side?new Vector3(1,0,0):new Vector3(0,1,0));
 const tangent=rotate(new Vector3(0,0,1));
 for(let j=0;j<=n;j++)for(let i=0;i<=n;i++){
   const u=i*.015,v=j*.015;
   const local=side?new Vector3(.0492,u-.03,v-.03):new Vector3(u-.03,.0591,v-.03);
   p.push(rotate(local).add(new Vector3(...center)).toArray());uv.push([u,v]);
   if(i&&j){const k=j*(n+1)+i;faces.push([k-n-2,k-1,k],[k-n-2,k,k-n-1]);}
 }
 const m=assemblePattern({panels:[{id:'woven',p,uv,faces,material:'cotton'}],seams:[]},'swatch',PRESETS.cotton);
 m.stepSeconds=dt;
 for(const q of m.prev)q.addScaledVector(tangent,-.0008).addScaledVector(normal,side?.0006:0);
 softContacts([m],constraints,dt,null,{},null,true);
 return {m,tangent,normal};
}
function run(backend,kind){
 setVariationalDevice(backend);
 const side=kind==='side',unsupported=kind==='custom';
 const {m,tangent,normal}=sample(side),table=box(id,center,size,yaw);
 let calls=0;
 // A nearby object with a non-serializable projection must execute on CPU.
 const shape=unsupported?{id,bounds:table.bounds,project(p,q){calls++;return table.project(p,q);}}:table;
 assert.equal(!!describeCollider(shape),!unsupported);
 const snapshots=[],attempts=[];
 function step(shapes){
   const start=m.p[0].clone(),v0=start.clone().sub(m.prev[0]).dot(tangent);
   const before={...backend?.stats};
   const r=stepCloth([m],shapes,m.links,[],{dt,passes:6,gravity:9.81});
   assert.ok(r.checked&&r.unresolvedJ===0&&!r.rejected&&r.substeps===1);
   assert.equal(r.workBoundJ,0);
   const travel=m.p[0].clone().sub(start);
   const row={r,travel:travel.dot(tangent),normal:travel.dot(normal),v0,
     force:m.contactEstimate.forceN,nodes:Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]])),
     contacts:{...m.contacts},energy:shellEnergy(constraints(m),dt),tension:m.tension,
     p:m.p.flatMap(p=>p.toArray()),prev:m.prev.flatMap(p=>p.toArray()),history:[...m.relaxedStrain]};
   if(backend){
     const expectedFallback=unsupported&&shapes.length>0;
     const delta=k=>backend.stats[k]-before[k];
     assert.equal(delta('faults'),0);
     assert.equal(delta('fallbacks'),+expectedFallback,kind+' fallback');
     assert.equal(delta(backend.stats.device==='cuda'?'deviceIntervals':backend.stats.device==='metal'?'metalShellIntervals':'portableIntervals'),+!expectedFallback,kind+' native acceptance');
     attempts.push({cuda:delta('deviceIntervals'),portable:delta('portableIntervals'),metal:backend.stats.device==='metal'?delta('metalShellIntervals'):0,cpu:delta('fallbacks')});
   }
   snapshots.push(row);return row;
 }
 const hit=step([shape]);
 assert.equal(hit.contacts[id],true);assert.equal(hit.nodes[id].length,m.p.length);
 assert.ok(hit.force>0&&hit.travel>0&&hit.travel<hit.v0*Math.exp(-constraints(m).r.drag*dt));
 assert.ok(m.p.every(p=>Math.abs(table.distance(p))<1e-12));
 if(unsupported)assert.ok(calls>0);
 const release=step([]);
 assert.equal(release.force,0);assert.deepEqual(release.nodes,{});assert.deepEqual(release.contacts,{});
 if(!side)assert.ok(release.normal<0);
 return {snapshots,attempts};
}
const device=process.argv.includes('--reference')?null:await variationalDevice();
if(!process.argv.includes('--reference')){
 assert.ok(['portable','cuda','metal'].includes(process.env.TEXTILE_GPU_DEVICE));
 assert.equal(device?.stats.device,process.env.TEXTILE_GPU_DEVICE);
}
const cases=[];
for(const kind of ['top','side','custom']){
 const cpu=run(null,kind),other=device&&run(device,kind);
 const errors={};
 for(const [i,x] of cpu.snapshots.entries()){
   if(!other)continue;
   const y=other.snapshots[i];
   assert.deepEqual(y.contacts,x.contacts);assert.deepEqual(y.nodes,x.nodes);
   function compare(k,a,b,tolerance=1e-12){
     const e=Math.abs(a-b);errors[k]=Math.max(errors[k]??0,e);
     assert.ok(e<=tolerance,kind+' '+k+' '+e+' > '+tolerance);
   }
   for(const k of ['p','prev','history']){
     assert.equal(x[k].length,y[k].length);
     x[k].forEach((v,j)=>compare(k,v,y[k][j]));
   }
   for(const k of ['force','travel','normal','tension'])compare(k,x[k],y[k],1e-10);
   for(const k of Object.keys(x.energy))compare(k,x.energy[k],y.energy[k]);
   assert.deepEqual(Object.keys(x.r),Object.keys(y.r));
   for(const [k,v] of Object.entries(x.r)){
     if(typeof v==='number')compare(k,v,y.r[k]);else assert.deepEqual(v,y.r[k]);
   }
 }
 cases.push({kind,errors,dispatch:other?.attempts,control:cpu.snapshots.map(r=>({
   forceN:r.force,nodes:r.nodes[id]?.length??0,tangentialM:r.travel,normalM:r.normal,
   workBoundJ:r.r.workBoundJ,residualJ:r.r.netWorkResidualJ}))});
}
setVariationalDevice(null);
console.log(JSON.stringify({scope:'Rotated box top, swept side, friction, release and custom fallback',yaw,dt,
  mode:device?.stats.device??'JS control only',stats:device?.stats,cases}));
