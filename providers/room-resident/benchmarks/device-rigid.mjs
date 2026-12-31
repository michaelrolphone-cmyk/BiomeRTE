import assert from 'node:assert/strict';
import {Vector3,Group,Mesh,MeshBasicMaterial,BoxGeometry,CircleGeometry,Matrix4} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {authoredCollider,garmentSurface,box,describeCollider} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240,V=(...v)=>new Vector3(...v);
function fixture(kind){
 let collider,world=new Matrix4(),top;
 if(kind==='surface'){
   collider=garmentSurface(write=>{for(let x=-2;x<=2;x++)for(let z=-2;z<=2;z++)write(x*.01,.493,z*.01);});
   top=.500;
 }else{
   const pivot=new Group(),parts=new Group();pivot.add(parts);const mat=new MeshBasicMaterial();
   pivot.position.set(.1,.45,-.1);pivot.rotation.set(.08,.31,-.05);
   if(kind==='disk'){
     const disk=new Mesh(new CircleGeometry(.08,32),mat);disk.rotation.x=-Math.PI/2;parts.add(disk);top=.009;
   }else{
     const support=new Mesh(new BoxGeometry(.10,.04,.10),mat);parts.add(support);
     const lower=new Mesh(new BoxGeometry(.025,.10,.025),mat);lower.position.set(.033,-.060,.033);parts.add(lower);top=.029;
   }
   pivot.updateMatrixWorld(true);world.copy(pivot.matrixWorld);collider=authoredCollider(kind,pivot,parts);
 }
 assert.ok(describeCollider(collider));
 const p=[],uv=[],faces=[],normal=V(0,1,0).transformDirection(world);
 for(let j=0;j<=2;j++)for(let i=0;i<=2;i++){
   p.push(V((i-1)*.01,top+.00025,(j-1)*.01).applyMatrix4(world).toArray());uv.push([i*.01,j*.01]);
   if(i&&j){let k=j*3+i;faces.push([k-4,k-1,k],[k-4,k,k-3]);}
 }
 const m=assemblePattern({panels:[{id:'patch',p,uv,faces,material:'cotton'}],seams:[]},'patch',PRESETS.cotton);m.stepSeconds=dt;
 for(const v of m.prev)v.addScaledVector(normal,.00065);
 softContacts([m],constraints,dt,null,{},null,true);
 return {m,collider};
}
function run(device,kind){
 setVariationalDevice(device);
 const {m,collider}=fixture(kind),before={...device?.stats};
 const report=stepCloth([m],[collider],[],[],{dt,passes:6,gravity:0,preferIterations:true});
 const row={report,force:m.contactEstimate.forceN,nodes:Object.fromEntries(Object.entries(m.contactNodes).map(([id,n])=>[id,[...n]])),p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain],energy:shellEnergy(constraints(m),dt)};
 assert.ok(report.checked&&report.unresolvedJ===0&&row.force>0,JSON.stringify(row.report));
 if(device)row.dispatch={attempts:device.stats.attempts-before.attempts,faults:device.stats.faults-before.faults,fallbacks:device.stats.fallbacks-before.fallbacks};
 return row;
}
const backend=process.argv.includes('--reference')?null:await variationalDevice();
if(!process.argv.includes('--reference'))assert.ok(backend);
const results=[];
for(const kind of ['surface','disk','compound']){
 const cpu=run(null,kind),device=backend&&run(backend,kind),errors={};
 if(device){
   assert.equal(device.dispatch.faults,0,JSON.stringify(backend.stats));assert.equal(device.dispatch.fallbacks,0,JSON.stringify(backend.stats));assert.ok(device.dispatch.attempts>0);
   assert.deepEqual(device.nodes,cpu.nodes);
   const compare=(k,a,b,tol=1e-10)=>{const d=Math.abs(a-b);errors[k]=Math.max(errors[k]??0,d);assert.ok(d<tol,k+' '+d)};
   for(const k of ['p','prev','history'])cpu[k].forEach((v,j)=>compare(k,v,device[k][j],1e-12));
   compare('force',cpu.force,device.force);for(const k of Object.keys(cpu.energy))compare(k,cpu.energy[k],device.energy[k]);
   compare('work',cpu.report.workBoundJ,device.report.workBoundJ);
 }
 results.push({kind,errors,forceN:cpu.force,nodes:cpu.nodes,report:cpu.report,dispatch:device?.dispatch});
}
setVariationalDevice(null);console.log(JSON.stringify({scope:'Actual sampled clothing surface, transformed disk and compound furniture collision with supported native shell',device:backend?.stats,results}));
