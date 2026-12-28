// Actual owner model/body entry point, frozen physical-only input. No
// personal pose or image outputs; aggregate physical acceptance receipts.
import {readFileSync,writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {outfitKey,withOutfitPattern} from '../web/ivory-cloud.js';
import {setVariationalDevice,constraints} from '../web/textile_physics.js';
import {posedBodySurface} from '../web/textile_kinematic_surface.js';
import {kinematicSurfaceContacts,softContacts} from '../web/textile_contact.js';
import {PRESETS} from '../web/textile_presets.js';
import {auditOutfit} from '../web/outfit-audit.js';
import {surfaceTriangles} from '../web/pattern-sections.js';
import {variationalDevice} from '../textile_gpu.mjs';
const saved=JSON.parse(readFileSync(process.env.STATE_PATH)),pack=readFileSync(process.env.PORTRAIT_PACK);
if(saved.outfit!==outfitKey)throw Error('Input outfit is not the qualified paired garment');
const backend=process.argv.includes('--reference')?null:await variationalDevice();
if(!process.argv.includes('--reference')&&!backend)throw Error('Missing device worker');
setVariationalDevice(backend);
console.log(JSON.stringify({type:'start',modelSHA:createHash('sha256').update(pack).digest('hex'),device:backend?.stats.device}));
let sim;const {gltf,physics,kit}=await loadRig(pack),body=buildBody(new Scene());
class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
if(!process.argv.includes("--compact"))sim.wardrobeTextiles.observeDeviceHistory=x=>console.log(JSON.stringify({type:'fineHistory',...x}));
sim.wardrobeTextiles.observeAdaptive=x=>console.log(JSON.stringify({type:'adaptive',...x}));
sim.wardrobeTextiles.observePattern=x=>console.log(JSON.stringify({type:'prepare',stage:x.stage??x.phase??'pattern'}));
// Additional independent neutral physical audit of accepted actual
// enrolled geometry; clone every mutable coordinate/cache owner so the
// audit does not select the next physics/contact order.
function independent(pattern){
 const start=performance.now(),old=pattern.checkpoint(),body=posedBodySurface(sim,[],PRESETS.wardrobe);
 if(old.positions?.length!==body.p.length||old.previous?.length!==body.p.length)throw Error('Exact audited skin identity changed');
 body.p=old.positions.map(v=>v.clone());body.prev=old.previous.map(v=>v.clone());body.sweepRevision={};
 const clone=(m,staticOnly)=>({...m,p:m.p.map(v=>v.clone()),prev:(staticOnly?m.p:m.prev).map(v=>v.clone()),relaxedStrain:m.relaxedStrain?.slice(),contacts:{},contactNodes:{}});
 const dense=pattern.articles.map(a=>a.dense),swept=dense.map(m=>clone(m,false)),standing=dense.map(m=>clone(m,true));
 const count=rows=>rows.reduce((r,w)=>{if(w.depth>0){r.count++;r.maxM=Math.max(r.maxM,w.depth);}return r;},{count:0,maxM:0});
 const raw=auditOutfit(swept,swept.flatMap(m=>m.links),surfaceTriangles(body));
 const sweepBody=count(kinematicSurfaceContacts(swept,constraints,body,dt,{collectOnly:true}).witnesses);
 const sweepCloth=count(softContacts(swept,constraints,dt,null,{},null,true).witnesses);
 const fixed={...body,prev:body.p.map(v=>v.clone()),sweepRevision:{}};
 const staticBody=count(kinematicSurfaceContacts(standing,constraints,fixed,dt,{collectOnly:true}).witnesses);
 const staticCloth=count(softContacts(standing,constraints,dt,null,{},null,true).witnesses);
 return {raw,sweepBody,sweepCloth,staticBody,staticCloth,wallMs:performance.now()-start,scope:'unsigned actual skin thickness and swept witnesses; not oriented closed-body containment'};
}
const state=withOutfitPattern({...saved,action:'wait',silk:true,progress:0}),dt=1/240;
for(let i=0;i<2;i++){
 const start=performance.now();
 try{await body.updateAsync({...state,clock:state.clock+i*dt},state.clock+i*dt);}
 catch(e){console.log(JSON.stringify({type:'failed',i,error:e.message,device:backend?.stats}));process.exitCode=1;break;}
 const pattern=sim.wardrobeTextiles.pattern,r=pattern?.report;
 const physicalAudit=r?.accepted&&process.env.BENCH_ENROLLED_AUDIT==='1'?independent(pattern):undefined;
 console.log(JSON.stringify({type:'interval',i,accepted:r?.accepted,adaptive:r?.adaptive,resolution:r?.resolution,
   profile:r?.profile,solveMs:r?.solveMs,error:r?.error,audit:r?.audit,bodyClock:state.clock+i*dt,wallMs:performance.now()-start,
   device:backend?.stats,physicalAudit,compact:process.argv.includes("--compact"),stateHashes:pattern?.articles?.map(a=>{const digest=v=>createHash("sha256").update(Buffer.from(new Float64Array(v).buffer)).digest("hex");return {p:digest(a.m.p.flatMap(v=>v.toArray())),prev:digest(a.m.prev.flatMap(v=>v.toArray())),coarse:digest(a.m.relaxedStrain),dense:digest(a.dense.relaxedStrain)}}),triangles:pattern?.articles?.map(a=>({physical:a.m.faces.length,dense:a.dense.faces.length,history:a.dense.relaxedStrain.length}))}));
 if(r?.accepted&&process.env.BENCH_CHECKPOINT_PATH){
   const row=pattern.articles.map(a=>({p:a.m.p.flatMap(v=>v.toArray()),prev:a.m.prev.flatMap(v=>v.toArray()),coarse:a.m.relaxedStrain,denseP:a.dense.p.flatMap(v=>v.toArray()),densePrev:a.dense.prev.flatMap(v=>v.toArray()),dense:a.dense.relaxedStrain}));
   writeFileSync(process.env.BENCH_CHECKPOINT_PATH+'.'+i+'.json',JSON.stringify(row),{mode:0o600});
 }
 if(!r?.accepted){process.exitCode=1;break;}
}
setVariationalDevice(null);
