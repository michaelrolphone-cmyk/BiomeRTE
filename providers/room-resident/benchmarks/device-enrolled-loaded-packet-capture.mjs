import {readFileSync,writeFileSync,mkdirSync} from 'node:fs';
import assert from 'node:assert/strict';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {LocalPhysicalDriver,physicalBytes} from '../web/textile_local_trial.js';
import {Scene,Vector3,Triangle,Box3} from 'three';
import {posedBodySurface} from '../web/textile_kinematic_surface.js';
import {kinematicTriangleQuery} from '../web/textile_contact.js';
import {PRESETS} from '../web/textile_presets.js';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {outfitKey,withOutfitPattern} from '../web/ivory-cloud.js';
import {fitDimensions,outfitIdentities} from '../web/garments.js';
import {handContact} from '../web/wardrobe_textiles.js';
import {useFull} from '../web/adaptive_garment.js';
import {constraints,setVariationalDevice} from '../web/textile_physics.js';
import {variationalDevice} from '../textile_gpu.mjs';
import {auditOutfit} from '../web/outfit-audit.js';
import {surfaceTriangles} from '../web/pattern-sections.js';
import {kinematicSurfaceContacts,softContacts} from '../web/textile_contact.js';
const saved=JSON.parse(readFileSync(process.env.STATE_PATH,'utf8')),pack=readFileSync(process.env.PORTRAIT_PACK),ratio=0.5,dt=1/240,unit=.0024;
setVariationalDevice(null);
const capture=process.env.BENCH_CAPTURE_DIR,candidates=[];assert.ok(capture);mkdirSync(capture,{recursive:true,mode:0o700});
const driver=new LocalPhysicalDriver(async q=>{if(q.kind==='local-physical-propose')candidates.push(q);return {mode:'local',reason:'Capture actual loaded physical-only reference; Mac remains authority'};});
let sim;const {gltf,physics,kit}=await loadRig(pack),body=buildBody(new Scene());
class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});body.setLocalPhysicalDriver(driver);
sim.wardrobeTextiles.adaptiveResolution=ratio!==1;
sim.wardrobeTextiles.observeAdaptive=x=>console.log(JSON.stringify({type:"stage",...x}));
if(process.env.PROTECTED_FILE)sim.wardrobeTextiles.benchmarkProtectedUV=JSON.parse(readFileSync(process.env.PROTECTED_FILE,'utf8'));
const state=withOutfitPattern({...saved,action:'wait',silk:true,progress:0});
const axes=fitDimensions(state.wardrobeFitScales,outfitKey,outfitIdentities(outfitKey));
for(let i=0;i<2;i++){await body.updateAsync({...state,clock:state.clock+i*dt},state.clock+i*dt);const r=sim.wardrobeTextiles.pattern?.report;console.log(JSON.stringify({type:'standing',i,accepted:r?.accepted,adaptive:r?.adaptive,resolution:r?.resolution,profile:r?.profile,solveMs:r?.solveMs,error:r?.error}));}
const pattern=sim.wardrobeTextiles.pattern;candidates.length=0;
if(process.env.PROMOTED_REFERENCE==='1'){for(const a of pattern.articles){useFull(a);a.inv=constraints(a.m).inv;}sim.wardrobeTextiles.adaptiveResolution=false;}
if(!pattern?.report?.accepted)throw Error('No accepted initial state');
const contact=sim.contact15,hand=contact.hands?.R;
const allTips=hand?.probes?.filter(q=>q.tip&&q.r>0)??[];
if(!hand?.thumb||!hand?.index||allTips.length<2)throw Error('No actual enrolled native fingertip radii');
const closest=q=>allTips.reduce((a,b)=>a.p.distanceToSquared(q)<b.p.distanceToSquared(q)?a:b);
const thumbRadius=closest(hand.thumb).r,indexRadius=closest(hand.index).r;
const radii=[thumbRadius,indexRadius],skin=posedBodySurface(sim,[],PRESETS.wardrobe),query=kinematicTriangleQuery(skin);
const test=new Triangle(),closestPt=new Vector3(),box=new Box3();
function evidence(article,faceIndex){
 const dense=article.dense,indices=dense.faces[faceIndex],tri=new Triangle(...indices.map(i=>dense.p[i]));
 const center=tri.getMidpoint(new Vector3()),normal=tri.getNormal(new Vector3()),tangent=tri.b.clone().sub(tri.a).normalize();
 const offset=article.m.material.thickness/2,compression=Math.min(offset*.5,Math.min(thumbRadius,indexRadius)*unit*.02);
 const tips=radii.map((r,i)=>({r,tip:true,p:center.clone().addScaledVector(normal,(i?1:-1)*(r*unit+offset-compression)).divideScalar(unit)}));
 let clearance=Infinity;
 for(const t of tips){
   const q=t.p.clone().multiplyScalar(unit),R=t.r*unit;
   box.set(q,q).expandByScalar(R+.01);
   query(box,f=>{test.set(...f.map(i=>skin.p[i]));test.closestPointToPoint(q,closestPt);clearance=Math.min(clearance,q.distanceTo(closestPt)-R);});
 }
 return {article,dense,indices,faceIndex,center,normal,tangent,compression,tips,clearance};
}
let selected;
const addressPath=process.env.PROBE_ADDRESS;
if(!process.env.PROBE_REUSE){
 for(const article of pattern.articles){
   const dense=article.dense;
   for(let faceIndex=0;faceIndex<dense.faces.length;faceIndex++){
     const e=evidence(article,faceIndex);
     if(!selected||e.clearance>selected.clearance)selected=e;
     // A face beyond the actual clearance query radius has at least
     // 10 mm air beyond both enrolled fingertips. It is a valid candidate.
     if(!Number.isFinite(e.clearance))break;
   }
   if(!Number.isFinite(selected?.clearance))break;
 }
 if(!(selected?.clearance>=0))throw Error('No physically clear opposed fingertip location on enrolled cloth');
 writeFileSync(addressPath,JSON.stringify({id:selected.article.m.id,faceIndex:selected.faceIndex}),{mode:0o600});
}else{
 const address=JSON.parse(readFileSync(addressPath,'utf8'));
 selected=evidence(pattern.articles.find(a=>a.m.id===address.id),address.faceIndex);
 if(!(selected.clearance>=0))throw Error('Matched probe would intersect the actual skin in coarse state');
}
const {article,dense,indices,faceIndex,tangent,normal,compression,tips,clearance}=selected;
for(const t of tips)t.prev=t.p.clone();
const weights=new Map();for(const i of indices)for(const [node,w] of [[i,1]])weights.set(node,(weights.get(node)??0)+w/3);
const patch=[...weights].map(([i,weight])=>({i:i*3,weight,offset:article.dense.p[i].clone().divideScalar(unit).sub(tips[0].p)}));
contact.hands={L:null,R:{thumb:tips[0].p,index:tips[1].p,probes:tips}};contact.holds={L:null,R:{id:article.m.id,probe:0,patch}};
const groups=pattern.articles.map(a=>a.group),initialHandles=[],shapes=[];handContact(contact,groups,shapes,initialHandles,true);
console.log(JSON.stringify({type:'probe',ratio,faceIndex,article:article.m.id,skinClearanceMm:Number.isFinite(clearance)?1000*clearance:'at least 10',probeRadiiMm:radii.map(r=>1000*r*unit),compressionMm:1000*compression,initialHandles:initialHandles.length,capacityN:initialHandles.reduce((n,h)=>n+h.capacityN,0)}));
if(!initialHandles.length)throw Error('Actual opposed probe did not establish native physical contact');

