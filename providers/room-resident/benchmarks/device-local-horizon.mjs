/** Compare one long and eight short exact physical intervals on the same
 * enrolled, static actual pose and transferred full-resolution parent.
 * This is a local controlled fixture, not an autonomous pose/action. */
import {readFileSync,writeFileSync,mkdirSync,appendFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {join} from 'node:path';
import assert from 'node:assert/strict';
import {Scene} from 'three';
import {LocalPhysicalDriver,physicalBytes} from '../web/textile_local_trial.js';
import {textileSessionAsset} from '../web/textile_remote_client.js';
import {posedBodySurface} from '../web/textile_kinematic_surface.js';
import {PRESETS} from '../web/textile_presets.js';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {outfitKey,withOutfitPattern} from '../web/ivory-cloud.js';
import {fitDimensions,outfitIdentities} from '../web/garments.js';
import {useFull} from '../web/adaptive_garment.js';
import {constraints,setVariationalDevice} from '../web/textile_physics.js';
import {auditOutfit} from '../web/outfit-audit.js';
import {surfaceTriangles} from '../web/pattern-sections.js';
import {kinematicSurfaceContacts,softContacts} from '../web/textile_contact.js';
const mode=process.env.HORIZON_MODE,dt=mode==='long'?1/30:1/240,count=mode==='long'?1:8;
assert.ok(['long','short'].includes(mode));
const out=process.env.HORIZON_ROOT;mkdirSync(out,{mode:0o700,recursive:true});
const emit=row=>{appendFileSync(join(out,mode+"-progress.jsonl"),row+"\n",{mode:0o600});console.log(row);};
const saved=JSON.parse(readFileSync(process.env.STATE_PATH,'utf8')),pack=readFileSync(process.env.PORTRAIT_PACK);
const state=withOutfitPattern({...saved,action:'wait',silk:true,progress:0});setVariationalDevice(null);
const axes=fitDimensions(state.wardrobeFitScales,outfitKey,outfitIdentities(outfitKey));
const hash=value=>createHash('sha256').update(JSON.stringify(value)).digest('hex');
const events=[];let capture=false,captured=null;
const driver=new LocalPhysicalDriver(async q=>{
 if(capture&&q.kind==='local-physical-propose'&&q.asset&&!captured){
   captured={asset:q.asset,input:q.input};writeFileSync(join(out,mode+'-initial-proposal.json'),JSON.stringify(captured),{mode:0o600});
 }
 return fetch(process.env.LOCAL_PHYSICAL_FIXTURE,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer neutral-local-fixture'},body:JSON.stringify(q)}).then(r=>r.json());
},e=>events.push(e));
let sim;const {gltf,physics,kit}=await loadRig(pack),body=buildBody(new Scene());
class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});body.setLocalPhysicalDriver(driver);
sim.wardrobeTextiles.adaptiveResolution=true;
await body.updateAsync(state,state.clock);
const pattern=sim.wardrobeTextiles.pattern;assert.ok(pattern?.report?.accepted);
const articles=pattern.articles;
const stateRows=()=>articles.map(a=>({id:a.m.id,p:physicalBytes(a.dense.p.flatMap(v=>v.toArray())),prev:physicalBytes(a.dense.prev.flatMap(v=>v.toArray())),strain:physicalBytes(a.dense.relaxedStrain),faces:a.dense.faces.length,physicalFaces:a.m.faces.length}));
const initial=stateRows();writeFileSync(join(out,mode+'-pre-refinement.json'),JSON.stringify(initial),{mode:0o600});
for(const a of articles){useFull(a);a.inv=constraints(a.m).inv;}
sim.wardrobeTextiles.adaptiveResolution=false;
const full=stateRows(),mesh=articles.map(a=>a.m),links=mesh.flatMap(m=>m.links),parent=textileSessionAsset(mesh,links);
writeFileSync(join(out,mode+'-full-parent.json'),JSON.stringify({parent,full}),{mode:0o600});
emit(JSON.stringify({type:'parent',mode,preHash:hash(initial),fullHash:hash(full),assetHash:hash(parent),initialAccepted:pattern.report.accepted,physicalFaces:mesh.reduce((n,m)=>n+m.faces.length,0)}));
capture=true;let acceptedTime=0;const steps=[];
const thickness=rows=>rows.reduce((a,w)=>{if(w.depth>0){a.count++;a.maxM=Math.max(a.maxM,w.depth);}return a;},{count:0,maxM:0});
for(let i=0;i<count;i++){
 const before=events.length,at=performance.now();let error;
 try{await pattern.stepAsync(axes,dt,undefined,(...args)=>driver.propose(...args,state));}catch(e){error=e.message;}
 const elapsed=performance.now()-at,r=pattern.report,ev=events.slice(before);
 const actual=ev.filter(e=>e.mode==='local-device'&&e.numerical?.device==='portable');
 const accepted=!error&&r?.accepted&&r.result?.checked&&r.result.unresolvedJ===0&&actual.length===1;
 if(accepted)acceptedTime+=dt;
 const skin=posedBodySurface(sim,[],PRESETS.wardrobe),ds=articles.map(a=>({...a.dense,p:a.dense.p.map(v=>v.clone()),prev:a.dense.prev.map(v=>v.clone()),relaxedStrain:[...a.dense.relaxedStrain],contacts:{},contactNodes:{},sweepRevision:{}}));
 const raw=auditOutfit(ds,ds.flatMap(m=>m.links),surfaceTriangles(skin));
 const audit={body:raw.body,self:raw.self,between:raw.between},clearance={body:thickness(kinematicSurfaceContacts(ds,constraints,skin,dt,{collectOnly:true}).witnesses),cloth:thickness(softContacts(ds,constraints,dt,null,{},null,true).witnesses)};
 const keys=['substeps','retries','iterationRetries','maxAcceptedSweeps','workBoundJ','capsuleWorkJ','handleWorkJ','unresolvedJ','netWorkResidualJ','workToleranceJ','initialEnergyJ','energyJ'];
 const report=Object.fromEntries(keys.map(k=>[k,r?.result?.[k]??null]));
 const row={type:'interval',mode,i,accepted,acceptedTime,wallMs:elapsed,error:error??r?.error??null,report,actual,adaptive:r?.adaptive,forceN:articles.map(a=>a.m.contactEstimate?.forceN??0),handles:r?.handleReceipts??[],audit,clearance,profile:r?.profile,stateHash:hash(stateRows())};
 steps.push(row);emit(JSON.stringify(row));if(!accepted)break;
}
const final=stateRows();writeFileSync(join(out,mode+'-final-state.json'),JSON.stringify(final),{mode:0o600});
emit(JSON.stringify({type:'summary',mode,acceptedTime,steps:steps.length,accepted:steps.filter(x=>x.accepted).length,totalSolveWallMs:steps.reduce((n,x)=>n+x.wallMs,0),fullParentHash:hash(full),finalHash:hash(final)}));
body.setLocalPhysicalDriver(null);driver.invalidate();
