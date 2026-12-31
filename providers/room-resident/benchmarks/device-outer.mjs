import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {box,capsule} from '../web/room_fabric.js';
import {panel} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240;
function run(device,compact){
 setVariationalDevice(device&&(compact?device:{...device,solveOuter:null}));
 const n=4,p=[],uv=[],faces=[];
 for(let j=0;j<=n;j++)for(let i=0;i<=n;i++){
   p.push([(i-2)*.012,.5592,(j-2)*.012]);uv.push([i*.012,j*.012]);
   if(i&&j){const k=j*(n+1)+i;faces.push([k-n-2,k-1,k],[k-n-2,k,k-n-1]);}
 }
 const m=assemblePattern({panels:[{id:'cloth',p,uv,faces,material:'cotton'}],seams:[]},'outer',PRESETS.cotton);m.stepSeconds=dt;m.refinement=2;m.refinementPhase=1;
 for(const v of m.prev)v.add(new Vector3(-.0002,.0006,0));
 softContacts([m],constraints,dt,null,{},null,true);
 const support=box('support',[0,.5,0],[.10,.10,.10]),before={...device?.stats};
 const r=stepCloth([m],[support],[],[],{dt,passes:6,gravity:0,preferIterations:true});
 assert.ok(r.checked&&r.unresolvedJ===0&&r.substeps>=4,JSON.stringify(r));
 const row={r,p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain],
   energy:shellEnergy(constraints(m),m.stepSeconds),nodes:Object.fromEntries(Object.entries(m.contactNodes).map(([id,x])=>[id,[...x]])),force:m.contactEstimate.forceN};
 if(device){
   row.bytes={input:device.stats.callBytes-before.callBytes,output:device.stats.replyBytes-before.replyBytes};
   assert.equal(device.stats.faults-before.faults,0,JSON.stringify(device.stats));
   assert.equal(device.stats.fallbacks-before.fallbacks,0,JSON.stringify(device.stats));
 }
 return row;
}
const backend=process.argv.includes('--reference')?null:await variationalDevice();
const cpu=run(null,false),ordinary=backend&&run(backend,false),native=backend&&run(backend,true),errors={};
if(native){
 assert.ok(native.r.nativeOuter?.acceptedSubsteps>=4,JSON.stringify(native.r));
 assert.ok(native.nodes.support?.length>0,JSON.stringify(native.nodes));
 assert.ok(native.bytes.output<ordinary.bytes.output,JSON.stringify({ordinary:ordinary.bytes,native:native.bytes}));
 for(const r of [ordinary,native]){
   const compare=(k,a,b,tol=1e-12)=>{const d=Math.abs(a-b);errors[k]=Math.max(errors[k]??0,d);assert.ok(d<=tol,k+' '+d)};
   for(const k of ['p','prev','history'])cpu[k].forEach((v,i)=>compare(k,v,r[k][i]));
   for(const k of Object.keys(cpu.energy))compare(k,cpu.energy[k],r.energy[k]);
   compare('force',cpu.force,r.force,1e-10);assert.deepEqual(r.nodes,cpu.nodes);
   for(const k of Object.keys(cpu.r))if(typeof cpu.r[k]==='number')compare(k,cpu.r[k],r.r[k]);
 }
}
// Existing static rail convergence workload exercises genuine losing
// trials, not merely a prescribed starting temporal subdivision.
function railRun(device){
 setVariationalDevice(device);
 const dt=1/180,V=(...p)=>new Vector3(...p),m=panel({material:PRESETS.jersey,id:'rail-swatch',width:.24,length:.16,pitch:.02,center:[0,.095,0]});
 m.stepSeconds=dt;softContacts([m],constraints,dt,null,{},null,true);
 const rails=[capsule('rail',V(0,.04,-.12),V(0,.04,.12),.03)],rows=[];
 for(let i=0;i<22;i++){
   const r=stepCloth([m],rails,[],[],{dt});
   rows.push({r,p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain],energy:shellEnergy(constraints(m),m.stepSeconds),force:m.contactEstimate.forceN});
 }
 return rows;
}
const railCPU=railRun(null),railNative=backend&&railRun(backend),railError={},retried=[];
if(railNative)for(const [i,x] of railCPU.entries()){
 const y=railNative[i];
 if(y.r.nativeOuter&&y.r.nativeOuter.trials>y.r.nativeOuter.acceptedSubsteps)retried.push({i,report:y.r,proof:y.r.nativeOuter});
 const compare=(k,a,b,tol=1e-10)=>{const d=Math.abs(a-b);railError[k]=Math.max(railError[k]??0,d);assert.ok(d<=tol,k+' '+d)};
 for(const k of ['p','prev','history'])x[k].forEach((v,j)=>compare(k,v,y[k][j],1e-12));
 for(const k of Object.keys(x.energy))compare(k,x.energy[k],y.energy[k]);
 for(const k of ['substeps','retries','iterationRetries','unresolvedJ','workBoundJ'])compare(k,x.r[k],y.r[k]);
 compare('force',x.force,y.force);
}
if(backend)assert.ok(retried.length,'No genuine device outer retry accepted');
setVariationalDevice(null);console.log(JSON.stringify({scope:'Four accepted adaptive physical substeps with actual static support contact, complete native outer work and retry custody',report:cpu.r,native:native?.r,outerProof:native?.r.nativeOuter,errors,forceN:cpu.force,nodes:cpu.nodes,bytes:{ordinary:ordinary?.bytes,native:native?.bytes},device:backend?.stats,rail:{retried,errors:railError,accepted:railCPU.filter(x=>x.r.checked&&x.r.unresolvedJ===0).length}}));
