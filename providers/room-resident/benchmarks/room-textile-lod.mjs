// Compare identical starts at the same accepted material time. No rendering,
// acquisition, live action, or acceptance of a replacement for a failed step.
import {intervalSummary} from './accepted-profile.mjs';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {cpus} from 'node:os';
import {Scene} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {createHash} from 'node:crypto';
import {isDeepStrictEqual} from 'node:util';
import {variationalDevice} from '../textile_gpu.mjs';
import {constraints,setVariationalDevice} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
import {V,mass} from '../web/textile_mesh.js';
import {shellEnergy} from '../web/textile_shell.js';
import {staticSelfIntersections} from '../web/textile_static_contact.js';
import {Sheet,H,collisionShapes,vectors} from '../web/room_fabric.js';
import {Workshop,toolShapes} from '../web/textile_shop.js';
import {sceneSolver} from '../web/textile_view.js';
import {roomAttention} from '../web/physical_attention.js';
import {roomTextileResolution} from '../web/room_textile_lod.js';
import catalog from '../web/objects.json' with {type:'json'};

const count=Number(process.argv[2]??8),spacing=process.argv.slice(3).map(Number);
assert(Number.isSafeInteger(count)&&count>=2&&spacing.every(s=>Number.isFinite(s)&&s>0));
const device=await variationalDevice();setVariationalDevice(device);
const input=process.env.QUILT_SNAPSHOT?readFileSync(process.env.QUILT_SNAPSHOT):null;
const saved=input&&JSON.parse(input),q=saved?.quiltSurface??saved?.quilt;
if(input)assert.equal(q?.dynamics?.format,'f64le-v1','Supply the original dynamics');
const joints={};
for(const [hand,parts] of Object.entries(q?.armGeometry??{}))for(const [key,id] of [['shoulder','UpperArm'],['elbow','Forearm'],['wrist','Hand']])
 if(parts[key])joints[id+(hand==='left'?'L':'R')]=parts[key];
