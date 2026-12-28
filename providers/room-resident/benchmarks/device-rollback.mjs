// Portable binary64 integration test. Run tests/test_device_rollback.py
// to create the inherited descriptors and compile the exact native helper.
import assert from 'node:assert/strict';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts,exportContactOrder,importContactOrder} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
import {Vector3} from 'three';
const dt=1/240;
function sample(n){
 const panel=(id,offset)=>{
   const p=[],uv=[],faces=[];
   for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){
     p.push([offset+x*.02, .4, y*.02]);uv.push([x*.02,y*.02]);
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
const dev=await variationalDevice();
const native=process.env.TEXTILE_GPU_DEVICE;
assert.ok(['portable','cuda'].includes(native));assert.equal(dev?.stats.device,native);
const counter=native==='cuda'?'deviceIntervals':'portableIntervals';
function state(m){
 const shell=constraints(m);
 return {p:m.p.map(p=>p.toArray()),prev:m.prev.map(p=>p.toArray()),step:m.stepSeconds,
   history:m.relaxedStrain.slice(),q:shell.tris.map(t=>t.q.slice()),energy:shellEnergy(shell,m.stepSeconds),
   inv:[...shell.inv],order:exportContactOrder(m),contacts:structuredClone(m.contacts),nodes:structuredClone(m.contactNodes),force:m.contactEstimate.forceN,
   tension:m.tension,phase:m.refinementPhase,depth:m.refinement};
}
function run(backend){
 setVariationalDevice(backend);
 const m=sample(3);
 const step=(grips=[],observe=false)=>stepCloth([m],[],m.links,grips,{dt,passes:6,gravity:9.81,
    captureMaterialSubsteps:observe?new Set([m.id]):undefined,
    validateEndpoint(report){
      // Same strict work test as the resident's worn garment.
      if(!report.checked||report.unresolvedJ>0)
        throw Object.assign(new RangeError('Unqualified physical interval'),{detail:report});
    }});
 const grip=dx=>({id:m.id,binding:{f:[0],w:[1]},stiffnessNPerM:3000,capacityN:1,
   origin:m.p[0].clone(),goal:m.p[0].clone().add(new Vector3(dx,0,0))});
 const initial=step(),start=state(m),failures=[];
 // A complete native proposal is discarded once, independently of
 // how many internal trial steps it rejected. Repeat the same grips
 // with a substep observer to also test individual checkpoint rewinds.
 for(const observe of [false,true])for(let i=0;i<2;i++){
   if(backend)setVariationalDevice(observe&&!i?{...backend,solveOuter:null}:backend);
   const h=grip(.008);
   const before=backend?.stats.rollbacks;
   assert.throws(()=>step([h],observe),e=>{
     if(e.message!=='Unqualified physical interval'||!(e.detail?.unresolvedJ>0))return false;
     if(backend&&!observe){
       const proof=e.detail.nativeOuter;
       assert.equal(proof?.acceptedSubsteps,e.detail.substeps);
       assert.ok(proof.trials>proof.acceptedSubsteps);
     }
     failures.push(e.detail);return true;
   });
   if(backend){
     assert.equal(backend.stats[counter],1);
     if(!observe)assert.equal(backend.stats.rollbacks-before,1);
     else assert.ok(backend.stats.rollbacks-before>1);
   }
   assert.deepEqual(state(m),start,'rejected solve changed the accepted physical state');
   assert.equal(h.forceEstimateN,undefined);assert.equal(h.slipM,undefined);
 }
 if(backend)assert.ok(failures[1].nativeOuter,'rejected replay must use the native outer path');
 const release=step(),released=state(m);
 if(backend){
   const {uploads,attempts,rollbacks,fallbacks}=backend.stats;
   assert.equal(uploads,1);assert.equal(backend.stats[counter],2);
   assert.ok(attempts>4&&rollbacks>2&&backend.stats.deviceOuterRestores>0,'rejected subtree did not exercise device-resident outer rewinds');
   assert.equal(fallbacks,0,'supported retries must stay in native solver');
 }
 // Keep the same shell and input geometry while replacing mass or
 // traversal order as the checkpoint installer does.
 const s=constraints(m);s.inv=s.inv.map(v=>v*.5);
 const h=grip(.0001);
 const loaded=step([h]),measured=state(m);
 if(backend)assert.ok(loaded.nativeOuter&&loaded.handleWorkJ>0,"Driven grip not certified natively");
 const order=exportContactOrder(m);
 order.triangles.reverse();order.edges.reverse();
 importContactOrder(m,constraints,order);
 const final=step();
 return {initial,start,failures,release,released,loaded,measured,forceN:h.forceEstimateN,slipM:h.slipM,final,end:state(m)};
}
const cpu=run(null),portable=run(dev);
setVariationalDevice(null);
function check(a,b,k=''){
 if(typeof a==='number'){
   assert.ok(Math.abs(a-b)<=1e-12,k+' differs '+a+' vs '+b);
 }else if(a instanceof Set){assert.deepEqual(a,b,k);
 }else if(a&&typeof a==='object'){
   assert.deepEqual(Object.keys(a),Object.keys(b),k);
   for(const key of Object.keys(a))check(a[key],b[key],k+'.'+key);
 }else assert.deepEqual(a,b,k);
}
check(cpu,portable);
const {stats}=dev;
assert.equal(stats.faults,0);assert.equal(stats[native==='cuda'?'portableIntervals':'deviceIntervals'],0);
assert.equal(stats.uploads,3);assert.equal(stats[counter],4);
console.log(JSON.stringify({scope:'two rejected stiff grips repeated with observed substeps, release, changed inverse mass and ordered contact restore',
  unresolvedJ:portable.failures.map(e=>e.unresolvedJ),acceptedSeconds:4*dt,drivenProof:portable.loaded.nativeOuter,drivenWorkJ:portable.loaded.handleWorkJ,forceN:portable.forceN,slipM:portable.slipM,stats}));
