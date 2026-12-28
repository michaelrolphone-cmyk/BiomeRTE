import {seamArcDressingCandidates,intrinsicTriangleCandidates} from './textile_dressing_seam.js';
import {dressMaterialEquilibrium} from './textile_dressing_equilibrium.js';
import {intrinsicMetricAudit} from './textile_metric_audit.js';
import {contactAwareAssemblyProposalSteps} from './textile_initial_placement.js';
import {intrinsicContactAudit,intrinsicContactGraph} from './textile_intrinsic_contact.js';
import {installRefinedRenderAttributes} from './textile_refined_render.js';
import {qualifyTransitionEmbedding,transitionSupportDomain} from './textile_transition_embedding.js';
// Native fitted sewn lower ownership. It preserves actual source material
// addresses, owner grip, independent fit scales and the ordinary native
// transfer path. The installed article is selected only for construction
// that has a complete physical material/seam representation.
import {Box3,Vector3} from 'three';
import {materialAttachmentPoint} from './textile_attachment_geometry.js';
import {fittedLowerConstruction,supportFittedConstruction,alignAttachedMaterial} from './native_fitted_lower.js';
import {constraints,invalidate,stepClothSteps,placementSeams} from './textile_physics.js';
import {runPhysicalAsync,runPhysicalSync} from './textile_async.js';
import {connectedMaterialMetric,constrainedMaterialProposal} from './textile_global_step.js';
import {shellEnergy,beginShell} from './textile_shell.js';
import {skinObstacle,handContact,comparisonHandles,FitGeometryError} from './wardrobe_textiles.js';
import {kinematicSurfaceContacts,kinematicTriangleQuery,softContacts} from './textile_contact.js';
import {posedBodySurface,bindExteriorContact,bodyUnionRayAudit,posedSkinWinding} from './textile_kinematic_surface.js';
import {denseContactRows,solveMaterialContactRows,materialContactSteps} from './textile_bound_contact.js';
import {staticMaterialContactRows,signedMaterialContactRows,exteriorPathWitness,signedContactPoint,coarseMaterialSurfaces,staticSelfIntersections} from './textile_static_contact.js';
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
 const preliminary=fittedLowerConstruction(id,g,sim.weave,material,identity);
 if(!preliminary||preliminary.evidence.unresolvedSections.length)return null;
 const assemblyBody=posedBodySurface(sim,[],material,null,null),assembly=supportFittedConstruction(preliminary,sim,supportRing,1/45,assemblyBody);
 sim.pairedFittedObserver?.({phase:"limbGapAudit",rows:preliminary.assemblyEvidence});
 let refinement=null;
 {
   const clearance=material.thickness*.5,skin=skinObstacle(barrier),surfaces=preliminary.pair.sewn.panels.map((p,i)=>({id:preliminary.pair.pieces[i].m.id,p:preliminary.assembled[i],faces:p.pattern.faces,used:p.pattern.uv.map((_,j)=>j),gradient:(i,n)=>new Map(),material}));
   const domains=surfaces.map((s,side)=>transitionSupportDomain(s.faces,preliminary.pair.sewn.split,preliminary.pair.charts[side].stride));
   const crossingAudits=surfaces.map(s=>staticMaterialContactRows([s],assemblyBody,clearance,(_,n)=>n,{collectFaces:true}));
   const nonlocal=crossingAudits.map((q,side)=>({id:surfaces[side].id,crossings:q.intersections,outsideTransition:q.crossingFaces.filter(r=>!domains[side].containsFace(r.face)).length}));
   if(nonlocal.some(q=>q.outsideTransition)){
     // These are actual proper triangle/body intersections on material
     // outside this local constructive algorithm, not a distance or
     // count cap. Keep the native article authoritative; the invalid
     // candidate never owns a rendered triangle or physical state.
     throw new FitGeometryError('Initial sewn assembly intersects the body outside its branch transition',{initialBodyContacts:nonlocal,requiresGlobalAssembly:true});
   }
   const query=kinematicTriangleQuery(assemblyBody),bounds=new Box3().setFromPoints(assemblyBody.p);
   const counts=surfaces.map((s,side)=>{
     const crossings=crossingAudits[side],inside=[],globalInside=[];let certifiedExterior=0;
     for(const i of new Set(s.faces.flat())){
       const p=s.p[i],q=p.clone();
       if(skin.project(q,p,false)){
         const w=posedSkinWinding(assemblyBody,p);
         if(Math.abs(w)>.5){
           if(domains[side].containsSite(i))inside.push({i,w});
           else if(exteriorPathWitness(assemblyBody,p,clearance,null,query,bounds))certifiedExterior++;
           else globalInside.push(i);
         }
       }
     }
     if(globalInside.length)throw new FitGeometryError('Initial sewn assembly has unresolved body occupancy outside its branch transition',{initialBodyContacts:nonlocal,globalInside:globalInside.length,article:s.id,requiresGlobalAssembly:true});
     return {id:s.id,crossings:crossings.intersections,split:preliminary.pair.sewn.split,stride:preliminary.pair.charts[side].stride,certifiedExterior,inside:inside.map(q=>({...q,row:Math.floor(q.i/preliminary.pair.charts[side].stride),col:q.i%preliminary.pair.charts[side].stride,crotch:preliminary.pair.sewn.panels[side].crotch.ids.includes(q.i)})),faces:crossings.crossingFaces.map(q=>q.face)};
   });
   const proof=qualifyTransitionEmbedding(preliminary.pair.sewn.panels.map((p,i)=>({id:surfaces[i].id,material,reference:preliminary.pair.charts[i].p,positions:surfaces[i].p,faces:p.pattern.faces,uv:p.pattern.uv,periodU:p.pattern.periodU,crotch:p.crotch,sewnSites:new Set(preliminary.pair.sewn.seam.flatMap(x=>x[i].f))})),assemblyBody,clearance,counts.map(s=>s.inside.map(q=>q.i)),preliminary.assemblyFrame);
   sim.pairedFittedObserver?.({phase:"transitionProof",stats:proof.stats,self:proof.self,pairs:proof.pairs,passes:proof.passes,accepted:proof.accepted,sharedMoves:proof.sharedMoves,knots:proof.knots,corridors:proof.corridors,corridorMinM:proof.corridorMinM});
   if(proof.self===0&&proof.stats.every(s=>!s.after&&!s.inside))refinement=proof.panels;
   sim.pairedFittedObserver?.({phase:"directAssemblyAudit",counts,self:assembly.embedding.directSelf?.proper,conflicts:preliminary.assemblyEvidence?.conflicts});
 }
 if(!refinement)return null;
 const result=fittedLowerConstruction(id,g,sim.weave,material,identity,{assembled:refinement?.map(p=>p.positions)??preliminary.assembled,fullResolution:false,fullFold:true,refinement});
 sim.pairedFittedObserver?.({phase:"adaptivePhysicalRemesh",nodes:result?.pair.pieces.map(a=>a.m.p.length),sourceNodes:result?.pair.sewn.panels.map(a=>a.used.size),faces:result?.pair.pieces.map(a=>a.m.faces.length),seams:result?.seams.length});
 if(!result||result.evidence.unresolvedSections.length)return null;
 const {meshes,pieces,seams,recipes}=result,items=[...recipes.keys()];
 for(const a of pieces){a.slot='bottom';a.m.integration={shell:'coupled-implicit',coupledLinks:true,intrinsicContact:true};invalidate(a.m);}
 if(sim.pairedFittedObserver){
   const boundaries=new Map(meshes.map(m=>{const vertices=new Set();for(const {a,b,faces} of constraints(m).edges.values())if(faces.length===1){vertices.add(a);vertices.add(b);}return [m.id,vertices];}));
   const groups={};
   for(const h of seams){
     const key=h.a.id+"/"+h.b.id,a=boundaries.get(h.a.id),b=boundaries.get(h.b.id),out=groups[key]??={count:0,bothBoundary:0,boundaryJoin:0,aBoundary:0,bBoundary:0,slackMax:0};
     out.count++;const A=h.a.binding.f.every((i,j)=>!h.a.binding.w[j]||a.has(i)),B=h.b.binding.f.every((i,j)=>!h.b.binding.w[j]||b.has(i));out.aBoundary+=+A;out.bBoundary+=+B;out.bothBoundary+=+(A&&B);out.boundaryJoin+=+(h.boundaryJoin===true);out.slackMax=Math.max(out.slackMax,h.slack??0);
   }
   const parts=g.parts.map(p=>({start:p.start,i:p.i,begin:p.begin,count:p.count,id:p.mesh.it.id,labels:p.mesh.it.labels.map(x=>x[0])}));
   const byId=new Map(meshes.map(m=>[m.id,m])),blend=(q,poses)=>materialAttachmentPoint(q.binding,poses);
   for(const h of seams){const key=h.a.id+"/"+h.b.id,a=byId.get(h.a.id),b=byId.get(h.b.id),out=groups[key];out.refGaps??=[];out.posedGaps??=[];out.refGaps.push(blend(h.a,a.referenceP).distanceTo(blend(h.b,b.referenceP)));out.posedGaps.push(blend(h.a,a.p).distanceTo(blend(h.b,b.p)));}
   for(const q of Object.values(groups))for(const label of ["refGaps","posedGaps"]){const a=q[label];q[label]={min:Math.min(...a),mean:a.reduce((x,y)=>x+y,0)/a.length,max:Math.max(...a)};}
   sim.pairedFittedObserver({phase:"trimTopology",groups,parts,evidence:result.evidence});
   const asReference=s=>({id:s.id,material:s.material,p:s.reference,prev:s.reference,faces:s.faces});
   const coarse=coarseMaterialSurfaces(meshes).map(asReference),dense=result.contactSurfaces(result.denseOutput()).map(asReference);
   sim.pairedFittedObserver({phase:"referenceSelfAudit",shell:staticSelfIntersections(coarse),dense:staticSelfIntersections(dense)});

 }
 const metric=fittedMetric(result);metric.set(initialFit,{initial:true});
 const lookup=meshes.flatMap(m=>m.p.map((_,i)=>({m,i}))),p=new Float32Array(lookup.length*3),ref=new Float32Array(p.length),group={id,p,lookup};
 function reference(){for(let i=0;i<lookup.length;i++)lookup[i].m.referenceP[lookup[i].i].clone().divideScalar(unit).toArray(ref,3*i);}
 reference();
 const skin=skinObstacle(barrier),trialSkin={...skin,project:()=>false};
 let active=false,initialized=false,previous=null,lastBody=null,bodySurface=null,report=null,acceptedSweeps=null;
 const originalLabels=new Map(items.map(it=>[it,it.labels])),acceptedGoals=new WeakMap(),restoreRender=new Map();
 const publish=()=>{for(let i=0;i<lookup.length;i++)lookup[i].m.p[lookup[i].i].clone().divideScalar(unit).toArray(p,3*i);sim.contact15.live.set(id,{p,seen:sim.contact15.clock});};
 function output(){
   const dense=result.denseOutput();
   for(const q of dense){
     if(q.missing.length)throw new FitGeometryError('Incomplete native fitted material address',{missing:q.missing.length});
     const geo=q.it.o.geometry;
     if(!active){const recipe=recipes.get(q.it);restoreRender.set(q.it,installRefinedRenderAttributes(geo,recipe.refined,q.p.length));barrier.replacePattern(q.it,q.faces);q.it.labels=q.labels;}
     const target=geo.attributes.position;
     for(const [i,v] of q.p.entries()){v.toArray(target.array,3*i);if(q.it.freeWorld&&3*i+2<q.it.freeWorld.length)v.clone().divideScalar(unit).toArray(q.it.freeWorld,3*i);}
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
 function* stepTrial(dt,fit,anchored){
   const saved=meshes.map(m=>({m,p:m.p.map(v=>v.clone()),prev:m.prev.map(v=>v.clone()),referenceP:m.referenceP,step:m.stepSeconds})),oldFit=metric.fit;
   const old=()=>{metric.set(oldFit,{initial:true});for(const q of saved){for(let i=0;i<q.p.length;i++){q.m.p[i].copy(q.p[i]);q.m.prev[i].copy(q.prev[i]);}q.m.stepSeconds=q.step;}reference();};
   try{
     const changed=!same(metric.fit,fit);
     if(changed){metric.set(fit);reference();}

     const coupledContact=initialized||anchored;
     const actualTrial=coupledContact?{id:"resident-material",project:()=>false,projectTrial:(p,old,m,i)=>result.projectDenseNode(m,i,p,old,skin)}:trialSkin;
     const shapes=[actualTrial],handles=[],actuated=[];
     handContact(sim.contact15,[group],shapes,handles,(hit,h,initial)=>{
       const key=h.id+":"+h.binding.f.join(",");
       h.origin=(acceptedGoals.get(hit)?.get(key)??initial??h.goal).clone();
       actuated.push({hit,key,goal:h.goal.clone()});
     });
     bodySurface=posedBodySurface(sim,[],material,lastBody,bodySurface);
     const profile={},clearance=material.thickness*.5,orient=(p,n)=>{const c=p[0].clone().add(p[1]).add(p[2]).multiplyScalar(1/3),plus=c.clone().addScaledVector(n,clearance),minus=c.clone().addScaledVector(n,-clearance),a=plus.clone(),b=minus.clone();skin.project(a,a);skin.project(b,b);if(a.clone().sub(plus).dot(n)<-b.clone().sub(minus).dot(n))n.negate();return n;};
     const occupancy=q=>{const p=q.clone();return skin.project(p,q,false)?p.distanceTo(q):0;};
     bindExteriorContact(bodySurface,orient,(q,t)=>{
       const d=occupancy(q);return d>0&&Math.abs(posedSkinWinding(bodySurface,q,t))>.5&&(t!==1||!exteriorPathWitness(bodySurface,q,clearance));
     });
     const materialFeasibility=(previousDense=null,previousExterior=false)=>{
       const dense=result.contactSurfaces(previousDense??result.denseOutput()),a=staticMaterialContactRows(dense,bodySurface,clearance,orient),b=signedMaterialContactRows(dense,bodySurface,clearance,orient,occupancy,{verifyExterior:true,previousExterior});
       return {intersections:a.intersections,inside:b.inside,maxInsideM:b.maxInsideM,uncertain:b.uncertain,exteriorVerified:b.exteriorVerified,continuityVerified:b.continuityVerified,materialPathVerified:b.materialPathVerified,disputed:b.disputed,rows:a.rows.concat(b.rows)};
     };
     let repairDressing=null;
     if(!initialized){
       profile.initialSupport=supportFittedConstruction(result,sim,supportRing,dt,bodySurface);
       if(sim.pairedFittedObserver){
         const current=result.contactSurfaces(result.denseOutput()),body=materialFeasibility(),shell=staticSelfIntersections(meshes),dense=staticSelfIntersections(current);
         const bySurface=current.map(s=>{const a=staticMaterialContactRows([s],bodySurface,clearance,orient),b=signedMaterialContactRows([s],bodySurface,clearance,orient,occupancy,{verifyExterior:true});return {id:s.id,intersections:a.intersections,inside:b.inside,exteriorVerified:b.exteriorVerified,maxInsideM:b.maxInsideM,winding:b.rows.flatMap(row=>(row.sources??[]).map(v=>({i:v.i,w:posedSkinWinding(bodySurface,s.p[s.used.indexOf(v.i)])}))),vertices:[...new Set([...a.rows,...b.rows].flatMap(r=>r.sources??[]).map(v=>v.i))]};});
         const seamGaps=result.seams.filter(s=>s.boundaryJoin).map(s=>materialAttachmentPoint(s.a.binding,meshes.find(m=>m.id===s.a.id).p).distanceTo(materialAttachmentPoint(s.b.binding,meshes.find(m=>m.id===s.b.id).p)));
         sim.pairedFittedObserver({phase:"supportGeometryAudit",support:profile.initialSupport,seamMaxM:Math.max(...seamGaps),seamMeanM:seamGaps.reduce((a,b)=>a+b,0)/seamGaps.length,body:{intersections:body.intersections,inside:body.inside,maxInsideM:body.maxInsideM,bySurface},shell,dense});
       }
     if(sim.pairedFittedObserver){
       const evidence=meshes.map(m=>{
         const side=result.pair.pieces.findIndex(p=>p.m===m);
         if(side<0)return intrinsicMetricAudit(constraints(m));
         const ch=result.pair.charts[side],old=ch.it.o.geometry.userData.garmentPattern??ch.it.o.geometry.index.array;
         let at=0,first=0,native=new Set();
         const address=i=>i%ch.stride===ch.columns?i-ch.columns:i,faceKey=f=>f.map(address).sort((a,b)=>a-b).join(',');
         for(const [,count,n] of ch.it.labels){if(first===ch.first){for(let j=at;j<at+3*count;j+=3)native.add(faceKey(Array.from(old.slice(j,j+3),k=>k-first)));break;}at+=3*count;first+=n;}
         return intrinsicMetricAudit(constraints(m),(i,f)=>{
           const refined=ch.refinement,source=refined?.sourceFaces?.[refined.parents[i]]??f.map(k=>result.pair.coarse[side].sites[k]);
           return native.has(faceKey(source))?'authored':'retessellated';
         });
       });sim.pairedFittedObserver({phase:"supportMetricAudit",split:result.pair.sewn.split,evidence});
     }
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
       const offsets=new Map();let count=0;for(const m of meshes){offsets.set(m,count);count+=m.p.length;}
       const placement=placementSeams(meshes,seams),adjacency={seamAdjacency:placement.adjacency,intrinsicContact:placement.intrinsicContact,collectActive:true};
       let jointPlacement=false;
       const initialFeasibility=(nodes=null,travel=null)=>{
         const startPositions=travel?new Map(meshes.map(m=>[m,m.p.map(p=>p.clone())])):null;
         if(travel){let offset=0;for(const m of meshes)for(let i=0;i<m.p.length;i++){startPositions.get(m)[i].sub(V().fromArray(travel,3*offset));offset++;}}
         const c=materialFeasibility(startPositions?result.denseOutput(startPositions):null,!!startPositions);
         // The first constructed state has no accepted motion yet.
         // Once its actual static geometry is clear, verify the same
         // continuous contact side/clearance that will be used in the
         // first physical interval, with identical endpoints.
         const active=c.intersections||c.inside?[]:denseContactRows(result.contactSurfaces(result.denseOutput(startPositions)),bodySurface,null,null,dt,{collectActive:true});
         const ccd=active.filter(r=>r.depth>1e-8);
         if(ccd.length&&sim.pairedFittedObserver){
           const source=new Map([...bodySurface.global].map(([x,i])=>[i,x])),ranges=[];let off=0;
           for(const [it,n] of sim.fabric.base){let beginning=off;for(const [label,,count] of it.labels??[]){ranges.push({from:beginning,to:beginning+count,label,it:it.id});beginning+=count;}off+=n;}
           const summary=ccd.map(r=>{
             const ids=r.bodyFeatureIds??[],labels=ids.map(i=>{const j=source.get(i);const q=ranges.find(x=>j>=x.from&&j<x.to);return q?q.it+"/"+q.label:null;});
             const p=ids.map(i=>bodySurface.p[i]),center=p.reduce((a,v)=>a.add(v),V()).divideScalar(p.length||1);
             let n=p.length===3?p[1].clone().sub(p[0]).cross(p[2].clone().sub(p[0])).normalize():bodySurface.exteriorContactNormal(ids,0);
             const probe=[];
             if(n?.lengthSq())for(const distance of [clearance,clearance*2,clearance*4,clearance*8]){
               const a=center.clone().addScaledVector(n,distance),b=center.clone().addScaledVector(n,-distance),x=a.clone(),y=b.clone();skin.project(x,a,false);skin.project(y,b,false);probe.push([distance,x.distanceTo(a),y.distanceTo(b),x.clone().sub(a).dot(n),y.clone().sub(b).dot(n)]);
             }
             const rays=bodyUnionRayAudit(bodySurface,ids,0,orient)?.map(ray=>ray&&({distanceM:ray.distanceM,dot:ray.dot,labels:ray.face.map(i=>{const j=source.get(i),q=ranges.find(x=>j>=x.from&&j<x.to);return q?q.it+"/"+q.label:null;})}));
             const winding=n?.lengthSq()?[clearance,clearance*2,clearance*4].map(d=>[d,posedSkinWinding(bodySurface,center.clone().addScaledVector(n,d),0),posedSkinWinding(bodySurface,center.clone().addScaledVector(n,-d),0)]):null;
             return {labels,depth:r.depth,initialSeparation:r.initialSeparation,probe,rays,winding};
           });
           sim.pairedFittedObserver({phase:"bodyExteriorAudit",summary});
         }
         if(!c.intersections&&!c.inside&&!jointPlacement){
           const shellAudit=staticSelfIntersections(meshes),denseAudit=staticSelfIntersections(result.contactSurfaces(result.denseOutput()));
           sim.pairedFittedObserver?.({phase:"actualSelfIntersection",shell:shellAudit,dense:denseAudit});
           jointPlacement=true;
         }
         const selfRows=[],geometrySites=new Set();let selfProper=0,selfAmbiguous=0,swept=active.filter(r=>r.initialSeparation>=0&&r.target-r.depth<0).length;
         if(jointPlacement){
           const actualShell=staticSelfIntersections(coarseMaterialSurfaces(meshes),{witnesses:true}),actualDense=staticSelfIntersections(result.contactSurfaces(result.denseOutput()),{witnesses:true});
           selfProper=actualShell.proper+actualDense.proper;selfAmbiguous=actualShell.ambiguous+actualDense.ambiguous;selfRows.push(...actualShell.rows,...actualDense.rows);
           const savedPrevious=meshes.map(m=>m.prev.map(p=>p.clone()));
           for(const m of meshes)for(let i=0;i<m.p.length;i++)m.prev[i].copy(startPositions?.get(m)[i]??m.p[i]);
           let self;
           // Each accepted assembly increment changes actual t=0 geometry.
           // Touching normals/barycentric weights are cacheable only
           // inside one invariant start geometry, never across these
           // independently reconstructed material placement queries.
           try{self=softContacts(meshes,constraints,dt,undefined,{...adjacency},undefined,true);}
           finally{for(const [j,m] of meshes.entries())for(let i=0;i<m.p.length;i++)m.prev[i].copy(savedPrevious[j][i]);}
           swept+=self.witnesses.filter(h=>h.initialSeparation>=0&&h.target-h.depth<0).length;
           sim.pairedFittedObserver?.({phase:"intrinsicSelfContactAudit",skipped:self.intrinsicLocal??0,...intrinsicContactAudit(meshes,seams,self.witnesses)});
           if(sim.pairedFittedDetailedContactAudit){
             const graph=intrinsicContactGraph(meshes,seams);const localized=self.witnesses.filter(h=>h.depth>1e-8&&h.a!==h.b).map(h=>({intrinsicUpperM:graph.witness(h,.03),a:h.a.id,b:h.b.id,aUV:h.aIds.map((i,j)=>({uv:h.a.uv[i],w:h.weights[j],i})),bUV:h.bIds.map((i,j)=>({uv:h.b.uv[i],w:h.weights[h.aIds.length+j],i})),depth:h.depth,target:h.target,
               normal:h.normal.toArray(),axisCos:h.normal.dot(result.assemblyFrame?.axis??preliminary.assemblyFrame.axis),surfaceSeparation:h.initialSeparation}));
             const map=seams.filter(h=>h.boundaryJoin&&h.a.id!==h.b.id&&h.a.id.startsWith("Short/216")&&h.b.id.startsWith("Short/712")).map(h=>({a:h.a.binding.f.map((i,j)=>({uv:meshes.find(m=>m.id===h.a.id).uv[i],w:h.a.binding.w[j]})).filter(x=>x.w),b:h.b.binding.f.map((i,j)=>({uv:meshes.find(m=>m.id===h.b.id).uv[i],w:h.b.binding.w[j]})).filter(x=>x.w)}));
             sim.pairedFittedObserver({phase:"localizedCrossPanelContact",localized,map});
           }
           for(const hit of self.witnesses){
             // A shared sewn boundary is not a free independent leg
             // coordinate. During construction, test movement of the
             // actual incident off-seam material first, without moving
             // the matching seam curve or changing reference metric.
             if(hit.depth>1e-8&&hit.a!==hit.b&&result.pair.pieces.some(p=>p.m===hit.a)&&result.pair.pieces.some(p=>p.m===hit.b)){
               for(const [m,ids] of [[hit.a,hit.aIds],[hit.b,hit.bIds]])for(const i of ids)if(m.uv[i]?.[1]<result.pair.sewn.split)geometrySites.add(offsets.get(m)+i);
             }
             const gradient=new Map();
             for(const [m,ids,start] of [[hit.a,hit.aIds,0],[hit.b,hit.bIds,hit.aIds.length]])for(let i=0;i<ids.length;i++){
               const w=hit.weights[start+i],k=offsets.get(m)+ids[i];if(!w)continue;
               if(!gradient.has(k))gradient.set(k,V());gradient.get(k).addScaledVector(hit.normal,w);
             }
             if(gradient.size)selfRows.push({gradient,depth:hit.depth,bodyNormalTravel:0,key:"self:"+hit.a.id+":"+hit.aIds.join(",")+"/"+hit.b.id+":"+hit.bIds.join(",")});
           }
         }
         const selfPositive=selfRows.filter(r=>r.depth>1e-8).length;
         sim.pairedFittedObserver?.({phase:"jointPlacement",intersections:c.intersections,inside:c.inside,continuityVerified:c.continuityVerified,materialPathVerified:c.materialPathVerified,disputed:c.disputed,ccd:ccd.length,self:selfPositive,activeSelf:selfRows.length,selfProper,selfAmbiguous,swept,selfDepthM:selfRows.reduce((a,r)=>Math.max(a,r.depth),0)});
         return {...c,ccd:ccd.length,self:selfPositive,selfProper,selfAmbiguous,swept,priority:c.intersections+c.inside,feasible:!c.intersections&&!c.inside&&!ccd.length&&!selfPositive&&!selfProper&&!swept,rows:c.rows.concat(active,selfRows),geometrySites};
       };
       let contact=initialFeasibility();
       for(let k=0;k<24&&(contact.intersections||contact.inside||contact.ccd||contact.self||contact.selfProper);k++){
         densePasses.push({intersections:contact.intersections,inside:contact.inside,ccd:contact.ccd,self:contact.self,maxInsideM:contact.maxInsideM});
         if(jointPlacement){
           const shells=meshes.map(constraints);for(const shell of shells)beginShell(shell,dt);
           const trial=yield* contactAwareAssemblyProposalSteps(shells,placement.links,()=>connectedMaterialMetric(shells,placement.links,dt,placement.stiffness),initialFeasibility,{trace:x=>sim.pairedFittedObserver?.(x),checkpoint:sim.pairedFittedCheckpoint?x=>sim.pairedFittedCheckpoint({...x,body:bodySurface}):null,batch:!!sim.nativeContactSolver});
           sim.pairedFittedObserver?.({phase:"placementProposal",...trial,displacement:undefined,reactions:undefined});
           if(!trial.accepted)break;
         }else solveMaterialContactRows(meshes,contact.rows,6,dt);
         contact=initialFeasibility();
       }
       densePasses.push({intersections:contact.intersections,inside:contact.inside,ccd:contact.ccd,self:contact.self,maxInsideM:contact.maxInsideM});
       if(contact.intersections||contact.inside||contact.ccd||contact.self||contact.selfProper)throw new FitGeometryError('Unresolved initial fitted material placement',{intersections:contact.intersections,inside:contact.inside,ccd:contact.ccd,self:contact.self,densePasses});
       const rejectDressingTrial=(nodes,travel)=>{
         const start=performance.now(),changed=new Map(),savedPrevious=meshes.map(m=>m.prev.map(p=>p.clone()));
         let global=0;
         for(const m of meshes){
           const sites=new Set();
           for(let i=0;i<m.p.length;i++,global++){
             const d=V().fromArray(travel,3*global);if(d.lengthSq())sites.add(i);
             m.prev[i].copy(m.p[i]).sub(d);
           }
           if(sites.size)changed.set(m,sites);
         }
         let self;
         try{self=softContacts(meshes,constraints,dt,undefined,{...adjacency,collectActive:false,rejectOnlyChanged:changed},undefined,true);}
         finally{for(const [j,m] of meshes.entries())for(let i=0;i<m.p.length;i++)m.prev[i].copy(savedPrevious[j][i]);}
         const rows=[];
         for(const hit of self.witnesses)if(hit.depth>1e-8){
           const gradient=new Map();
           for(const [m,ids,start] of [[hit.a,hit.aIds,0],[hit.b,hit.bIds,hit.aIds.length]])for(let i=0;i<ids.length;i++){
             const w=hit.weights[start+i],k=offsets.get(m)+ids[i];if(!w)continue;
             if(!gradient.has(k))gradient.set(k,V());gradient.get(k).addScaledVector(hit.normal,w);
           }
           if(gradient.size)rows.push({gradient,depth:hit.depth,bodyNormalTravel:0,key:"self:"+hit.a.id+":"+hit.aIds.join(",")+"/"+hit.b.id+":"+hit.bIds.join(",")});
         }
         sim.pairedFittedObserver?.({phase:"dressingRejectOnly",changed:[...changed.values()].reduce((a,b)=>a+b.size,0),rows:rows.length,maxResidualM:rows.reduce((a,r)=>Math.max(a,r.depth),0),elapsedMs:performance.now()-start});
         // No positive receipt here is not an assertion of feasibility.
         return rows.length?{rows,feasible:false,partialRejection:true}:null;
       };
       repairDressing=function*(){return yield* dressMaterialEquilibrium(meshes.map(constraints),placement.links,dt,placement.stiffness,initialFeasibility,{trace:x=>sim.pairedFittedObserver?.(x),checkpoint:sim.pairedFittedCheckpoint?x=>sim.pairedFittedCheckpoint({...x,body:bodySurface}):null,batch:!!sim.nativeContactSolver,rejectOnly:rejectDressingTrial,seamCandidates:()=>[...seamArcDressingCandidates(result.pair,meshes,material.thickness,placement.links),...intrinsicTriangleCandidates(meshes,material.thickness,placement.links)],singleProposal:true});};
       const dressing=yield* repairDressing();
       sim.pairedFittedObserver?.({phase:'dressingEquilibrium',...dressing});
       for(const m of meshes)for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]);
       profile.initialPlacement={before,after:meshes.map(m=>shellEnergy(constraints(m),dt)),passes,densePasses,initialDenseEnergy,dressing};
     }
     // A voluntary body anchor references the actual supported material, not
     // the invalid intersecting authored initialization before contact.
     const handHandleCount=handles.length;
     const fitHandles=()=>{handles.length=handHandleCount;if(anchored)for(const a of result.remaining)if(a.ring)comparisonHandles(a,sim.joints,handles);};
     fitHandles();
     for(const m of meshes){m.integration.globalContactMetric=true;if(sim.pairedFittedMatrixProbe)m.integration.contactMetricProbe=sim.pairedFittedMatrixProbe;if(sim.pairedFittedObserver)m.integration.contactMetricObserver=x=>sim.pairedFittedObserver({phase:"contactMetric",...x});}
     sim.pairedFittedObserver?.({phase:'initialPlacement',...profile});
     if(sim.pairedFittedObserver){
       const evidence=meshes.map(m=>{
         const side=result.pair.pieces.findIndex(p=>p.m===m);
         if(side<0)return intrinsicMetricAudit(constraints(m));
         const ch=result.pair.charts[side],old=ch.it.o.geometry.userData.garmentPattern??ch.it.o.geometry.index.array;
         let at=0,first=0,native=new Set();
         const address=i=>i%ch.stride===ch.columns?i-ch.columns:i,faceKey=f=>f.map(address).sort((a,b)=>a-b).join(',');
         for(const [,count,n] of ch.it.labels){if(first===ch.first){for(let j=at;j<at+3*count;j+=3)native.add(faceKey(Array.from(old.slice(j,j+3),k=>k-first)));break;}at+=3*count;first+=n;}
         return intrinsicMetricAudit(constraints(m),(i,f)=>{
           const refined=ch.refinement,source=refined?.sourceFaces?.[refined.parents[i]]??f.map(k=>result.pair.coarse[side].sites[k]);
           return native.has(faceKey(source))?'authored':'retessellated';
         });
       });sim.pairedFittedObserver({phase:"intrinsicMetricAudit",split:result.pair.sewn.split,evidence});
     }
     const physicalContact=function*(members,h,from,to,stage){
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
           activeRows.push(...c.rows);const b=yield* materialContactSteps(meshes,c.rows,6,h);work+=coarse.workBoundJ+b.workBoundJ;remaining=b.remaining;
           passes.push({rows:c.rows.length,staticIntersections:c.intersections,coarseM:coarse.maxCorrectionM,remainingM:remaining,normalImpulseNs:b.normalImpulseNs+coarse.normalImpulseNs});
           if(c.rows.every(r=>r.depth<=1e-8)&&coarse.maxCorrectionM<=1e-8)break;
         }
         let residual=0;
         if(!previous||stage.final)for(let k=0;k<(stage.final?24:6);k++){const c=stage.final?materialFeasibility():staticMaterialContactRows(result.contactSurfaces(result.denseOutput()),surface,clearance,orient);residual=c.intersections+(c.inside??0);if(!residual)break;activeRows.push(...c.rows);const b=yield* materialContactSteps(meshes,c.rows,6,h);work+=b.workBoundJ;}
         const check=stage.final?materialFeasibility():!previous?staticMaterialContactRows(result.contactSurfaces(result.denseOutput()),surface,clearance,orient):null;
         (profile.physicalContact??=[]).push({from,to,pass:stage.pass,final:stage.final,passes,remainingM:remaining,intersections:check?.intersections,inside:check?.inside,elapsedMs:performance.now()-start});
         result.activateContactRows(activeRows);
         if(energyTrace)sim.pairedFittedObserver({phase:"contact",from,to,stage,before:energyTrace,after:meshes.map(m=>shellEnergy(constraints(m),h).membraneJ),intersections:check?.intersections,inside:check?.inside,rows:activeRows.length});
         return {workBoundJ:work,feasible:!stage.final||!(check?.intersections||check?.inside)};
       }finally{
         for(const [j,m] of meshes.entries())for(let i=0;i<m.p.length;i++)m.prev[i].copy(dynamicStart[j][i]);
         if(startBody){for(let i=0;i<surface.p.length;i++){surface.prev[i].copy(startBody[i]);surface.p[i].copy(endBody[i]);}surface.sweepRevision={};}
       }
     };
     let initialDense=previous??result.denseOutput();
     // Query actual candidate material and continuous swept body
     // geometry without independently moving any physical vertex.
     // The global proposal accepts only the coupled objective and
     // actual feasibility together.
     const globalPhysicalQuery=(members,h,from,to,{endpoint=false,atStart=false}={})=>{
       if(members.length!==meshes.length)throw new FitGeometryError('Disconnected fitted material section');
       const surface=bodySurface,before=endpoint?result.denseOutput():from===0?initialDense:result.denseOutput(new Map(meshes.map(m=>[m,m.prev])));
       let a=null,b=null;
       if(endpoint||from!==0||to!==1){a=surface.prev.map(p=>p.clone());b=surface.p.map(p=>p.clone());for(let i=0;i<surface.p.length;i++){surface.prev[i].lerpVectors(a[i],b[i],endpoint?(atStart?from:to):from);surface.p[i].lerpVectors(a[i],b[i],endpoint&&atStart?from:to);}surface.sweepRevision={};}
       try{
         const dense=result.contactSurfaces(before),staticRows=staticMaterialContactRows(dense,surface,clearance,orient),
           signed=signedMaterialContactRows(dense,surface,clearance,orient,occupancy,{verifyExterior:true});
         // Static crossing is already a physical rejection. Discover
         // continuous witnesses once the candidate is geometrically
         // feasible; an accepted state must pass both exact tests.
         const ccd=staticRows.intersections||signed.inside?[]:denseContactRows(dense,surface,null,null,h,{collectActive:true});
         const rows=ccd.concat(staticRows.rows,signed.rows);
         sim.pairedFittedObserver?.({phase:"globalQuery",from,to,endpoint,atStart,ccd:ccd.length,active:ccd.filter(r=>r.depth<=0).length,initialNegative:ccd.filter(r=>r.initialSeparation<0).length,initialMinM:ccd.reduce((a,r)=>Math.min(a,r.initialSeparation),Infinity),ccdInitial:ccd.filter(r=>r.toi===0).length,endMinM:ccd.reduce((a,r)=>Math.min(a,r.target-r.depth),Infinity),negativeEnd:ccd.filter(r=>r.target-r.depth<0).length,intersections:staticRows.intersections,inside:signed.inside,maxDepthM:rows.reduce((max,r)=>Math.max(max,r.depth),0)});
         return {rows,priority:staticRows.intersections+signed.inside,swept:ccd.filter(r=>r.initialSeparation>=0&&r.target-r.depth<0).length,feasible:!staticRows.intersections&&!signed.inside&&rows.every(r=>r.depth<=1e-8)};
       }finally{if(a){for(let i=0;i<surface.p.length;i++){surface.prev[i].copy(a[i]);surface.p[i].copy(b[i]);}surface.sweepRevision={};}}
     };
     globalPhysicalQuery.batch=!!sim.nativeContactSolver;
     globalPhysicalQuery.trace=sim.pairedFittedObserver?(x=>sim.pairedFittedObserver({phase:"globalMetric",...x})):undefined;
     // Initial placement is actual accepted geometry; physical time is
     // never traded for solver convergence. If the requested complete
     // interval fails, retain that feasible geometry, make another
     // verified material repair, and retry the same interval.
     for(;;){
       const base=repairDressing?meshes.map(m=>({m,p:m.p.map(v=>v.clone()),prev:m.prev.map(v=>v.clone()),step:m.stepSeconds})):null;
       try{
         report=yield* stepClothSteps(meshes,shapes,seams,handles,{dt,passes:!changed&&acceptedSweeps?acceptedSweeps:6,preferIterations:true,profile,physicalContact,physicalContactEachSweep:coupledContact,globalPhysicalQuery,trace:sim.pairedFittedObserver?(t=>sim.pairedFittedObserver({phase:"trial",...t})):undefined});report.profile=profile;
         report.actualEnergy=meshes.map(m=>shellEnergy(constraints(m),m.stepSeconds??dt));
         const final=materialFeasibility(),shellAudit=staticSelfIntersections(coarseMaterialSurfaces(meshes)),denseAudit=staticSelfIntersections(result.contactSurfaces(result.denseOutput()));
         report.rawBodyIntersections=final.intersections;report.signedBodyInside=final.inside;report.rawShellSelf=shellAudit.proper;report.rawDenseSelf=denseAudit.proper;
         // No final physical state may be accepted merely because its
         // solver residual is small. Independently test actual shell and
         // dense garment topology in addition to swept contact receipts.
         sim.pairedFittedObserver?.({phase:"acceptedGeometryAudit",body:final.intersections,inside:final.inside,shell:shellAudit.proper,dense:denseAudit.proper});
         if(final.intersections||final.inside||shellAudit.proper||denseAudit.proper)throw new FitGeometryError('Unresolved fitted material contact',{intersections:final.intersections,shell:shellAudit.proper,dense:denseAudit.proper});
         break;
       }catch(error){
         if(!repairDressing||(!(error instanceof FitGeometryError)&&(!(error instanceof RangeError)||error.message!=='Unresolved cloth energy')))throw error;
         for(const q of base){for(let i=0;i<q.p.length;i++){q.m.p[i].copy(q.p[i]);q.m.prev[i].copy(q.prev[i]);}q.m.stepSeconds=q.step;invalidate(q.m);}
         const next=yield* repairDressing();
         const prior=profile.initialPlacement.dressing;
         profile.initialPlacement.dressing={accepted:prior.accepted+next.accepted,trials:prior.trials+next.trials,initial:prior.initial,final:next.final,reason:next.reason};
         if(!next.accepted)throw error;
         for(const m of meshes)for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]);
         profile.initialPlacement.after=meshes.map(m=>shellEnergy(constraints(m),dt));
         initialDense=result.denseOutput();fitHandles();
         sim.pairedFittedObserver?.({phase:"initialDynamicRepairRetry",requestedSeconds:dt,reason:error.message,dressing:profile.initialPlacement.dressing});
       }
     }
     lastBody=bodySurface.source;initialized=true;output();
     for(const {hit,key,goal} of actuated){if(!acceptedGoals.has(hit))acceptedGoals.set(hit,new Map());acceptedGoals.get(hit).set(key,goal);}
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
     sim.pairedFittedObserver?.({phase:"rejection",report});
     if(active)output();return false;
   }
 }
 function step(dt,fit,anchored){return runPhysicalSync(stepTrial(dt,fit,anchored),sim.pairedFittedMatrixProbe);}
 async function stepAsync(dt,fit,anchored){return runPhysicalAsync(stepTrial(dt,fit,anchored),sim.nativeContactSolver??sim.pairedFittedMatrixProbe);}
 function restore(){
   if(!active)return;
   for(const r of recipes.values()){restoreRender.get(r.it)?.();barrier.replacePattern(r.it,r.original);r.it.labels=originalLabels.get(r.it);}restoreRender.clear();
   const previousPositions=new Map(meshes.map(m=>[m,m.prev]));
   for(const i of result.bindings.keys()){
     const q=result.nativePosition(i),old=result.nativePosition(i,previousPositions);q.clone().divideScalar(unit).toArray(g.p,3*i);
     if(g.v)q.clone().sub(old).divideScalar(unit*(result.bindings.get(i).mesh.stepSeconds??1/45)).toArray(g.v,3*i);
   }
   sim.contact15.live.set(id,{p:g.p,seen:sim.contact15.clock});active=false;
 }
 return {catalog,g,items,group,result,step,stepAsync,publish,binding,restore,get active(){return active},get report(){return report}};
}

