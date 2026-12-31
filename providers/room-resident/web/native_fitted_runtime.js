// Native fitted sewn lower ownership. It preserves actual source material
// addresses, owner grip, independent fit scales and the ordinary native
// transfer path. The installed article is selected only for construction
// that has a complete physical material/seam representation.
import {Box3,Vector3} from 'three';
import {materialAttachmentPoint} from './textile_attachment_geometry.js';
import {fittedLowerConstruction,supportFittedConstruction} from './native_fitted_lower.js';
import {constraints,invalidate,stepCloth} from './textile_physics.js';
import {shellEnergy} from './textile_shell.js';
import {skinObstacle,handContact,comparisonHandles,FitGeometryError} from './wardrobe_textiles.js';
import {kinematicSurfaceContacts} from './textile_contact.js';
import {posedBodySurface} from './textile_kinematic_surface.js';
import {denseContactRows,solveMaterialContactRows} from './textile_bound_contact.js';
import {staticMaterialContactRows,coarseMaterialSurfaces} from './textile_static_contact.js';
const unit=.0024,V=(...x)=>new Vector3(...x),same=(a,b)=>a.every((x,i)=>x===b[i]);
const point=(a,positions)=>materialAttachmentPoint(a.binding,positions);
export function fittedMetric(result){
 const all=result.pieces.flatMap(a=>a.base),bounds=new Box3().setFromPoints(all),center=bounds.getCenter(V());center.y=bounds.max.y;
 const original=new Map(result.pieces.map(a=>[a.m.id,a.base])),links=result.seams.map(h=>({h,slack:h.slack,delta:point(h.a,original.get(h.a.id)).sub(point(h.b,original.get(h.b.id)))}));
 let factors=[1,1,1];
 function set(fit,{initial=false}={}){
   if(same(fit,factors))return;
   if(!fit.every(x=>x>0&&Math.fround(x)>0&&Number.isFinite(Math.fround(x))))throw new FitGeometryError('Invalid garment metric');
   const scale=V(...fit),ratio=V(...fit.map((v,i)=>Math.max(1,v)/Math.max(1,factors[i])));
   const opening=V();let n=0;
   for(const a of result.pieces)for(let i=0;i<a.base.length;i++)if(a.base[i].y===center.y){opening.add(a.m.p[i]);n++;}
   if(!n)throw new FitGeometryError('Missing garment opening');
   opening.divideScalar(n);
   const next=result.pieces.map(a=>{
     const referenceP=a.base.map(p=>p.clone().sub(center).multiply(scale).add(center));
     const trial={...a.m,referenceP};
     if(!constraints(trial).tris.every(t=>t.A>0&&Number.isFinite(t.A)))throw new FitGeometryError('Invalid garment metric');
     const p=initial?a.m.p.map(p=>p.clone()):a.m.p.map(p=>p.clone().sub(opening).multiply(ratio).add(opening));
     if(p.some(p=>!p.toArray().every(x=>Number.isFinite(Math.fround(x/unit)))))throw new FitGeometryError('Fit exceeds native coordinates');
     return {a,referenceP,p};
   });
   for(const {a,referenceP,p} of next){
     for(let i=0;i<p.length;i++){a.m.prev[i].add(p[i]).sub(a.m.p[i]);a.m.p[i].copy(p[i]);}
     a.m.referenceP=referenceP;invalidate(a.m);constraints(a.m).inv=a.inv.slice();a.factors=fit.slice();a.support=null;
   }
   for(const {h,slack,delta} of links){const length=delta.length();h.slack=length?slack*delta.clone().multiply(scale).length()/length:slack;}
   factors=fit.slice();
 }
 return {set,get fit(){return factors.slice();}};
}
export function buildNativeFittedGroup(catalog,id,g,sim,barrier,material,identity,initialFit,supportRing){
 const result=fittedLowerConstruction(id,g,sim.weave,material,identity);
 if(!result||result.evidence.unresolvedSections.length)return null;
 const {meshes,pieces,seams,recipes}=result,items=[...recipes.keys()];
 for(const a of pieces){a.slot='bottom';a.m.integration={shell:'coupled-implicit'};invalidate(a.m);}
 const metric=fittedMetric(result);metric.set(initialFit,{initial:true});
 const lookup=meshes.flatMap(m=>m.p.map((_,i)=>({m,i}))),p=new Float32Array(lookup.length*3),ref=new Float32Array(p.length),group={id,p,lookup};
 function reference(){for(let i=0;i<lookup.length;i++)lookup[i].m.referenceP[lookup[i].i].clone().divideScalar(unit).toArray(ref,3*i);}
 reference();
 const skin=skinObstacle(barrier),trialSkin={...skin,project:()=>false};
 let active=false,initialized=false,previous=null,lastBody=null,bodySurface=null,report=null,acceptedSweeps=null;
 const originalLabels=new Map(items.map(it=>[it,it.labels]));
 const publish=()=>{for(let i=0;i<lookup.length;i++)lookup[i].m.p[lookup[i].i].clone().divideScalar(unit).toArray(p,3*i);sim.contact15.live.set(id,{p,seen:sim.contact15.clock});};
 function output(){
   const dense=result.denseOutput();
   for(const q of dense){
     if(q.missing.length)throw new FitGeometryError('Incomplete native fitted material address',{missing:q.missing.length});
     const geo=q.it.o.geometry,target=geo.attributes.position;
     if(!active){barrier.replacePattern(q.it,q.faces);q.it.labels=q.labels;}
     for(const [i,v] of q.p.entries()){v.toArray(target.array,3*i);if(q.it.freeWorld)v.clone().divideScalar(unit).toArray(q.it.freeWorld,3*i);}
     target.needsUpdate=true;geo.boundingBox=geo.boundingSphere=null;geo.computeVertexNormals();
     const seam=q.it.map?.seams;
     if(seam){const normals=geo.attributes.normal.array,used=new Set(q.faces);for(let i=0;i<seam.length;i+=2){const a=seam[i],b=seam[i+1];if(!used.has(a)||!used.has(b))continue;const n=V().fromArray(normals,3*a).add(V().fromArray(normals,3*b)).normalize();n.toArray(normals,3*a);n.toArray(normals,3*b);}}
   }
   previous=dense;active=true;publish();
 }
 function binding(item,hit){
   const bary=hit.barycoord?.toArray()??[1/3,1/3,1/3],weights=new Map(),axes=[V(1,0,0),V(0,1,0),V(0,0,1)];
   for(const [j,i] of [hit.face.a,hit.face.b,hit.face.c].entries())for(const axis of axes)for(const [k,v] of result.gradient(item,i,axis))weights.set(k,(weights.get(k)??0)+v.dot(axis)*bary[j]/3);
   let k=null,best=0;for(const [i,w] of weights)if(w>best){k=i;best=w;}
   return k==null?null:{k:3*k,ref};
 }
 function step(dt,fit,anchored){
   const saved=meshes.map(m=>({m,p:m.p.map(v=>v.clone()),prev:m.prev.map(v=>v.clone()),referenceP:m.referenceP,step:m.stepSeconds})),oldFit=metric.fit;
   const old=()=>{metric.set(oldFit,{initial:true});for(const q of saved){for(let i=0;i<q.p.length;i++){q.m.p[i].copy(q.p[i]);q.m.prev[i].copy(q.prev[i]);}q.m.stepSeconds=q.step;}reference();};
   try{
     const changed=!same(metric.fit,fit);
     if(changed){metric.set(fit);reference();}

     const coupledContact=initialized||anchored;
     const actualTrial=coupledContact?{id:"resident-material",project:()=>false,projectTrial:(p,old,m,i)=>result.projectDenseNode(m,i,p,old,skin)}:trialSkin;
     const shapes=[actualTrial],handles=[];handContact(sim.contact15,[group],shapes,handles);
     bodySurface=posedBodySurface(sim,[],material,lastBody,bodySurface);
     const profile={},clearance=material.thickness*.5,orient=(p,n)=>{const c=p[0].clone().add(p[1]).add(p[2]).multiplyScalar(1/3),plus=c.clone().addScaledVector(n,clearance),minus=c.clone().addScaledVector(n,-clearance),a=plus.clone(),b=minus.clone();skin.project(a,a);skin.project(b,b);if(a.clone().sub(plus).dot(n)<-b.clone().sub(minus).dot(n))n.negate();return n;};
     if(!initialized){
       profile.initialSupport=supportFittedConstruction(result,sim,supportRing,dt);
       const before=meshes.map(m=>shellEnergy(constraints(m),dt)),passes=[];
       // The old raster nearest exit can send adjacent medial nodes to
       // opposite sides. Resolve actual intersecting physical triangles
       // from their real exterior normal before any continuous sweep.
       for(let k=0;k<24;k++){
         const c=staticMaterialContactRows(coarseMaterialSurfaces(meshes),bodySurface,clearance,orient);
         passes.push(c.intersections);if(!c.rows.length)break;solveMaterialContactRows(meshes,c.rows,6,dt);
       }
       // This is the first construction, not a previously accepted
       // dynamic state: make the full authored material (including hems
       // and bindings) feasible before assigning zero initial velocity.
       // Otherwise its first collision correction is falsely treated as
       // dynamical energy injected from a nonpenetrating prior state.
       const densePasses=[];
       const initialDenseEnergy=meshes.map(m=>shellEnergy(constraints(m),dt));
       let contact=staticMaterialContactRows(result.contactSurfaces(result.denseOutput()),bodySurface,clearance,orient);
       for(let k=0;k<24&&contact.intersections;k++){
         densePasses.push(contact.intersections);
         solveMaterialContactRows(meshes,contact.rows,6,dt);
         contact=staticMaterialContactRows(result.contactSurfaces(result.denseOutput()),bodySurface,clearance,orient);
       }
       densePasses.push(contact.intersections);
       if(contact.intersections)throw new FitGeometryError('Unresolved initial fitted material placement',{intersections:contact.intersections});
       for(const m of meshes)for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]);
       profile.initialPlacement={before,after:meshes.map(m=>shellEnergy(constraints(m),dt)),passes,densePasses,initialDenseEnergy};
     }
     // A voluntary body anchor references the actual supported material, not
     // the invalid intersecting authored initialization before contact.
     if(anchored)for(const a of result.remaining)if(a.ring)comparisonHandles(a,sim.joints,handles);
     sim.pairedFittedObserver?.({phase:'initialPlacement',...profile});
     const physicalContact=(members,h,from,to,stage)=>{
       if(members.length!==meshes.length)throw new FitGeometryError('Disconnected fitted material section');
       const start=performance.now(),passes=[],surface=bodySurface,activeRows=[];
       const energyTrace=sim.pairedFittedObserver?meshes.map(m=>shellEnergy(constraints(m),h).membraneJ):null;
       const before=previous?(from===0?previous:result.denseOutput(new Map(meshes.map(m=>[m,m.prev])))):null;
       const dynamicStart=meshes.map(m=>m.prev.map(p=>p.clone()));
       if(before&&from===0)for(const q of saved)for(let i=0;i<q.p.length;i++)q.m.prev[i].copy(q.p[i]);
       let startBody=null,endBody=null,work=0,remaining=0;
       if(from!==0||to!==1){startBody=surface.prev.map(p=>p.clone());endBody=surface.p.map(p=>p.clone());for(let i=0;i<surface.p.length;i++){surface.prev[i].lerpVectors(startBody[i],endBody[i],from);surface.p[i].lerpVectors(startBody[i],endBody[i],to);}surface.sweepRevision={};}
       try{
         for(let k=0;k<10;k++){
           const coarse={workBoundJ:0,maxCorrectionM:0,normalImpulseNs:0};
           const dense=result.contactSurfaces(before??result.denseOutput()),c=before?{rows:denseContactRows(dense,surface,null,null,h)}:staticMaterialContactRows(dense,surface,clearance,orient);
           activeRows.push(...c.rows);const b=solveMaterialContactRows(meshes,c.rows,6,h);work+=coarse.workBoundJ+b.workBoundJ;remaining=b.remaining;
           passes.push({rows:c.rows.length,staticIntersections:c.intersections,coarseM:coarse.maxCorrectionM,remainingM:remaining,normalImpulseNs:b.normalImpulseNs+coarse.normalImpulseNs});
           if(c.rows.every(r=>r.depth<=1e-8)&&coarse.maxCorrectionM<=1e-8)break;
         }
         let residual=0;
         if(!previous||stage.final)for(let k=0;k<6;k++){const c=staticMaterialContactRows(result.contactSurfaces(result.denseOutput()),surface,clearance,orient);residual=c.intersections;if(!residual)break;activeRows.push(...c.rows);const b=solveMaterialContactRows(meshes,c.rows,6,h);work+=b.workBoundJ;}
         const check=!previous||stage.final?staticMaterialContactRows(result.contactSurfaces(result.denseOutput()),surface,clearance,orient):null;
         (profile.physicalContact??=[]).push({from,to,pass:stage.pass,final:stage.final,passes,remainingM:remaining,intersections:check?.intersections,elapsedMs:performance.now()-start});
         result.activateContactRows(activeRows);
         if(energyTrace)sim.pairedFittedObserver({phase:"contact",from,to,stage,before:energyTrace,after:meshes.map(m=>shellEnergy(constraints(m),h).membraneJ),intersections:check?.intersections,rows:activeRows.length});
         return work;
       }finally{
         for(const [j,m] of meshes.entries())for(let i=0;i<m.p.length;i++)m.prev[i].copy(dynamicStart[j][i]);
         if(startBody){for(let i=0;i<surface.p.length;i++){surface.prev[i].copy(startBody[i]);surface.p[i].copy(endBody[i]);}surface.sweepRevision={};}
       }
     };
     report=stepCloth(meshes,shapes,seams,handles,{dt,passes:!changed&&acceptedSweeps?acceptedSweeps:6,preferIterations:true,profile,physicalContact,physicalContactEachSweep:coupledContact,trace:sim.pairedFittedObserver?(t=>sim.pairedFittedObserver({phase:"trial",...t})):undefined});report.profile=profile;
     report.actualEnergy=meshes.map(m=>shellEnergy(constraints(m),m.stepSeconds??dt));
     const final=staticMaterialContactRows(result.contactSurfaces(result.denseOutput()),bodySurface,clearance,orient);
     report.rawBodyIntersections=final.intersections;
     if(final.intersections)throw new FitGeometryError('Unresolved fitted material contact',{intersections:final.intersections});
     lastBody=bodySurface.source;initialized=true;output();
     // Reuse measured converged sweep count only for this unchanged metric.
     // A genuine fit edit restarts from the ordinary baseline. The same
     // work/contact acceptance and temporal refinement still govern every step.
     acceptedSweeps=report.unresolvedJ<=1e-8?report.maxAcceptedSweeps:null;
     const c=sim.contact15;for(const m of meshes)for(const side of ['L','R']){const n=m.contactNodes?.['hand'+side]?.size||0;if(n){c.hitCount+=n;c.reports[group.id]=(c.reports[group.id]??0)+n;}}c.total+=lookup.length;
     return true;
   }catch(error){
     old();
     if(!(error instanceof FitGeometryError)&&(!(error instanceof RangeError)||!['Nonfinite cloth state','Unresolved cloth energy'].includes(error.message)))throw error;
     report={checked:true,rejected:true,reason:error.message,...error.detail};
     if(active)output();return false;
   }
 }
 function restore(){
   if(!active)return;
   for(const r of recipes.values()){barrier.replacePattern(r.it,r.original);r.it.labels=originalLabels.get(r.it);}
   const previousPositions=new Map(meshes.map(m=>[m,m.prev]));
   for(const i of result.bindings.keys()){
     const q=result.nativePosition(i),old=result.nativePosition(i,previousPositions);q.clone().divideScalar(unit).toArray(g.p,3*i);
     if(g.v)q.clone().sub(old).divideScalar(unit*(result.bindings.get(i).mesh.stepSeconds??1/45)).toArray(g.v,3*i);
   }
   sim.contact15.live.set(id,{p:g.p,seen:sim.contact15.clock});active=false;
 }
 return {catalog,g,items,group,result,step,publish,binding,restore,get active(){return active},get report(){return report}};
}