const subdivision=Number(process.env.ROOM_LOD_SUBDIVISION??1),interval=H/subdivision;
assert(Number.isSafeInteger(subdivision)&&subdivision>=1);
const authored=process.env.ROOM_LOD_ROOM==='1',cases=(process.env.ROOM_LOD_CASES??'passive,moving,grip,construction').split(',');
if(subdivision!==1)assert(!cases.includes('construction'),'Recorded stroke timestamps require the original timestep');
let bedroom;
if(authored){
 const ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 globalThis.document={createElement:()=>({getContext:()=>ctx})};
 bedroom=buildBedroom(new Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
 bedroom.update({objects:saved?.objects??{},outfit:'Pink',clock:0},0);
}
const cuts=readFileSync(new URL('./fixtures/stitched-cut.json',import.meta.url));
const sha=b=>createHash('sha256').update(b).digest('hex');
function fixture(kind){
 if(kind==='construction'){
   const {state,poses,strokes,last}=JSON.parse(cuts);
   assert(count<=last-state.seq+1);
   for(const m of state.pieces)m.material=PRESETS[m.material.name];
   const shop=new Workshop(state),blade=shop.tool('scissors-2');
   return i=>{
     const seq=shop.seq=state.seq+i,prior={p:blade.p,yaw:blade.yaw};
     if(poses[seq])[blade.p,blade.yaw,blade.press]=poses[seq];
     const cut=strokes.find(x=>x.seq===seq);
     if(cut)assert(shop.slice(V(...cut.start),V(...cut.end),cut.depth));
     return {seq,stroke:!!cut,meshes:shop.meshes,shapes:shop.tools.flatMap(t=>toolShapes(t,t===blade?prior:t)),seams:shop.seams,handles:[],
       finish(){shop.seams=shop.seams.filter(s=>!(s.forceEstimateN>s.strengthN));},
       attention:roomAttention({textileOperation:{id:blade.id}},{},shop)};
   };
 }
 const shapes=bedroom?bedroom.contactShapes({objects:saved?.objects??{}}).concat(collisionShapes({}, {},joints)):
   collisionShapes(catalog,saved?.objects??{},joints);
 const sheet=q?new Sheet(vectors(q.positions),vectors(q.previous),PRESETS.quilt,null,q.dynamics):new Sheet();
 sheet.prepare(shapes,null);
 // Two mechanical probes on the same chart. Moving starts with a uniform
 // upward velocity increment. Grip drives one off-grid four-site support.
 if(kind==='moving')for(const p of sheet.prev)p.y-=.12*sheet.mesh.stepSeconds;
 const uv=[.49,.43],at=sheet.at(uv);
 if(kind==='grip'||kind==='release')assert(sheet.grab(uv,at));
 return i=>{
   // Release only the applied constraint. Carry forward the accepted velocity
   // and memory just as a real opening of the pinch does.
   if(kind==='release'&&i===1)sheet.grip=null;
   const hand=at.clone();hand.y+=.002*(i+1)/subdivision;
   const {mesh,handles}=sheet.prepare(shapes,hand);
   return {meshes:[mesh],shapes,seams:[],handles,finish:r=>sheet.finish(r),
     attention:{points:sheet.grip?[{kind:'touch',p:at.toArray()},{kind:'intent',p:hand.toArray()}]:[]}};
 };
}
function vector(meshes){
 return meshes.flatMap(m=>m.p.flatMap(p=>p.toArray()));
}
function trial(kind,policy,reference){
 const next=fixture(kind),stats={},profiles={},rows=[],before={...device?.stats};
 device?.profile(); // the native read resets the window
 let initialMass,accepted=0;
 const sums={warmMs:0,peakPositionErrorM:0,peakSolidDeficitM:0,peakGripErrorM:0,peakStrain:0,peakMassErrorKg:0,
   peakTransferErrorNs:0,properCrossings:0,coplanarOverlaps:0,netWorkResidualJ:0};
 for(let i=0;i<count;i++){
   const start=performance.now(),{meshes,shapes,seams,handles,finish,attention,seq,stroke}=next(i),profile={};
   const solve=sceneSolver({physicalAttention:{...attention,policy}});
   let r;
   try{r=solve(meshes,shapes,seams,handles,{dt:interval,profile});finish?.(r);}
   catch(e){if(!e.detail)throw e; r={accepted:false,reason:e.message,...e.detail};}
   const elapsed=performance.now()-start;
   const ok=!!(r.checked&&r.accepted!==false&&!r.reconstructed&&!r.rejected);
   const detail=meshes.map(m=>roomTextileResolution(m));
   rows.push({seq,stroke,ms:elapsed,accepted:ok,seconds:ok?interval:0,host:device?.profile()?.nativeHost,
     handles:handles.length,unresolvedJ:r.unresolvedJ,faces:detail.map((d,i)=>d?.faces??meshes[i].faces.length),
     source:meshes.map(m=>m.faces.length),fallback:r.physicalLOD?.retries??[],reason:r.reason,...(!ok&&{rejection:{gainJ:r.gain,retryGainJ:r.retryGain,
       toleranceJ:r.workToleranceJ,initialEnergyJ:r.initialEnergy,unresolvedJ:r.unresolvedJ,retries:r.retries}})});
   if(i){
     sums.warmMs+=elapsed;
     for(const [key,v] of Object.entries(profile))if(Number.isFinite(v))profiles[key]=(profiles[key]??0)+v;
     for(const key of ['prepareMs','validationMs','discardedMs'])stats[key]=(stats[key]??0)+(r.physicalLOD?.[key]??0);
   }
   if(!ok)break;
   accepted++;
   const positions=vector(meshes),control=reference[i];
   const crossings=staticSelfIntersections(meshes.map(m=>({...m,prev:m.p})));
   sums.properCrossings+=crossings.proper;sums.coplanarOverlaps+=crossings.coplanar;
   // Count every intersecting pair at every accepted endpoint, including
   // newly split lips with the same UV. Keep the sequence and article IDs
   // so a persistent overlap is distinguishable from multiple new hits.
   const hits=crossings.proper||crossings.coplanar?crossings.groups:undefined;
   if(hits||control?.hits){
     const row=rows.at(-1);
     row.intersections=hits??{};
     if(control)row.sameHitsAndPositionsAsFull=isDeepStrictEqual(hits,control.hits)&&isDeepStrictEqual(positions,control.positions);
   }
   if(policy.mode==='full')reference.push({positions,hits});
   else if(control){
     assert.equal(control.positions.length,positions.length,'Topology diverged from control');
     for(let k=0;k<positions.length;k+=3){
       const d=V().fromArray(positions,k).distanceTo(V().fromArray(control.positions,k));
       sums.peakPositionErrorM=Math.max(sums.peakPositionErrorM,d);
     }
   }
   const actualMass=meshes.reduce((s,m)=>s+mass(m),0);initialMass??=actualMass;
   sums.peakMassErrorKg=Math.max(sums.peakMassErrorKg,Math.abs(actualMass-initialMass));
   for(const d of detail)sums.peakTransferErrorNs=Math.max(sums.peakTransferErrorNs,d?.impulseErrorNs??0);
   for(const h of handles)sums.peakGripErrorM=Math.max(sums.peakGripErrorM,h.slipM??0);
   for(const m of meshes){
     assert(Number.isFinite(shellEnergy(constraints(m),m.stepSeconds).totalJ));
     sums.peakStrain=Math.max(sums.peakStrain,m.tension??0);
     for(const p of m.p)for(const o of shapes)if(o.distance&&(!o.bounds||o.bounds.containsPoint(p)))
       sums.peakSolidDeficitM=Math.max(sums.peakSolidDeficitM,-o.distance(p));
   }
   for(const c of r.components??[r])sums.netWorkResidualJ+=c.netWorkResidualJ??0;
 }
 const native={};
 for(const [k,v] of Object.entries(device?.stats??{}))if(typeof v==='number')native[k]=v-(before[k]??0);
 for(const row of rows)for(const [k,s] of Object.entries(row.host?.stages??{})){
   const key=k+'ExclusiveMs';
   native[key]=(native[key]??0)+s.exclusiveMs;
 }
 const profile=intervalSummary(rows);
 const warm=rows.slice(1).map(r=>r.ms).sort((a,b)=>a-b);
 return {kind,policy,accepted,warmAccepted:Math.max(0,accepted-1),acceptedSeconds:accepted*interval,
   warmAcceptedPerS:sums.warmMs?1000*(accepted-1)/sums.warmMs:null,
   warmMedianMs:warm[Math.ceil(warm.length/2)-1]??null,matched:Math.min(reference.length,accepted),
   ...sums,profile,warmStages:stats,warmProfile:profiles,nativeIncludingCold:native,rows};
}
const results=[];
for(const kind of cases){
 const reference=[];
 for(const policy of [{mode:'full'},...spacing.map(spacingM=>({mode:'adaptive',spacingM}))])
   results.push(trial(kind,policy,reference));
}
bedroom?.dispose();setVariationalDevice(null);
console.log(JSON.stringify({platform:process.platform,cpu:cpus()[0].model,engine:device?'portable':'js',count,
  interval,subdivision,supports:authored?'authored rigid Room + saved arms':'catalogue + saved arms',source:input?'persisted Float64 quilt':'authored quilt',seq:q?.seq,quiltHash:input&&sha(input),cutHash:sha(cuts),
  scope:'Wall measured per physical interval including failed attempts, topology, attention and numerical adoption. Independent audits, initial setup and rendering excluded. Mechanical grip fixture is a prescribed load.',results}));
