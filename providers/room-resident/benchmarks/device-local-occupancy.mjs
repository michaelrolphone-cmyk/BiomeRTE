import assert from 'node:assert/strict';
import {BoxGeometry,Mesh,Vector3} from 'three';
import {garmentBarrier} from '../web/garments.js';
import {skinObstacle} from '../web/wardrobe_textiles.js';
import {PRESETS} from '../web/textile_presets.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {LocalPhysicalDriver} from '../web/textile_local_trial.js';
import {constraints,stepClothAsync,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240,V=(...v)=>new Vector3(...v);
async function run(device,scenario){
 setVariationalDevice(null);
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
 const events=[];let r,error;
 const driver=new LocalPhysicalDriver(q=>fetch(process.env.LOCAL_PHYSICAL_FIXTURE,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer neutral-local-fixture'},body:JSON.stringify(q)}).then(r=>r.json()),e=>events.push(e));
 const localPhysicalCandidate=(...args)=>driver.propose(...args,{roomRevision:'neutral-room',physicalEpoch:'neutral-epoch',actionId:'actual-neutral-step'});
 const opts={dt,passes:6,gravity:0,preferIterations:true};
 if(device){
  await assert.rejects(()=>stepClothAsync([m],[skin],[],[],{...opts,localPhysicalCandidate,validateEndpoint(){throw RangeError('actual renderer endpoint rejected');}}),/actual renderer endpoint rejected/);
  r=await stepClothAsync([m],[skin],[],[],{...opts,localPhysicalCandidate,validateEndpoint(report){assert.ok(report.checked);}});
  assert.ok(events.some(x=>x.mode==='local-device'),JSON.stringify(events));
  driver.invalidate();
 }else r=stepCloth([m],[skin],[],[],opts);
 const row={r,error,tally,force:m.contactEstimate?.forceN??0,nodes:Object.fromEntries(Object.entries(m.contactNodes??{}).map(([k,v])=>[k,[...v]])),p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...m.relaxedStrain]};
 row.events=events;
 return row;
}
const scenarios=[{old:0,now:0,z:.054,velocity:.0016},{old:0,now:0,z:.055,velocity:.003},{old:-.0003,now:0,z:.054,velocity:.0016},{old:0,now:.0003,z:.0543,velocity:.0016},{old:0,now:0,z:.054,velocity:0,deform:.003},{old:0,now:.0003,z:.055,velocity:0,deform:.003},{old:0,now:0,z:.055,velocity:.003,repeat:true}];
const scenario=scenarios[2],cpu=await run(false,scenario),device=await run(true,scenario);
assert.deepEqual(cpu.nodes,device.nodes);
let error=0;for(const k of ['p','prev','history'])cpu[k].forEach((v,i)=>error=Math.max(error,Math.abs(v-device[k][i])));
assert.ok(error<=1e-12,error);
assert.ok(Math.abs(cpu.force-device.force)<=1e-10);
console.log(JSON.stringify({scope:'Actual shared sampled arm occupancy plus independent renderer endpoint',accepted:1,rejected:1,geometryError:error,force:device.force,events:device.events}));
