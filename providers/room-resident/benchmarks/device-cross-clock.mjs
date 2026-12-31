import assert from 'node:assert/strict';
import {panel,cut,V} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,coupleSurfaces,setVariationalDevice} from '../web/textile_physics.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/45;
function run(device,reject,reverse=false){
 setVariationalDevice(device);
 const make=(id,y,material)=>panel({id,width:.08,length:.06,center:[0,y,0],pitch:.015,material});
 const room=cut(make('source',.5,PRESETS.cotton),V(-.06,.5,0),V(.06,.5,0),V(0,1,0),.02,()=> 'child');
 const rig=[make('worn',.5003,PRESETS.jersey)];
 if(reverse){for(const m of rig)for(const v of m.p)v.y-=.0006;}
 for(const [i,m] of [...room,...rig].entries()){
   m.stepSeconds=dt/(i+1);m.contacts={};m.contactNodes={};constraints(m);
   m.worldStart=m.p.map(v=>v.clone());if(i===2)for(const v of m.worldStart)v.y+=.0004;
 }
 const rows=()=>[...room,...rig].map(m=>({p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain],contacts:m.contacts,nodes:Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]]))}));
 let commits=0,prior=JSON.stringify(rows()),before=device?.stats.nativeCrossClockCandidates??0;
 const r=coupleSurfaces(room,rig,dt,()=>{commits++;return !reject});
 assert.ok(commits>0,'Missing actual cross-clock action');
 if(reject)assert.equal(JSON.stringify(rows()),prior);
 return {r,rows:rows(),commits,candidates:(device?.stats.nativeCrossClockCandidates??0)-before};
}
const backend=await variationalDevice();assert.ok(backend);
const reports=[];
for(const [reject,reverse] of [[false,false],[true,false],[false,true]]){
 const cpu=run(null,reject,reverse),native=run(backend,reject,reverse);assert.equal(native.candidates,1,JSON.stringify(backend.stats));assert.equal(native.r.accepted,cpu.r.accepted);
 let error=0;
 for(const [i,a] of cpu.rows.entries()){
  const b=native.rows[i];assert.deepEqual(a.contacts,b.contacts);assert.deepEqual(a.nodes,b.nodes);for(const k of ['p','prev','history'])a[k].forEach((v,j)=>error=Math.max(error,Math.abs(v-b[k][j])));
 }
 assert.ok(error<=1e-12,error);
 if(!reject)for(const k of ['vertexFace','edgeEdge','uncertain','maxCorrectionM','normalImpulseNs','energyChangeJ'])assert.ok(Math.abs(cpu.r[k]-native.r[k])<=1e-12,JSON.stringify({k,cpu:cpu.r,native:native.r}));
 reports.push({reject,reverse,error,cpu:cpu.r,native:native.r,commits:native.commits});
}
setVariationalDevice(null);console.log(JSON.stringify({scope:'Actual original cross-clock contact-only exchange, no elapsed physical time, rejected writeback restores both owners',reports,stats:backend.stats}));