for(let i=0;i<3;i++){
 if(i===2)contact.holds.R=null;
 for(const [k,q] of tips.entries()){
   q.prev.copy(q.p);
   if(i<2)q.p.addScaledVector(tangent,.001/unit);
   else q.p.addScaledVector(normal,(k?1:-1)*.001/unit);
 }
 const pre=[],cs=[];handContact(contact,groups,cs,pre,false);
 const at=performance.now();candidates.length=0;
 await pattern.stepAsync(axes,dt,undefined,(...args)=>driver.propose(...args,state));
 const r=pattern.report,articles=pattern.articles,q=candidates.at(-1);
 assert.ok(r?.accepted&&r.result?.checked&&r.result.unresolvedJ===0,JSON.stringify(r));
 assert.ok(q?.asset&&q.asset.meshes.length===articles.length&&q.asset.meshes.every((m,j)=>m.id===articles[j].m.id&&m.p.length===articles[j].m.p.length),'Accepted loaded topology has no exact captured proposal');
 const expected=articles.map((a,j)=>{const m=a.m;return {id:m.id,p:physicalBytes(m.p.flatMap(v=>v.toArray())),prev:physicalBytes(m.prev.flatMap(v=>v.toArray())),history:physicalBytes(constraints(m).tris.flatMap(t=>t.q)),fine:q.asset.localPhysical.fine[j]&&a.dense?physicalBytes(a.dense.relaxedStrain):null,nodes:Object.fromEntries(Object.entries(m.contactNodes??{}).map(([id,v])=>[id,[...v]])),forceN:m.contactEstimate?.forceN??0};});
 const ds=articles.map(a=>({...a.dense,p:a.dense.p.map(v=>v.clone()),prev:a.dense.prev.map(v=>v.clone()),relaxedStrain:[...a.dense.relaxedStrain],contacts:{},contactNodes:{},sweepRevision:{}})),raw=auditOutfit(ds,ds.flatMap(m=>m.links),surfaceTriangles(skin));
 const count=rows=>rows.reduce((a,x)=>{if(x.depth>0){a.count++;a.maxM=Math.max(a.maxM,x.depth);}return a;},{count:0,maxM:0});
 const thickness={body:count(kinematicSurfaceContacts(ds,constraints,skin,dt,{collectOnly:true}).witnesses),cloth:count(softContacts(ds,constraints,dt,null,{},null,true).witnesses)};
 const handles=r.handleReceipts??[];
 const frame=i+2,proof={schema:1,frame,asset:q.asset,input:q.input,expected,reference:{raw:{body:raw.body,self:raw.self,between:raw.between},thickness,checked:true,acceptedSeconds:q.input.dt,substeps:r.result.substeps,workBoundJ:r.result.workBoundJ,capsuleWorkJ:r.result.capsuleWorkJ,handleWorkJ:r.result.handleWorkJ,unresolvedJ:r.result.unresolvedJ,handles}};
 const path=join(capture,'physical-frame-'+frame+'.json');writeFileSync(path,JSON.stringify(proof),{mode:0o600});
 console.log(JSON.stringify({type:'loaded-packet',frame,sha256:createHash('sha256').update(readFileSync(path)).digest('hex'),wallMs:performance.now()-at,physicalFaces:articles.reduce((n,a)=>n+a.m.faces.length,0),capsules:q.input.shapes.length,handles:q.input.handles.length,forceN:expected.map(x=>x.forceN),raw:proof.reference.raw,thickness,workBoundJ:r.result.workBoundJ,capsuleWorkJ:r.result.capsuleWorkJ,handleWorkJ:r.result.handleWorkJ,handleReceipts:handles}));
}
body.setLocalPhysicalDriver(null);driver.invalidate();
setVariationalDevice(null);
