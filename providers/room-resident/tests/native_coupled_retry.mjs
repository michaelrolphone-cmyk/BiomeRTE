// Two layers from device-coupled, deliberately initialized with one
// sweep so that spatial continuation and temporal rollback both run.
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {capsule} from '../web/room_fabric.js';
import {kinematicSurfaceProjector,bindOrientedClosedSkin} from '../web/textile_kinematic_surface.js';
import {variationalDevice} from '../textile_gpu.mjs';

const dt=1/240,V=(...args)=>new Vector3(...args);
function layer(id,y,shift,material){
 const p=[],uv=[],faces=[];
 for(let j=0;j<3;j++)for(let i=0;i<3;i++){
   p.push([(i-1)*.015+shift,y,(j-1)*.015]);uv.push([i*.015,j*.015]);
   if(i&&j){const k=j*3+i;faces.push([k-4,k-1,k],[k-4,k,k-3]);}
 }
 const m=assemblePattern({panels:[{id,p,uv,faces,material}],seams:[]},id,PRESETS[material]);
 m.stepSeconds=dt;return m;
}
function skin(){
 const p=[V(-.006,.4999,.006),V(-.009,.492,.009),V(-.003,.492,.009),V(-.006,.492,.002)];
 const prev=p.map(v=>v.clone().add(V(0,-.0003,0)));
 let faces=[[0,1,2],[0,2,3],[0,3,1],[1,3,2]];
 if(faces.reduce((v,[a,b,c])=>v+p[a].dot(V().crossVectors(p[b],p[c])),0)<0)faces=faces.map(([i,j,k])=>[i,k,j]);
 return bindOrientedClosedSkin({p,prev,faces,id:'skin',material:PRESETS.cotton,
   kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{}});
}
const backend=await variationalDevice(),cases=[];
assert.ok(backend);setVariationalDevice(backend);
for(const dy of [0,.000002,.00001,.00002,.00004,.00005,.0001])for(const slack of [.0039,.0041]){
 const a=layer('lower',.5,0,'cotton'),b=layer('upper',.5007,.004,'jersey'),meshes=[a,b];
 softContacts(meshes,constraints,dt,null,{},null,true);
 for(const p of b.prev)p.y+=dy;
 const seam={a:{id:a.id,binding:{f:[0],w:[1]}},b:{id:b.id,binding:{f:[0],w:[1]}},
   slack,stiffnessNPerM:80,boundaryJoin:true};
 const grip={id:b.id,binding:{f:[4],w:[1]},origin:b.p[4].clone(),
   goal:b.p[4].clone().add(V(.00001,0,0)),capacityN:.001,stiffnessNPerM:3000};
 const hand=capsule('handR',V(.01,.5039,.005),V(.015,.5039,.005),.003,V(.01,.5042,.005),V(.015,.5042,.005));
 const before={...backend.stats};
 const report=stepCloth(meshes,[hand],[seam],[grip],{dt,passes:1,gravity:0,preferIterations:true,strictLocalWork:process.env.STRICT_LOCAL_WORK==='1',
   physicalContact:kinematicSurfaceProjector(skin(),constraints),physicalContactEachSweep:true});
 const delta=k=>(backend.stats[k]??0)-(before[k]??0);
 assert.ok(report.checked&&delta('coupledOuterProposals')===1);
 assert.equal(delta('faults')+delta('fallbacks'),0);
 const state=meshes.map(m=>({p:m.p.map(v=>v.toArray()),prev:m.prev.map(v=>v.toArray()),
   q:m.relaxedStrain,dt:m.stepSeconds,nodes:Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]]),
   force:m.contactEstimate.forceN,contacts:m.contacts}));
 cases.push({dy,slack,report,state,links:[seam.forceEstimateN,seam.strain,grip.forceEstimateN,grip.slipM],
   trials:delta('attempts'),sweeps:delta('nativeOuterSweeps')});
}
setVariationalDevice(null);
console.log(JSON.stringify(cases));
