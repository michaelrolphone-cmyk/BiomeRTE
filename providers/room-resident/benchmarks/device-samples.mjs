// Portable binary64 integration test. Run tests/test_device_samples.py
// to create the inherited descriptors and compile the exact native helper.
import assert from 'node:assert/strict';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
import {Vector3} from 'three';
import {materialAttachmentPoint} from '../web/textile_attachment_geometry.js';
const dt=1/240;
function sample(n){
 const panel=(id,offset)=>{
   const p=[],uv=[],faces=[];
   for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){
     const u=offset+x*.02;
     p.push([u,.4+.0002*Math.sin(45*u+0.4*y),y*.02]);uv.push([x*.02,y*.02]);
     if(x&&y){const k=y*(n+1)+x;faces.push([k-n-2,k-1,k],[k-n-2,k,k-n-1]);}
   }
   return {id,p,uv,faces,material:'cotton'};
 };
 const side=offset=>Array.from({length:n+1},(_,i)=>offset+(n+1)*i);
 const m=assemblePattern({panels:[panel('a',0),panel('b',.02*n)],
   seams:[{name:'join',a:['a',side(n)],b:['b',side(0)]}]},'sample',PRESETS.cotton);
 m.stepSeconds=dt;
 softContacts([m],constraints,dt,null,{},null,true);
 return m;
}

// Cross the permanent join. Face 10 is sampled twice at different addresses.
// The nodal weights alone cannot represent the rotating normal offsets.
function sampleBinding(m){
 const samples=[
   [10,[.2,.5,.3],[.02,-.03,.0007],.2],
   [11,[.4,.2,.4],[-.01,.04,.0005],.15],
   [24,[.5,.2,.3],[.03,.02,-.0003],.25],
   [25,[.3,.4,.3],[.05,-.02,.0006],.1],
   [10,[.6,.2,.2],[.04,-.01,.0004],.3],
 ].map(([face,weights,detail,weight])=>({f:m.faces[face].slice(),weights,detail,weight}));
 const nodes=new Map();
 for(const {f,weights,detail,weight} of samples){
   assert.ok(detail[0]&&detail[1]&&detail[2]);
   f.forEach((i,k)=>nodes.set(i,(nodes.get(i)??0)+weights[k]*weight));
 }
 assert.ok(nodes.size>4&&nodes.size<3*samples.length);
 assert.deepEqual(samples[0].f,samples.at(-1).f);
 const f=[...nodes.keys()],w=[...nodes.values()];
 const point=materialAttachmentPoint({m,f,w,samples});
 assert.ok(point.distanceTo(materialAttachmentPoint({m,f,w}))>1e-5);
 return {f,w,samples};
}
function run(backend){
 setVariationalDevice(backend);
 const m=sample(3),binding=sampleBinding(m),s=constraints(m);
 const at=()=>materialAttachmentPoint({m,...binding});
 const initial=at(),delta=new Vector3(.0001,0,-.00005);
 const target=i=>initial.clone().addScaledVector(delta,i);
 const frames=[];
 for(let j=0;j<5;j++){
   const grips=j>0&&j<4?[{id:m.id,binding,stiffnessNPerM:35,capacityN:.001,
     origin:target(j-1),goal:target(j)}]:[];
   const report=stepCloth([m],[],m.links,grips,{dt,passes:6,gravity:9.81});
   assert.ok(report.checked&&!report.rejected&&report.unresolvedJ===0,JSON.stringify(report));
   assert.equal(report.substeps,1);
   frames.push({report,energy:shellEnergy(s,dt),p:m.p.flatMap(p=>p.toArray()),
     prev:m.prev.flatMap(p=>p.toArray()),history:Array.from(m.relaxedStrain),tension:m.tension,
     point:at().toArray(),gripN:grips[0]?.forceEstimateN??0,slipM:grips[0]?.slipM??0});
 }
 assert.ok(frames.slice(1,4).every(r=>r.gripN>0&&r.slipM>0&&r.report.handleWorkJ>0));
 assert.ok(frames.some(r=>r.history.some(x=>x!==0)));
 assert.equal(frames.at(-1).report.handleWorkJ,0);
 return {frames,nodeCount:binding.f.length,samples:binding.samples.length};
}
const reference=run(null);
const summary=({frames,nodeCount,samples})=>({nodeCount,samples,acceptedSeconds:frames.length*dt,
 gripN:frames.map(f=>f.gripN),slipM:frames.map(f=>f.slipM),handleWorkJ:frames.map(f=>f.report.handleWorkJ)});
if(process.argv.includes('--reference')){
 console.log(JSON.stringify({reference:summary(reference)}));
}else{
 const dev=await variationalDevice();
 const native=process.env.TEXTILE_GPU_DEVICE;
 assert.ok(['portable','cuda'].includes(native));assert.equal(dev?.stats.device,native);
 const backend=run(dev);
 setVariationalDevice(null);
 const {stats}=dev;
 for(const key of ['faults','rollbacks','fallbacks'])assert.equal(stats[key],0,JSON.stringify(stats));
 assert.equal(stats.uploads,1);
 assert.equal(stats.linkCount,3);
 assert.equal(stats.deviceIntervals,native==='cuda'?5:0);
 assert.equal(stats.portableIntervals,native==='portable'?5:0);
 let maxError=0;
 function check(a,b,k=''){
   if(typeof a==='number'){
     const error=Math.abs(a-b);
     assert.ok(error<=1e-12,k+' differs '+a+' vs '+b);
     maxError=Math.max(maxError,error);
   }else if(a&&typeof a==='object'){
     assert.deepEqual(Object.keys(a),Object.keys(b),k);
     for(const key of Object.keys(a))check(a[key],b[key],k+'.'+key);
   }else assert.deepEqual(a,b,k);
 }
 check(reference,backend);
 console.log(JSON.stringify({scope:'Sampled grip across sewn join and release',...summary(backend),maxError,stats}));
}
