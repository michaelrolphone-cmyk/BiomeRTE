// CPU and explicitly identified inherited-FD backend. No asset files.
import assert from 'node:assert/strict';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
const device=await variationalDevice();
assert.ok(device,'Expected a supervised variational device');
const dt=1/240;
function sample(n,floor=false){
 const p=[],uv=[],faces=[];
 for(let j=0;j<=n;j++)for(let i=0;i<=n;i++){
   const x=i*.02,z=j*.02;
   p.push([x,floor ? .5*PRESETS.cotton.thickness:.4+Math.sin(45*x)*.0002,z]);
   uv.push([x,z]);
 }
 for(let j=0;j<n;j++)for(let i=0;i<n;i++){
   const a=j*(n+1)+i,b=a+1,c=a+n+1;
   faces.push([a,b,c],[b,c+1,c]);
 }
 const m=assemblePattern({panels:[{id:'cloth',p,uv,faces,material:'cotton'}],seams:[]},'sample',PRESETS.cotton);
 m.stepSeconds=dt;
 if(floor)for(const q of m.prev)q.x-=.0004;
 softContacts([m],constraints,dt,null,{},null,true);
 return m;
}
function run(m,backend,load){
 setVariationalDevice(backend);
 const s=constraints(m),frames=[],profile={},initial=m.p[0].clone();
 const before=process.cpuUsage();
 for(let j=0;j<5;j++){
   const grips=load&&j>0&&j<4?[{id:m.id,binding:{f:[0],w:[1]},capacityN:.002,stiffnessNPerM:35,
     goal:initial.clone().setX(j*.0001),origin:initial.clone().setX((j-1)*.0001)}]:[];
   const start=performance.now();
   const report=stepCloth([m],[],[],grips,{dt,passes:6,gravity:9.81,profile});
   const wall=performance.now()-start;
   assert.ok(report.checked&&!report.rejected&&report.unresolvedJ===0);
   frames.push({wall,profile:{...profile},report,energy:shellEnergy(s,dt),p:m.p.flatMap(p=>p.toArray()),
     prev:m.prev.flatMap(p=>p.toArray()),history:Array.from(m.relaxedStrain??[]),tension:m.tension,
     force:m.contactEstimate.forceN,grip:grips[0]?.forceEstimateN??0,slip:grips[0]?.slipM??0,
     floor:Array.from(m.contactNodes.floor??[])});
 }
 return {frames,cpuUs:process.cpuUsage(before)};
}
const cases=[];
const size=Number(process.argv[2]??12);
assert.ok(Number.isSafeInteger(size)&&size>=2);
for(const [n,floor,load] of [[size,false,true],[size,true,false]]){
 const a=sample(n,floor),b=sample(n,floor),cpu=run(a,null,load),gpu=run(b,device,load);
 const max={};
 function close(key,x,y,eps){
   const error=Math.abs(x-y);max[key]=Math.max(max[key]??0,error);
   assert.ok(error<=eps,key+' error '+error+' > '+eps);
 }
 for(const [i,x] of cpu.frames.entries()){
   const y=gpu.frames[i];assert.deepEqual(y.floor,x.floor);
   for(const k of ['p','prev','history']){
     assert.equal(y[k].length,x[k].length);x[k].forEach((v,j)=>close(k,v,y[k][j],1e-12));
   }
   for(const k of Object.keys(x.energy))close(k,x.energy[k],y.energy[k],1e-10);
   for(const k of ['grip','slip','force','tension'])close(k,x[k],y[k],1e-10);
   for(const k of Object.keys(x.report)){
     if(typeof x.report[k]==='number')close(k,x.report[k],y.report[k],1e-12);
     else assert.deepEqual(x.report[k],y.report[k]);
   }
 }
 assert.ok(floor?cpu.frames.some(r=>r.force>0):cpu.frames.some(r=>r.grip>0&&r.slip>0));
 const summarize=({frames,cpuUs})=>{
   const wallMs=frames.map(x=>x.wall);
   const profile=Object.fromEntries(Object.keys(frames[0].profile).map(k=>[k,frames.reduce((a,r)=>a+r.profile[k],0)]));
   return {wallMs,cpuUs,profile,acceptedPerSecond:dt*frames.length*1000/wallMs.reduce((a,b)=>a+b),
     gripN:frames.map(x=>x.grip),supportN:frames.map(x=>x.force),slipM:frames.map(x=>x.slip),
     workJ:frames.map(x=>x.report.workBoundJ),substeps:frames.map(x=>x.report.substeps)};
 };
 cases.push({faces:a.faces.length,floor,load,acceptedSeconds:dt*5,max,cpu:summarize(cpu),backend:summarize(gpu)});
}
const {stats}=device;
assert.equal(stats.faults,0,JSON.stringify(stats));assert.equal(stats.fallbacks,0,JSON.stringify(stats));
assert.equal(stats.deviceIntervals+stats.portableIntervals,10);
assert.equal(stats.uploads,2);assert.equal(stats.linkCount,3);
console.log(JSON.stringify({scope:'Neutral sewn intervals with bounded grip, release and sliding support',stats,cases}));
