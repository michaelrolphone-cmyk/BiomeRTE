import assert from 'node:assert/strict';
import {BoxGeometry,Mesh,Vector3} from 'three';
import {garmentBarrier} from '../web/garments.js';
import {skinObstacle} from '../web/wardrobe_textiles.js';
import {PRESETS} from '../web/textile_presets.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240,V=(...v)=>new Vector3(...v);
function run(device,scenario){
 setVariationalDevice(device);
 const box=new BoxGeometry(.09,.09,.09,10,10,10),n=box.attributes.position.count;
 const body={o:new Mesh(box),k:'Arms'},B=new Float32Array(n*12);
 const barrier=garmentBarrier({fabric:{base:[[body,n]],B},list:[body],contact15:{}});
 function pose(z){
   for(let i=0;i<n;i++){B[12*i]=box.attributes.position.getX(i)/.0024;B[12*i+1]=(box.attributes.position.getY(i)+.5)/.0024;B[12*i+2]=(box.attributes.position.getZ(i)+z)/.0024;}
   barrier.prepare();
 }
 pose(scenario.old);pose(scenario.now);
 const skin=skinObstacle(barrier),tally={trial:0,external:0,acceptedTrial:0};
 if(!device){for(const [key,metric] of [['projectTrial','trial'],['project','external']]){const fn=skin[key];skin[key]=(...args)=>{const hit=fn(...args);if(hit)tally[metric]++;return hit;};}}
 const p=[],uv=[],faces=[],side=3;
 for(let y=0;y<=side;y++)for(let x=0;x<=side;x++){
   p.push([(x-1.5)*.012,.5+(y-1.5)*.012,scenario.z]);uv.push([x*.012,y*.012]);
   if(x&&y){const i=y*(side+1)+x;faces.push([i-side-2,i-1,i],[i-side-2,i,i-side-1]);}
 }
 const m=assemblePattern({panels:[{id:'swatch',p,uv,faces,material:'cotton'}],seams:[]},'swatch',PRESETS.cotton);m.stepSeconds=dt;
 for(const v of m.prev)v.z+=scenario.velocity;
 if(scenario.deform){m.p[5].z-=scenario.deform;m.prev[5].z-=scenario.deform;}
 if(!device){
   const shell=constraints(m);let callback;
   Object.defineProperty(shell,"acceptTrial",{configurable:true,get(){return callback;},set(fn){callback=()=>{fn();tally.acceptedTrial+=shell.trialNormals?.get("resident")?.size??0;};}});
 }
 softContacts([m],constraints,dt,null,{},null,true);
 const prior={...device?.stats};let r,error;
 try{r=stepCloth([m],[skin],[],[],{dt,passes:6,gravity:0,preferIterations:true});if(scenario.repeat)r=stepCloth([m],[skin],[],[],{dt,passes:6,gravity:0,preferIterations:true});}catch(e){error=e.message;}
 const row={r,error,tally,force:m.contactEstimate?.forceN??0,nodes:Object.fromEntries(Object.entries(m.contactNodes??{}).map(([k,v])=>[k,[...v]])),p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain]};
 if(device)row.dispatch={attempts:device.stats.attempts-prior.attempts,outer:(device.stats.nativeOuterProposals??0)-(prior.nativeOuterProposals??0),fallback:device.stats.fallbacks-prior.fallbacks,fault:device.stats.faults-prior.faults,uploads:(device.stats.occupancyUploads??0)-(prior.occupancyUploads??0),reuse:(device.stats.occupancyReuses??0)-(prior.occupancyReuses??0)};
 return row;
}
const scenarios=[{old:0,now:0,z:.054,velocity:.0016},{old:0,now:0,z:.055,velocity:.003},{old:-.0003,now:0,z:.054,velocity:.0016},{old:0,now:.0003,z:.0543,velocity:.0016},{old:0,now:0,z:.054,velocity:0,deform:.003},{old:0,now:.0003,z:.055,velocity:0,deform:.003},{old:0,now:0,z:.055,velocity:.003,repeat:true}];
const backend=process.argv.includes('--reference')?null:await variationalDevice(),results=[];
for(const scenario of scenarios){
 const cpu=run(null,scenario),device=backend&&run(backend,scenario);let error=0;
 if(device){assert.equal(device.error,cpu.error,JSON.stringify({scenario,cpu:cpu.error,device:device.error}));assert.deepEqual(device.nodes,cpu.nodes);assert.equal(device.dispatch.fallback,0);assert.equal(device.dispatch.fault,0);for(const k of ['p','prev','history'])cpu[k].forEach((v,i)=>error=Math.max(error,Math.abs(v-device[k][i])));assert.ok(error<=1e-12,error);assert.ok(Math.abs(cpu.force-device.force)<=1e-10);if(cpu.r)for(const k of ['substeps','workBoundJ','unresolvedJ'])assert.ok(Math.abs(cpu.r[k]-device.r[k])<=1e-12);}
 results.push({scenario,cpu:{r:cpu.r,error:cpu.error,tally:cpu.tally,force:cpu.force,nodes:cpu.nodes},dispatch:device?.dispatch,error});
}
setVariationalDevice(null);console.log(JSON.stringify({scope:'Actual original sampled arm occupancy grid, trial/external projection',results,stats:backend?.stats}));
