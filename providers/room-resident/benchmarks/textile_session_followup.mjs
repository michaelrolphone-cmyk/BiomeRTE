// Neutral physical qualification. Uses actual Sheet contact API and the
// existing complete contact solver; no resident action or private geometry.
import {readFileSync} from 'node:fs';
import {Sheet,collisionShapes,describeCollider,H} from '../web/room_fabric.js';
import {V,panel,pack} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth,textileReading} from '../web/textile_physics.js';
import {exportContactOrder} from '../web/textile_contact.js';
const enc=a=>Buffer.from(new Float64Array(a).buffer).toString('base64');
const vec=v=>v.toArray();
const wireLink=h=>{const {owner,goal,origin,forceEstimateN,slipM,strain,...rest}=h;return {...rest,goal:vec(goal),...(origin?{origin:vec(origin)}:{})}};
function asset(m,seams=[]){
 const a=pack(m);a.contactNodes=m.contactNodes&&Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]]));
 return {meshes:[a],seams,contactOrders:[exportContactOrder(m)],numeric:[{p:enc(m.p.flatMap(vec)),prev:enc(m.prev.flatMap(vec)),uv:enc(m.uv.flat()),referenceP:m.referenceP?enc(m.referenceP.flatMap(vec)):null,strain:m.relaxedStrain?enc(m.relaxedStrain):null}]};
}
function reading(m){
 return {geometry:enc(m.p.flatMap(vec)),reading:textileReading(m),maxMotionM:Math.max(...m.p.map((p,i)=>p.distanceTo(m.prev[i])))};
}
const catalog=JSON.parse(readFileSync(new URL('../web/objects.json',import.meta.url)));
const env=collisionShapes(catalog,{}),shapes=env.map(describeCollider);
if(shapes.some(x=>!x))throw Error('Fixture collider unavailable');
const sheet=new Sheet();sheet.prepare(env,null);const initial=asset(sheet.mesh),uv=[.49,.43],start=sheet.at(uv);
const grabbed=sheet.grab(uv,start.clone());if(!grabbed)throw Error('Actual contact-conditioned grab rejected');sheet.grip.capacityN=1;
const inputs=[],reference=[];
for(let i=0;i<4;i++){
 if(i===2)sheet.grip=null;const hand=i<2?start.clone().add(V(0,.004*(i+1),0)):null;
 const {mesh,handles}=sheet.prepare(env,hand),input={bodyFrame:'grip-'+(i+1),dt:H,handles:handles.map(wireLink),...(i===0?{shapes}:{})};
 inputs.push(input);const t=performance.now(),cpu=process.cpuUsage(),report=stepCloth([mesh],env,[],handles,{dt:H});sheet.finish(report);
 if(!report.checked||report.rejected||report.accepted===false)throw Error('Reference physical interval rejected');
 const used=process.cpuUsage(cpu);reference.push({...reading(mesh),report,computeMs:performance.now()-t,cpuMs:(used.user+used.system)/1000,handles:handles.map(h=>({forceEstimateN:h.forceEstimateN,slipM:h.slipM})),grip:!!sheet.grip});
}
const material=PRESETS.kes_twill,m=panel({id:'idle',material,width:.15,length:.15,pitch:.05,center:[0,material.thickness/2,0]});m.contactNodes={};
const idleAsset=asset(m),idleInputs=[],idleReference=[];
for(let i=0;i<3;i++){
 const input={bodyFrame:'idle-'+(i+1),dt:H,handles:[],...(i===0?{shapes:[]}:{})};idleInputs.push(input);
 const t=performance.now(),cpu=process.cpuUsage(),report=stepCloth([m],[],[],[],{dt:H});
 if(!report.checked||report.rejected||report.accepted===false)throw Error('Idle physical interval rejected');
 const used=process.cpuUsage(cpu);idleReference.push({...reading(m),report,computeMs:performance.now()-t,cpuMs:(used.user+used.system)/1000});
}
console.log(JSON.stringify({grasp:{grabbed,asset:initial,inputs,reference},idle:{asset:idleAsset,inputs:idleInputs,reference:idleReference}}));
