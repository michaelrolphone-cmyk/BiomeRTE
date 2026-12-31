import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {kinematicSurfaceProjector,bindOrientedClosedSkin} from '../web/textile_kinematic_surface.js';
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
 softContacts([m],constraints,dt,null,{},null,true);return m;
}
// A tetrahedral skin patch with consistently outward closed orientation,
// moving across the physical contact margin. Its tiny tip can hit a
// cloth-face interior without any cloth vertex touching the body.
function body(y,oldY,signed,aligned=false,topology=null){
 const p=[V(.004,y,-.004),V(.001,y+.008,-.001),V(.007,y+.008,-.001),V(.004,y+.008,-.008)];
 if(aligned)for(const v of p)v.add(V(-.004,0,.004));
 const prev=p.map(v=>v.clone().add(V(0,oldY-y,0)));
 let faces=topology??[[0,1,2],[0,2,3],[0,3,1],[1,3,2]];
 if(faces.reduce((v,[a,b,c])=>v+p[a].dot(V().crossVectors(p[b],p[c])),0)<0)faces=faces.map(f=>[f[0],f[2],f[1]]);
 const m={p,prev,faces,id:'moving-native-skin',material:PRESETS.cotton,kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{}};
 return signed?bindOrientedClosedSkin(m):m;
}
function run(device,signed,aligned,subdivided=false){
 setVariationalDevice(device);const m=sample(),out=[];
 if(subdivided){m.refinement=2;m.refinementPhase=1;}
 let topology;
 for(const [y,oldY] of (aligned||subdivided?[[.5001,.5005]]:[[.5001,.5005],[.50015,.5001],[.5007,.50015]])){
   // The middle pose keeps the authored connectivity and changes only
   // positions. The last pose supplies fresh topology at the same size.
   const surface=body(y,oldY,signed,aligned,out.length===1?topology:null),before={...device?.stats};
   topology=surface.faces;
   const r=stepCloth([m],[],m.links,[],{dt,passes:6,gravity:0,preferIterations:true,physicalContact:kinematicSurfaceProjector(surface,constraints),physicalContactEachSweep:true});
   const row={r,force:m.contactEstimate.forceN,nodes:Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]])),contacts:m.contacts,p:m.p.flatMap(p=>p.toArray()),prev:m.prev.flatMap(p=>p.toArray()),history:[...m.relaxedStrain],energy:shellEnergy(constraints(m),dt)};
   if(device){
     const counter=out.length===1?'skinNumericUpdates':'skinTopologyUploads';
     assert.ok(device.stats[counter]>(before[counter]??0),'Expected '+counter+' on pose '+out.length);
     const key=device.stats.device==='cuda'?'deviceIntervals':'portableIntervals';
     row.dispatch={native:device.stats[key]-before[key],attempts:device.stats.attempts-before.attempts,fallback:device.stats.fallbacks-before.fallbacks,outer:r.nativeOuter??null,faults:device.stats.faults-before.faults};
   }
   out.push(row);
 }
 assert.ok(out[0].nodes['moving-native-skin']?.length>0&&out[0].force>0&&out[0].r.workBoundJ>0);
 return out;
}
const backend=process.argv.includes('--reference')?null:await variationalDevice();
if(!process.argv.includes('--reference'))assert.ok(backend);
const results=[];
const scenarios=[[false,false],[true,false],[true,true]].flatMap(([a,b])=>[false,true].map(signed=>[a,b,signed]));
const caseIndex=process.argv.indexOf('--case');
if(caseIndex>=0)assert.ok(Number.isInteger(+process.argv[caseIndex+1])&&scenarios[+process.argv[caseIndex+1]],'Invalid exact benchmark case');
for(const [aligned,subdivided,signed] of caseIndex>=0?[scenarios[+process.argv[caseIndex+1]]]:scenarios){
 const cpu=run(null,signed,aligned,subdivided),native=backend&&run(backend,signed,aligned,subdivided),error={};
 if(native)for(const [i,x] of cpu.entries()){
   const y=native[i];
   assert.equal(y.dispatch.faults,0,JSON.stringify(y.dispatch));assert.equal(y.dispatch.fallback,0,JSON.stringify(y.dispatch));
   assert.deepEqual(y.nodes,x.nodes);assert.deepEqual(y.contacts,x.contacts);
   const compare=(k,a,b,tol=1e-12)=>{const e=Math.abs(a-b);error[k]=Math.max(error[k]??0,e);assert.ok(e<=tol,signed+' '+k+' '+e)};
   for(const k of ['p','prev','history'])x[k].forEach((v,j)=>compare(k,v,y[k][j]));
   compare('force',x.force,y.force,1e-10);
   for(const k of ['workBoundJ','capsuleWorkJ','unresolvedJ','substeps'])compare(k,x.r[k],y.r[k]);
   for(const k of Object.keys(x.energy))compare(k,x.energy[k],y.energy[k]);
 }
 if(native&&subdivided)assert.ok(native[0].r.nativeOuter?.acceptedSubsteps>=4,"Moving triangle subinterval tree not certified");
 results.push({signed,aligned,subdivided,error,dispatch:native?.map(x=>x.dispatch),control:cpu.map(x=>({work:x.r.workBoundJ,force:x.force,nodes:x.nodes,substeps:x.r.substeps,unresolvedJ:x.r.unresolvedJ}))});
}
setVariationalDevice(null);console.log(JSON.stringify({scope:'Actual bidirectional moving skin contact, signed closed body and unsigned equivalent, through stepCloth',device:backend?.stats,results}));
