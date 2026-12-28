import {readFileSync,writeFileSync} from 'node:fs';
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
const backend=await variationalDevice();if(!backend)throw Error('Missing device');
setVariationalDevice(backend);console.log(JSON.stringify({type:'device',device:backend.stats.device}));
let sim;const {gltf,physics,kit}=await loadRig(pack),body=buildBody(new Scene());
class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
sim.wardrobeTextiles.adaptiveResolution=ratio!==1;
sim.wardrobeTextiles.observeAdaptive=x=>console.log(JSON.stringify({type:"stage",...x}));
if(process.env.PROTECTED_FILE)sim.wardrobeTextiles.benchmarkProtectedUV=JSON.parse(readFileSync(process.env.PROTECTED_FILE,'utf8'));
const state=withOutfitPattern({...saved,action:'wait',silk:true,progress:0});
const axes=fitDimensions(state.wardrobeFitScales,outfitKey,outfitIdentities(outfitKey));
for(let i=0;i<2;i++){await body.updateAsync({...state,clock:state.clock+i*dt},state.clock+i*dt);const r=sim.wardrobeTextiles.pattern?.report;console.log(JSON.stringify({type:'standing',i,accepted:r?.accepted,adaptive:r?.adaptive,resolution:r?.resolution,profile:r?.profile,solveMs:r?.solveMs,error:r?.error,device:backend.stats}));}
const pattern=sim.wardrobeTextiles.pattern;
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
const original=pattern.articles.map(a=>({id:a.m.id,p:(a.dense).p.map(v=>v.toArray())}));
writeFileSync(process.env.DENSE_OUTPUT+'-initial.json',JSON.stringify(original),{mode:0o600});
for(let i=0;i<3;i++){
 // 1 mm tangential loaded probe displacement, not a native full-body
 // voluntary grasp. Both tips and actual force capacity remain measured.
 if(i===2)contact.holds.R=null;
 for(const [k,q] of tips.entries()){
   q.prev.copy(q.p);
   if(i<2)q.p.addScaledVector(tangent,.001/unit);
   else q.p.addScaledVector(normal,(k?1:-1)*.001/unit);
 }
 const pre=[],cs=[];handContact(contact,groups,cs,pre,false);
 const at=performance.now();let failure;
 try{pattern.step(axes,dt);}catch(e){failure=e.message;}
 const r=pattern.report,mesh=pattern.articles.map(a=>({id:a.m.id,p:a.dense.p.map(v=>v.toArray())}));
 writeFileSync(process.env.DENSE_OUTPUT+'-'+i+'.json',JSON.stringify(mesh),{mode:0o600});
 const ds=pattern.articles.map(a=>({...a.dense,p:a.dense.p.map(v=>v.clone()),prev:a.dense.prev.map(v=>v.clone()),relaxedStrain:[...a.dense.relaxedStrain],contacts:{},contactNodes:{},sweepRevision:{}})),audit=auditOutfit(ds,ds.flatMap(m=>m.links),surfaceTriangles(skin));
 const thick=rows=>({count:rows.filter(w=>w.depth>0).length,maxMm:1000*Math.max(0,...rows.map(w=>w.depth))});
 const current=pattern.checkpoint(),frozen={...skin,p:current.positions.map(v=>v.clone()),prev:current.previous.map(v=>v.clone()),sweepRevision:{}};
 const denseThickness={body:thick(kinematicSurfaceContacts(ds,constraints,frozen,dt,{collectOnly:true}).witnesses),cloth:thick(softContacts(ds,constraints,dt,null,{},null,true).witnesses)};
 console.log(JSON.stringify({type:i===2?'released':'loaded',ratio,i,wallMs:performance.now()-at,failure,accepted:r?.accepted,profile:r?.profile,solveMs:r?.solveMs,handles:pre.length,capacityN:pre.reduce((n,h)=>n+h.capacityN,0),holds:contact.holds.R?.id??null,readings:r?.readings,resolution:r?.resolution,adaptive:r?.adaptive,audit:r?.audit,denseAudit:audit,thickness:denseThickness,handContacts:pattern.articles.map(a=>({id:a.m.id,nodes:a.m.contactNodes?.handR?.size??0})),device:backend.stats,handleReceipts:r?.handleReceipts,result:r?.result&&{checked:r.result.checked,unresolvedJ:r.result.unresolvedJ,workBoundJ:r.result.workBoundJ,handleWorkJ:r.result.handleWorkJ,capsuleWorkJ:r.result.capsuleWorkJ}}));
 if(failure||!r?.accepted){process.exitCode=1;break;}
}

setVariationalDevice(null);
