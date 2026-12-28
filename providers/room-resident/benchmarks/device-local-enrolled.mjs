// Actual enrolled body update through the real asynchronous renderer
// callback, using an isolated same-host numerical service. No live state,
// image output, owner UI change or external asset transfer.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {outfitKey,withOutfitPattern} from '../web/ivory-cloud.js';
import {LocalPhysicalDriver} from '../web/textile_local_trial.js';
import {posedBodySurface} from '../web/textile_kinematic_surface.js';
import {constraints} from '../web/textile_physics.js';
import {kinematicSurfaceContacts,softContacts} from '../web/textile_contact.js';
import {PRESETS} from '../web/textile_presets.js';
import {auditOutfit} from '../web/outfit-audit.js';
import {surfaceTriangles} from '../web/pattern-sections.js';
const saved=JSON.parse(readFileSync(process.env.STATE_PATH)),pack=readFileSync(process.env.PORTRAIT_PACK),dt=1/240;
if(saved.outfit!==outfitKey)throw Error('Actual selected paired pattern required');
const events=[],requests=[];
const driver=new LocalPhysicalDriver(async q=>{
 const body=JSON.stringify(q);requests.push({kind:q.kind,bytes:Buffer.byteLength(body)});
 return fetch(process.env.LOCAL_PHYSICAL_FIXTURE,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer neutral-local-fixture'},body}).then(r=>r.json());
},e=>{events.push(e);console.log(JSON.stringify({type:'placement',...e}));});
let sim;const {gltf,physics,kit}=await loadRig(pack),body=buildBody(new Scene());
class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});body.setLocalPhysicalDriver(driver);
console.log(JSON.stringify({type:'start',packSHA:createHash('sha256').update(pack).digest('hex')}));
sim.wardrobeTextiles.observeAdaptive=x=>console.log(JSON.stringify({type:'adaptive',...x}));
const state=withOutfitPattern({...saved,action:'wait',silk:true,progress:0});
let auditPrior=null;
try{
 for(let i=0;i<2;i++){
   const start=performance.now();await body.updateAsync({...state,clock:state.clock+i*dt},state.clock+i*dt);
   const pattern=sim.wardrobeTextiles.pattern,r=pattern.report,bodySurface=posedBodySurface(sim,[],PRESETS.wardrobe,auditPrior);
   auditPrior=new Map([...bodySurface.source].map(([k,v])=>[k,v.clone()]));
   const ms=pattern.articles.map(a=>({...a.dense,p:a.dense.p.map(v=>v.clone()),prev:a.dense.prev.map(v=>v.clone()),contacts:{},contactNodes:{},sweepRevision:{},relaxedStrain:[...a.dense.relaxedStrain]}));
   const raw=auditOutfit(ms,ms.flatMap(m=>m.links),surfaceTriangles(bodySurface)),count=rows=>rows.reduce((a,x)=>{if(x.depth>0){a.count++;a.maxM=Math.max(a.maxM,x.depth);}return a;},{count:0,maxM:0});
   const thickness={body:count(kinematicSurfaceContacts(ms,constraints,bodySurface,dt,{collectOnly:true}).witnesses),cloth:count(softContacts(ms,constraints,dt,null,{},null,true).witnesses)};
   assert.ok(r.accepted&&!r.rejected&&r.result.checked&&r.result.unresolvedJ===0);
   console.log(JSON.stringify({type:'interval',i,accepted:r.accepted,wallMs:performance.now()-start,solveMs:r.solveMs,raw,thickness,resolution:r.resolution,eventCount:events.length}));
 }
 assert.ok(events.some(e=>e.mode==='local-device'),JSON.stringify(events));
 console.log(JSON.stringify({type:'complete',requests,events}));
}finally{body.setLocalPhysicalDriver(null);driver.invalidate();}
