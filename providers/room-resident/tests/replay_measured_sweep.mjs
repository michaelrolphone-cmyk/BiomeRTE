// Feed measured joint positions to the actual Room solvers. This isolates
// contact response. No task commands, hand constraint, or body IK resynthesis.
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import * as T from 'three';
const root=pathToFileURL(resolve(process.argv[2])+'/');
const {buildBedroom}=await import(new URL('web/bedroom.js',root));
const {shellEnergy}=await import(new URL('web/textile_shell.js',root));
const {H}=await import(new URL('web/room_fabric.js',root));
const {samples,quiltSurface,mode}=JSON.parse(readFileSync(0,'utf8'));
const ctx=new Proxy({createLinearGradient:()=>({addColorStop(){}}),createRadialGradient:()=>({addColorStop(){}})},{get:(o,k)=>o[k]||(()=>{})});
globalThis.document={createElement:()=>({getContext:()=>ctx})};
const room=buildBedroom(new T.Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
const q=room.quiltPhysics,log=[];
let wall=0;
function measure(tag){
 const sheet=q.sheet,mesh=sheet.mesh,dt=mesh.stepSeconds;
 const v=new T.Vector3();
 for(const [i,w] of sheet.shell.inv.entries())if(w)v.addScaledVector(mesh.p[i].clone().sub(mesh.prev[i]),1/(w*dt));
 const center=new T.Box3().setFromPoints(sheet.p).getCenter(new T.Vector3()).toArray();
 const contacts=Object.fromEntries(Object.entries(sheet.contacts).map(([k,s])=>[k,s.size]));
 log.push({tag,center,contacts,grip:!!sheet.grip,momentumNs:v.toArray(),...shellEnergy(sheet.shell,dt),
   accepted:sheet.integration?.accepted??null,workBoundJ:sheet.integration?.workBoundJ??null});
}
function step(r,tag,dt,epoch=0){
 wall+=dt;
 // No scene fixtures are repositioned beyond the saved rigid poses.
 const j=structuredClone(r.positions);
 const state={objects:r.objects??{},silk:true,roomRevision:'isolated',clock:wall,physicalEpoch:epoch,quiltSurface};
 const pads={};
 for(const [side,h] of Object.entries(r.tactile?.hands??{})){
   const tip=name=>h.probes.find(p=>p.tip&&p.region?.toLowerCase().includes(name));
   const a=tip('thumb'),b=tip('index')??tip('finger0');
   if(a&&b)pads[side]={thumb:a.probeCenter,index:b.probeCenter,thumbRadiusM:a.radiusM,indexRadiusM:b.radiusM,radiusM:Math.min(a.radiusM,b.radiusM)};
 }
 room.update(state,{wall},()=>({joints:j,pads}),true);
 measure(tag);
}
// The intervals between observations are gaps, not observed motion.
// Use recorded time and the native catch-up mechanism in each revision.
step(samples[0],'start',0);
for(let i=1;i<samples.length;i++)step(samples[i],'sample-'+i,samples[i].clock-samples[i-1].clock);
// Deliberately expose a single unphysical jump using the first retained
// pose as a proxy endpoint. A return was NOT present in the saved evidence.
const tail=mode==='retain'?samples.at(-1):samples[0];
for(let i=0;i<4;i++)step(tail,mode+'-'+i,H*1.01,mode==='rebase'?1:0);
console.log(JSON.stringify(log));
