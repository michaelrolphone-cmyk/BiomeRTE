import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {Vector3} from 'three';
import {Sheet,initialSheet,collisionShapes} from '../web/room_fabric.js';
import catalog from '../web/objects.json' with {type:'json'};
import {PRESETS} from '../web/textile_presets.js';
import {constraints,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const arg=process.argv.indexOf('--case');
if(arg>=0)assert.equal(process.argv[arg+1],'0');
const source=arg>=0?new URL('./qualified-private/folded-quilt.json',import.meta.url):process.env.QUILT_SNAPSHOT;
const raw=source?readFileSync(source):null,saved=raw?JSON.parse(raw):null,dt=saved?1/45:1/240;
if(arg>=0){
 assert.equal(saved?.quilt?.dynamics?.format,'f64le-v1');
 assert.ok(Number.isSafeInteger(saved.quilt.seq)&&saved.quilt.seq>=0);
 assert.ok(saved.objects&&saved.quilt.armGeometry,'Persisted collision environment required');
}
const vectors=a=>Array.from({length:a.length/3},(_,i)=>new Vector3(...a.slice(3*i,3*i+3)).multiplyScalar(.001));
const joints={};
for(const [name,r] of Object.entries(saved?.quilt.armGeometry??{})){
 const side=name==='left'?'L':'R';
 for(const [key,id] of [['shoulder','UpperArm'],['elbow','Forearm'],['wrist','Hand']])if(r[key])joints[id+side]=r[key];
}
const shapes=collisionShapes(catalog,saved?.objects??{},joints);
function run(device,free){
 setVariationalDevice(device);
 const sheet=saved?new Sheet(vectors(saved.quilt.positions),vectors(saved.quilt.previous),PRESETS.quilt,null,saved.quilt.dynamics):new Sheet(free?initialSheet().map(p=>p.add(new Vector3(0,1,0))):initialSheet());
 const m=sheet.mesh,colliders=free?[]:shapes;sheet.prepare(colliders,null);
 softContacts([m],constraints,dt,null,{},null,true);
 const snap=[];
 for(let i=0;i<(saved?1:2);i++){
   const before={...device?.stats},p=m.p.map(v=>v.clone()),prev=m.prev.map(v=>v.clone()),q=[...m.relaxedStrain];
   const start=performance.now();let report,error,wallMs;
   try{report=sheet.step(colliders,null,undefined,{dt,gravity:9.81,preferIterations:true});}
   catch(e){wallMs=performance.now()-start;error=e.message;assert.deepEqual(m.p,p);assert.deepEqual(m.prev,prev);assert.deepEqual(m.relaxedStrain,q);}
   wallMs??=performance.now()-start;
   snap.push({report,error,wallMs,p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain],energy:shellEnergy(constraints(m),m.stepSeconds),nodes:Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]])),force:m.contactEstimate?.forceN,
     dispatch:device&&{attempts:device.stats.attempts-before.attempts,faults:device.stats.faults-before.faults,fallbacks:device.stats.fallbacks-before.fallbacks}});
 }
 return snap;
}
const backend=process.argv.includes('--reference')?null:await variationalDevice();
if(!process.argv.includes('--reference'))assert.ok(backend);
const results=[];
let folded;
for(const free of (saved?[false]:[true,false])){
const cpu=run(null,free),native=backend&&run(backend,free),errors={};
if(native)for(const [i,x] of cpu.entries()){
 const y=native[i];assert.equal(y.dispatch.faults,0,JSON.stringify(backend.stats));assert.equal(y.dispatch.fallbacks,0,JSON.stringify(backend.stats));assert.ok(y.dispatch.attempts>0);
 assert.equal(y.error,x.error);
 if(saved){
   assert.ok(x.error==='Unresolved cloth energy'||(!x.error&&x.report?.checked&&y.report?.checked),
     'Quilt control must complete an accepted step or a verified energy rejection');
   folded={wallMs:y.wallMs,referenceMs:x.wallMs,rejected:!!x.error,acceptedSeconds:x.error?0:dt,
     packetSha256:hash(raw),stateSha256:hash(new Float64Array([...y.p,...y.prev,...y.history])),
     sensorySha256:hash(JSON.stringify([y.nodes,y.force,y.energy,y.error]))};
 }
 const compare=(k,a,b,tol=1e-10)=>{const d=Math.abs(a-b);errors[k]=Math.max(errors[k]??0,d);assert.ok(d<=tol,k+' '+d)};
 for(const k of ['p','prev','history'])x[k].forEach((v,j)=>compare(k,v,y[k][j]));
 for(const k of Object.keys(x.energy))compare(k,x.energy[k],y.energy[k],1e-8);
 if(!x.error){
   for(const k of ['unresolvedJ','workBoundJ','capsuleWorkJ','substeps'])compare(k,x.report[k],y.report[k],1e-8);
   compare('force',x.force,y.force,1e-8);assert.deepEqual(y.nodes,x.nodes);
 }
}
if(free)assert.ok(cpu.some(x=>x.report?.checked&&x.report.unresolvedJ===0),'Free reference did not accept native physical time');
results.push({free,errors,control:cpu.map(x=>({error:x.error,report:x.report,energy:x.energy,force:x.force,touches:Object.fromEntries(Object.entries(x.nodes).map(([k,v])=>[k,v.length]))})),dispatch:native?.map(x=>x.dispatch)});
}
const profile=process.env.TEXTILE_GPU_PROFILE==='1'?backend?.profile():null;
setVariationalDevice(null);console.log(JSON.stringify({scope:saved?'Actual persisted folded authored reference quilt with retained room props/arm shapes':'Actual authored nonflat quilt reference, original XPBD shell and native room supports',seq:saved?.quilt.seq,shapes:shapes.length,device:backend?.stats,results,...folded,profile}));
