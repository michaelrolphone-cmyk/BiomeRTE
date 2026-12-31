// Strict measured-work reference case from the existing device-outer rail test.
// Separate experimental strategy; no physical tolerance relaxation.
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {capsule} from '../web/room_fabric.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts,projectCapsules} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
const backend=await variationalDevice();assert.ok(backend);setVariationalDevice(backend);
const dt=1/180,V=(...p)=>new Vector3(...p),p=[],uv=[],faces=[];
const nx=12,nz=8;
for(let j=0;j<=nz;j++)for(let i=0;i<=nx;i++){
 p.push([(i-nx/2)*.02,.095,(j-nz/2)*.02]);uv.push([i*.02,j*.02]);
 if(i&&j){const k=j*(nx+1)+i;faces.push([k-nx-2,k-1,k],[k-nx-2,k,k-nx-1]);}
}
const m=assemblePattern({panels:[{id:'cloth',p,uv,faces,material:'jersey'}],seams:[]},'rail-swatch',PRESETS.jersey);
m.stepSeconds=dt;
// Controlled high closing-speed regression witness, same material and rail.
if(process.argv.includes("--impact"))for(const v of m.prev)v.y+=.03;
softContacts([m],constraints,dt,null,{},null,true);
const rails=[capsule('rail',V(0,.04,-.12),V(0,.04,.12),.03)],rows=[];
for(let i=0;i<22;i++){
 const parent=m.p.map(v=>v.toArray()),previous=m.prev.map(v=>v.toArray()),history=[...m.relaxedStrain];
 try{
  let clearance;
  const r=stepCloth([m],rails,[],[],{dt,strictLocalWork:true,validateEndpoint(){
   const witnesses=[...projectCapsules(m,rails,constraints(m).inv,dt,null,true,true).witnesses,...softContacts([m],constraints,dt,null,{},null,true).witnesses];
   clearance={count:witnesses.filter(w=>w.depth>0).length,maxDepthM:witnesses.reduce((v,w)=>Math.max(v,w.depth),0)};
   if(clearance.count>0)throw RangeError('Independent reference clearance rejected');
  }});
  assert.ok(r.checked&&r.unresolvedJ===0);
  // Work and independent contact clearance must both hold.
  rows.push({i,accepted:true,substeps:r.substeps,gain:r.netWorkResidualJ,unresolved:r.unresolvedJ,clearance,energy:shellEnergy(constraints(m),m.stepSeconds),force:m.contactEstimate.forceN});
 }catch(e){
  assert.deepEqual(m.p.map(v=>v.toArray()),parent);assert.deepEqual(m.prev.map(v=>v.toArray()),previous);assert.deepEqual([...m.relaxedStrain],history);
  rows.push({i,accepted:false,reason:e.message,detail:e.detail});break;
 }
}
if(!process.argv.includes("--impact"))assert.ok(rows.some(r=>r.accepted),"No accepted neutral reference interval");
setVariationalDevice(null);
console.log(JSON.stringify({scope:'Existing strict reference rail, accepted signed work or exact rollback',rows,stats:backend.stats}));