export function installNativeFittedLower(sim,barrier,supportRing){
 const stretch=sim.weave?.stretch,c=sim.contact15;if(!stretch||!c||!barrier?.replacePattern)return null;
 const native=stretch.step,unsupported=new WeakMap(),telemetry={nativeSteps:0,sharedSteps:0};let article=null,eligible=true,identity=null,fit=[1,1,1],anchored=true,material=null,lastReport=null;
 function release(){article?.restore();article=null;}
 stretch.step=function(body,dt,reset){
   if(article?.active&&eligible&&!reset&&article.catalog.g===article.g&&article.items.every(it=>it.o.visible)){
     const all=this.groups;this.groups=all.filter(q=>q!==article.catalog);
     try{native.call(this,body,dt,reset);}finally{this.groups=all;}
     article.publish();return;
   }
   if(article)release();telemetry.nativeSteps++;return native.call(this,body,dt,reset);
 };
 return {
   prepare({changing=false,identity:next,fit:nextFit,anchored:nextAnchor,material:nextMaterial}){if(changing||identity!==next)release();eligible=!changing;identity=next;fit=nextFit;anchored=nextAnchor;material=nextMaterial;},
   step(dt){
     if(!eligible||!material)return;
     if(!article)for(const catalog of stretch.groups){
       if(!catalog.awake||!catalog.g)continue;
       const g=catalog.g,id=[...c.live].find(([,v])=>v.p===g.p)?.[0];
       const signature=g.parts.map(p=>[p.mesh.it,p.mesh.it.source,p.mesh.it.o.geometry.userData.garmentPattern,p.start,p.begin,p.count]);
       const old=unsupported.get(g);if(old&&old.length===signature.length&&old.every((row,i)=>row.every((v,k)=>v===signature[i][k])))continue;
       if(!id||c.pointer?.hit?.id===id||['L','R'].some(s=>c.holds?.[s]?.id===id))continue;
       article=buildNativeFittedGroup(catalog,id,g,sim,barrier,material,identity,fit,supportRing);if(article)break;unsupported.set(g,signature);
     }
     if(article){const accepted=article.step(dt,fit,anchored);if(accepted)telemetry.sharedSteps++;lastReport=article.report;if(!accepted&&!article.active){article.restore();article=null;}}
   },
   owns:it=>article?.active&&article.items.includes(it),verified:it=>article?.active&&article.items.includes(it)&&article.report?.rawBodyIntersections===0&&!article.report?.rejected,binding:(it,hit)=>article?.binding(it,hit),
   get article(){return article},get report(){return article?.report??lastReport},get telemetry(){return {...telemetry}},release
 };
}