// Structural source identity is independent of regenerated native
// group objects, temporary visible indices and changing simulation
// positions. Store an exact copy of the authored metric/source and full
// topology before a rejected candidate is discarded.
export function fittedAdmissionSource(catalog,g,id,copy=false){
 const array=a=>a?(copy?a.slice():a):null;
 const parts=g.parts.map(p=>{
   const it=p.mesh.it;
   return {address:[it.id,p.start,p.i,p.begin,p.count],source:array(it.fitOriginalSource??it.source),pattern:array(it.o.geometry.userData.garmentPattern??it.o.geometry.index?.array)};
 });
 return {key:JSON.stringify([catalog.key??id,parts.map(p=>p.address)]),parts};
}
export function sameFittedAdmissionSource(a,b){
 const exact=(x,y)=>x===y||!!x&&!!y&&x.length===y.length&&x.every((v,i)=>v===y[i]);
 return a.key===b.key&&a.parts.length===b.parts.length&&a.parts.every((p,i)=>{const q=b.parts[i];return exact(p.source,q.source)&&exact(p.pattern,q.pattern);});
}
export function installNativeFittedLower(sim,barrier,supportRing){
 const stretch=sim.weave?.stretch,c=sim.contact15;if(!stretch||!c||!barrier?.replacePattern)return null;
 const native=stretch.step,telemetry={nativeSteps:0,sharedSteps:0};let unsupported=new WeakMap(),article=null,eligible=true,identity=null,fit=[1,1,1],anchored=true,material=null,posture=null,lastReport=null;const failedAdmissions=new Map();
 function release(){article?.restore();article=null;}
 stretch.step=function(body,dt,reset){
   if(article?.active&&eligible&&!reset&&article.catalog.g===article.g&&article.items.every(it=>it.o.visible)){
     const all=this.groups;this.groups=all.filter(q=>q!==article.catalog);
     try{native.call(this,body,dt,reset);}finally{this.groups=all;}
     article.publish();return;
   }
   if(article)release();telemetry.nativeSteps++;return native.call(this,body,dt,reset);
 };
 function rememberFailure(catalog,g,id,report){
   const source=fittedAdmissionSource(catalog,g,id,true),list=failedAdmissions.get(source.key)??[];
   const i=list.findIndex(x=>sameFittedAdmissionSource(x.source,source));
   if(i>=0)list[i]={source,report};else list.push({source,report});
   failedAdmissions.set(source.key,list);
 }
 function accept(accepted){
   if(accepted)telemetry.sharedSteps++;lastReport=article.report;
   if(!accepted&&!article.active){rememberFailure(article.catalog,article.g,article.group.id,lastReport);article.restore();article=null;}
 }
 function findArticle(){
     if(!eligible||!material)return false;
     if(!article)for(const catalog of stretch.groups){
       if(!catalog.awake||!catalog.g)continue;
       const g=catalog.g,id=[...c.live].find(([,v])=>v.p===g.p)?.[0];
       if(!id)continue;
       const source=fittedAdmissionSource(catalog,g,id),failures=failedAdmissions.get(source.key)??[],failed=failures.find(x=>sameFittedAdmissionSource(x.source,source));
       if(c.pointer?.hit?.id===id||['L','R'].some(s=>c.holds?.[s]?.id===id)){
         // Real owner/resident manipulation changes dressing context.
         // The current native grip retains ownership; after release a
         // new physically tested admission is permitted.
         if(failed)failedAdmissions.set(source.key,failures.filter(x=>x!==failed));
         continue;
       }
       if(failed){lastReport=failed.report;continue;}
       const signature=g.parts.map(p=>[p.mesh.it,p.mesh.it.source,p.mesh.it.o.geometry.userData.garmentPattern,p.start,p.begin,p.count]);
       const old=unsupported.get(g);if(old&&old.length===signature.length&&old.every((row,i)=>row.every((v,k)=>v===signature[i][k])))continue;
       try{article=buildNativeFittedGroup(catalog,id,g,sim,barrier,material,identity,fit,supportRing);}
       catch(error){
         if(!(error instanceof FitGeometryError))throw error;
         lastReport={checked:true,rejected:true,reason:error.message,...error.detail};
         rememberFailure(catalog,g,id,lastReport);
       }
       if(article)break;
       // The failed initial article is not a physical state. Preserve
       // the existing native material owner for the same authored
       // article/fit instead of repeating the same cold admission each
       // render frame. A genuine outfit or fit edit reopens admission.
       unsupported.set(g,signature);
     }
     return !!article;
 }
 return {
   prepare({changing=false,identity:next,fit:nextFit,anchored:nextAnchor,material:nextMaterial,posture:nextPosture}){
     if(changing||identity!==next)release();
     if(changing||identity!==next||!same(fit,nextFit)||anchored!==nextAnchor||material!==nextMaterial||posture!==nextPosture){unsupported=new WeakMap();failedAdmissions.clear();lastReport=null;}
     eligible=!changing;identity=next;fit=nextFit;anchored=nextAnchor;material=nextMaterial;posture=nextPosture;
   },
   step(dt){if(!findArticle())return;accept(article.step(dt,fit,anchored));},
   async stepAsync(dt){
     const progress=sim.nativeContactSolver?.progress;
     if(!article)await progress?.('Checking garment material and contact geometry');
     if(!findArticle())return;
     await progress?.('Solving fitted garment material and contact');
     accept(await article.stepAsync(dt,fit,anchored));
   },
   owns:it=>article?.active&&article.items.includes(it),verified:it=>article?.active&&article.items.includes(it)&&article.report?.rawBodyIntersections===0&&!article.report?.rejected,binding:(it,hit)=>article?.binding(it,hit),
   get article(){return article},get report(){return article?.report??lastReport},get telemetry(){return {...telemetry}},release
 };
}
