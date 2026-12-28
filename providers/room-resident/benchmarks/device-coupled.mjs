import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {box,capsule} from '../web/room_fabric.js';
import {kinematicSurfaceProjector,bindOrientedClosedSkin} from '../web/textile_kinematic_surface.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240,V=(...v)=>new Vector3(...v);
function sample(id,y,shift,material){
 const n=2,p=[],uv=[],faces=[];
 for(let j=0;j<=n;j++)for(let i=0;i<=n;i++){
   p.push([(i-1)*.015+shift,y,(j-1)*.015]);uv.push([i*.015,j*.015]);
   if(i&&j){const k=j*(n+1)+i;faces.push([k-n-2,k-1,k],[k-n-2,k,k-n-1]);}
 }
 const m=assemblePattern({panels:[{id,p,uv,faces,material}],seams:[]},id,PRESETS[material]);m.stepSeconds=dt;return m;
}
function movingSkin(dyadic=false){
 const p=[V(-.006,.4999,.006),V(-.009,.492,.009),V(-.003,.492,.009),V(-.006,.492,.002)];
 if(dyadic)for(const v of p)for(const axis of ["x","y","z"])v[axis]=Math.round(v[axis]*16384)/16384;
 const prev=p.map(v=>v.clone().add(V(0,dyadic?-5/16384:-.0003,0)));
 let faces=[[0,1,2],[0,2,3],[0,3,1],[1,3,2]];
 if(faces.reduce((v,[a,b,c])=>v+p[a].dot(V().crossVectors(p[b],p[c])),0)<0)faces=faces.map(f=>[f[0],f[2],f[1]]);
 return bindOrientedClosedSkin({p,prev,faces,id:'skin',material:PRESETS.cotton,kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{}});
}
function run(device,loaded,subdivided=false,dyadic=false){
 setVariationalDevice(device);const a=sample('lower',.5,0,'cotton'),b=sample('upper',.5007,.004,'jersey');
 const meshes=[a,b];if(subdivided)for(const m of meshes){m.refinement=2;m.refinementPhase=1;}softContacts(meshes,constraints,dt,null,{},null,true);
 for(const p of b.prev)p.y+=.0004;
 // An actual boundary seam and independent material grip, with physical
 // endpoint bindings to both different articles.
 const seam={a:{id:a.id,binding:{f:[0],w:[1]}},b:{id:b.id,binding:{f:[0],w:[1]}},slack:.0039,stiffnessNPerM:80,boundaryJoin:true};
 const snaps=[];
 for(let i=0;i<(loaded?1:2);i++){
   const h=i===0?{id:b.id,binding:{f:[4],w:[1]},origin:b.p[4].clone(),goal:b.p[4].clone().add(V(.00001,0,0)),capacityN:.001,stiffnessNPerM:3000}:null;
   const before={...device?.stats};
   const shapes=loaded?[capsule('handR',V(.01,.5039,.005),V(.015,.5039,.005),.003,V(.01,.5042,.005),V(.015,.5042,.005))]:[];
   const body=loaded?kinematicSurfaceProjector(movingSkin(dyadic),constraints):undefined;
   const r=stepCloth(meshes,shapes,[seam],h?[h]:[],{dt,passes:6,gravity:0,preferIterations:true,physicalContact:body,physicalContactEachSweep:true});
   const row={r,seam:{force:seam.forceEstimateN,strain:seam.strain},grip:h&&{force:h.forceEstimateN,slip:h.slipM},articles:meshes.map(m=>({p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain],energy:shellEnergy(constraints(m),dt),nodes:Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]])),contacts:m.contacts,force:m.contactEstimate.forceN}))};
   if(device)row.dispatch={outer:(device.stats.coupledOuterProposals??0)-(before.coupledOuterProposals??0),attempts:device.stats.attempts-before.attempts,fallbacks:device.stats.fallbacks-before.fallbacks,faults:device.stats.faults-before.faults};
   snaps.push(row);
 }
 return snaps;
}
const backend=process.argv.includes('--reference')?null:await variationalDevice();
if(!process.argv.includes('--reference'))assert.ok(backend);
const results=[];
for(const [loaded,subdivided,dyadic] of [[false,false,false],[true,false,false],[true,true,false],[true,true,true]]){
const cpu=run(null,loaded,subdivided,dyadic),native=backend&&run(backend,loaded,subdivided,dyadic),errors={};
if(native)for(const [i,x] of cpu.entries()){
 const y=native[i];
 assert.equal(y.dispatch.faults,0,JSON.stringify({...y.dispatch,error:backend.stats.lastError}));
 assert.equal(y.dispatch.fallbacks,0,JSON.stringify(y.dispatch));assert.ok(y.dispatch.attempts>0);
 const compare=(k,a,b,tol=1e-12)=>{const e=Math.abs(a-b);errors[k]=Math.max(errors[k]??0,e);assert.ok(e<=tol,k+' '+e)};
 for(const [j,a] of x.articles.entries()){
   const b=y.articles[j];assert.deepEqual(b.nodes,a.nodes);assert.deepEqual(b.contacts,a.contacts);
   for(const k of ['p','prev','history'])a[k].forEach((v,p)=>compare(k,v,b[k][p]));
   compare('force',a.force,b.force,1e-10);for(const k of Object.keys(a.energy))compare(k,a.energy[k],b.energy[k]);
 }
 for(const k of ['workBoundJ','capsuleWorkJ','unresolvedJ','substeps'])compare(k,x.r[k],y.r[k]);
 for(const k of ['force','strain'])compare('seam'+k,x.seam[k],y.seam[k],1e-10);
 if(x.grip)for(const k of ['force','slip'])compare('grip'+k,x.grip[k],y.grip[k],1e-10);
}
if(!subdivided)assert.ok(cpu[0].seam.force>0,'actual loaded seam required');
assert.ok(cpu[0].articles[0].nodes.upper?.length||cpu[0].articles[1].nodes.lower?.length,JSON.stringify(cpu[0]));
if(loaded)assert.ok(cpu[0].articles.some(a=>a.nodes.skin?.length)&&cpu[0].articles.some(a=>a.nodes.handR?.length),'Combined physical skin and hand contact not established');
 if(native&&cpu[0].r.unresolvedJ===0&&(!subdivided||dyadic))assert.equal(native[0].dispatch.outer,1,JSON.stringify({loaded,subdivided,cpu:cpu[0].r,native:native[0].r,dispatch:native[0].dispatch,stats:backend.stats}));
 if(subdivided)assert.ok(cpu[0].r.substeps>=4);
 if(native&&subdivided&&!dyadic)assert.ok(backend.stats.nativeOuterOrderingFallbacks>0,"Ambiguous original ordering was not diagnosed");
 results.push({loaded,subdivided,dyadic,errors,control:cpu.map(x=>({r:x.r,seam:x.seam,grip:x.grip,articles:x.articles.map(a=>({nodes:a.nodes,force:a.force,energy:a.energy}))})),dispatch:native?.map(x=>x.dispatch)});
}
// Two initially disjoint components receive a real rigid support
// projection. The solver must merge and replay the whole interval if
// the actual correction reaches the neighboring component.
function partitionRun(device){
 setVariationalDevice(device);
 const a=sample('low',.5,0,'cotton'),b=sample('high',.5+(PRESETS.cotton.thickness+PRESETS.jersey.thickness)*.5+.000015,0,'jersey');
 const m=[a,b];for(const x of m)softContacts([x],constraints,dt,null,{},null,true);
 const support=capsule('hand-actuator',V(0,.49680,0),V(0,.49680,0),.003,V(0,.49660,0),V(0,.49660,0));
 let r,error;
 try{r=stepCloth(m,[support],[],[],{dt,passes:6,gravity:0,preferIterations:true});}
 catch(e){error=e.message;}
 return {r,error,state:m.map(x=>({p:x.p.flatMap(v=>v.toArray()),prev:x.prev.flatMap(v=>v.toArray()),history:[...x.relaxedStrain]}))};
}
const partitionCPU=partitionRun(null),partitionDevice=backend&&partitionRun(backend);
if(partitionDevice){
 assert.equal(partitionDevice.error,partitionCPU.error);
 if(partitionCPU.r)assert.equal(partitionDevice.r.merges,partitionCPU.r.merges);
 for(const [i,x] of partitionCPU.state.entries())for(const k of ['p','prev','history'])assert.ok(x[k].every((v,j)=>Math.abs(v-partitionDevice.state[i][k][j])<1e-12));
}
assert.equal(partitionCPU.r?.merges,1,JSON.stringify(partitionCPU.r??partitionCPU.error));
setVariationalDevice(null);
console.log(JSON.stringify({scope:'Two real separate constitutive articles with coupled CCD, loaded seam, bounded grip, signed skin and actual moving hand capsule',device:backend?.stats,results,partition:{cpu:partitionCPU.r??partitionCPU.error,native:partitionDevice?.r??partitionDevice?.error}}));
