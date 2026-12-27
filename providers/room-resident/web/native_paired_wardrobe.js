// Native lower-garment ownership adapter. The exact authored branch and
// full dense material recipe consume the same shared textile shell; the
// original mechanism is used only for genuine garment transfer or for an
// article whose source does not specify a paired sewn branch.
import {Vector3} from 'three';
import {authoredPiece,sewnBranchPattern,structuredDenseCharts,transferStructuredTrim,supportSewnWaist,supportSewnLegs,associateSewnLegs,skinObstacle,projectSkin,settlePlacementSteps,fitPiece,handContact,comparisonHandles,FitGeometryError} from './wardrobe_textiles.js';
import {constraints,invalidate,stepClothSteps} from './textile_physics.js';
import {runPhysicalSync,runScene} from './textile_async.js';
import {shellEnergy} from './textile_shell.js';
import {kinematicSurfaceContacts} from './textile_contact.js';
import {posedBodySurface} from './textile_kinematic_surface.js';
import {structuredDenseSurface,denseContactRows,solveBoundContactRows,boundContactGradient} from './textile_bound_contact.js';
import {staticMaterialContactRows,signedMaterialContactRows,staticSelfIntersections,coarseMaterialSurfaces} from './textile_static_contact.js';
const unit=.0024,V=(...x)=>new Vector3(...x);
const point=(m,i)=>({id:m.id,binding:{f:[i],w:[1]}});
const same=(a,b)=>a.every((x,i)=>x===b[i]);

function physicalSource(g,material,identity){
 let width=0;
 for(let i=0;i<g.dist.length;i+=5)if(g.dist[i+1]===0&&g.dist[i+3]===g.dist[3]){width=g.dist[i]/3+1;break;}
 if(!(width>=3&&g.nl%width===0))return null;
 const sourcePairs=Array.from({length:g.sewn.length/4},(_,i)=>[g.sewn[4*i]/3,g.sewn[4*i+1]/3]);
 const chart=sewnBranchPattern(width,g.nl/width,sourcePairs);
 if(!chart)return null;
 const source=Array.from({length:g.p.length/3},(_,i)=>V().fromArray(g.P,3*i).multiplyScalar(unit));
 for(let i=g.nl;i<source.length;i++)source[i].x*=-1;
 const sourcePose=Array.from({length:g.p.length/3},(_,i)=>V().fromArray(g.p,3*i).multiplyScalar(unit));
 const merge=points=>chart.classes.map(ids=>ids.reduce((q,i)=>q.add(points[i]),V()).divideScalar(ids.length));
 const piece=authoredPiece(identity,material,merge(source),{...chart,integration:{shell:'projected-native'}},merge(sourcePose)),m=piece.m;
 piece.slot='bottom';
 const seams=[];
 for(let i=0;i<g.sewn.length;i+=4){
   const a=chart.map[g.sewn[i]/3],b=chart.map[g.sewn[i+1]/3];
   if(a!=null&&b!=null&&a!==b)seams.push({a:point(m,a),b:point(m,b),slack:g.sewn[i+2]*unit});
 }
 return {chart,piece,m,seams,sourcePose};
}

function recipeFor(part,chart,m){
 const it=part.it,geo=it.o.geometry,dense=structuredDenseCharts(null,part,chart,m.referenceP);
 if(!dense)return null;
 const original=Array.from(geo.userData.garmentPattern??geo.index.array),faces=[],labels=[];
 let at=0,first=0;
 for(const [label,count,n] of it.labels){
   const side=dense.leg.findIndex(ch=>ch.first===first&&ch.count===n);
   if(side<0){faces.push(...original.slice(at,at+3*count));labels.push([label,count,n]);}
   else{
     const f=dense.sewn.panels[side].pattern.faces;
     for(const row of f)faces.push(...row.map(i=>first+i));
     labels.push([label,f.length,n]);
   }
   at+=count*3;first+=n;
 }
 const originalDense=geo.attributes.position.array.slice(),originalLabels=it.labels;
 const nativePart={...part,id:part.id.slice(),w:part.w.slice(),data:part.data?.slice()};
 return {it,dense,faces,labels,original,originalLabels,originalDense,nativePart};
}

export function buildNativeStructuredGroup(g,sim,barrier,supportRing,material,identity,initialFit=[1,1,1]){
 const built=physicalSource(g,material,identity);if(!built)return null;
 const {chart,piece,m,seams,sourcePose}=built;
 const recipes=g.panels.map(p=>recipeFor(p,chart,m));if(recipes.some(x=>!x))return null;
 const p=new Float32Array(m.p.length*3),ref=new Float32Array(p.length);
 for(let i=0;i<m.p.length;i++)m.referenceP[i].clone().divideScalar(unit).toArray(ref,3*i);
 const group={id:'pants',p,lookup:m.p.map((_,i)=>({m,i}))};
 const skin=skinObstacle(barrier),items=recipes.map(r=>r.it),association=associateSewnLegs(m,chart,sim);
 let initialized=false,active=false,report=null,factors=initialFit.slice(),lastBody=null,bodySurface=null;
 const publish=()=>{for(let i=0;i<m.p.length;i++)m.p[i].clone().divideScalar(unit).toArray(p,3*i);sim.contact15.live.set(group.id,{p,seen:sim.contact15.clock});};
 function output(){
   for(const r of recipes){
     const geo=r.it.o.geometry,target=geo.attributes.position;
     if(!active){barrier.replacePattern(r.it,r.faces);r.it.labels=r.labels;}
     const write=(i,q)=>{q.toArray(target.array,3*i);if(r.it.freeWorld)q.clone().divideScalar(unit).toArray(r.it.freeWorld,3*i);};
     transferStructuredTrim(r.dense,r.nativePart,chart,m.p,sourcePose,r.originalDense,write);
     for(let side=0;side<2;side++){
       const ch=r.dense.leg[side];r.dense.bound[side].draw(m.p,(i,q)=>write(i+ch.first,q));
     }
     r.lastDense=target.array.slice();
     target.needsUpdate=true;geo.boundingBox=geo.boundingSphere=null;geo.computeVertexNormals();
   }
   active=true;publish();
 }
 function binding(item,hit){
   const r=recipes.find(q=>q.it===item);if(!r)return null;
   const weights=new Map(),bary=hit.barycoord?.toArray()??[1/3,1/3,1/3];
   const add=(k,w)=>{if(k!=null&&w)weights.set(k,(weights.get(k)??0)+w);};
   for(const [j,v] of [hit.face.a,hit.face.b,hit.face.c].entries()){
     const side=r.dense.leg.findIndex(ch=>v>=ch.first&&v<ch.first+ch.count);
     if(side>=0){
       const ch=r.dense.leg[side],b=r.dense.bound[side].bindings.get(v-ch.first);
       if(b)for(let i=0;i<b.f.length;i++)add(b.f[i],b.weights[i]*bary[j]);
     }else for(let i=16*v;i<16*(v+1);i++){
       const native=r.nativePart.id[i]/3;
       let k=chart.map[native];
       if(k==null&&native>=0&&native<chart.sourceCount){
         const one=chart.sourceCount/2,width=chart.periodU,q=native%one,row=Math.floor(q/width),c=q%width,{lo,hi}=chart.branch;
         k=chart.map[(native>=one?one:0)+row*width+(c-lo<=hi-c?lo:hi)];
       }
       add(k,r.nativePart.w[i]*bary[j]);
     }
   }
   let k=null,best=0;for(const [i,w] of weights)if(w>best){k=i;best=w;}
   return k==null?null:{k:3*k,ref};
 }
 function* stepTrial(dt,fit,anchored,shouldYield){
   const saved={p:m.p.map(v=>v.clone()),prev:m.prev.map(v=>v.clone()),referenceP:m.referenceP,factors:piece.factors,fit:factors.slice(),support:piece.support,step:m.stepSeconds};
   const old=()=>{for(let i=0;i<m.p.length;i++){m.p[i].copy(saved.p[i]);m.prev[i].copy(saved.prev[i]);}if(m.referenceP!==saved.referenceP){m.referenceP=saved.referenceP;invalidate(m);constraints(m).inv=piece.inv.slice();}piece.factors=saved.factors;piece.support=saved.support;factors=saved.fit;m.stepSeconds=saved.step;};
   try{
     const fitChanged=!same(factors,fit);
     if(fitChanged){fitPiece(piece,fit.map((v,i)=>v/initialFit[i]),(p,old)=>skin.project(p,old,false));factors=fit.slice();piece.support=null;}
     const shapes=[skin],handles=[];
     handContact(sim.contact15,[group],shapes,handles);
     if(anchored)comparisonHandles(piece,sim.joints,handles);
     if(!initialized||fitChanged){
       supportSewnLegs(m,chart,sim,supportRing,{items,dt,association});
       supportSewnWaist(m,chart,sim,supportRing,{items,dt});
       m.skinCorrection=projectSkin(m,skin);
       if(shouldYield?.())yield;
     }
     const profile={};
     bodySurface=posedBodySurface(sim,[],material,lastBody,bodySurface);
     if(fitChanged){
       // The owner's external metric edit may move an entire face
       // through the body while its vertices remain clear. Sweep from
       // the actual last accepted material, not the shifted velocity
       // history produced by the fit editor.
       const velocity=m.p.map((p,i)=>p.clone().sub(m.prev[i]));
       for(let i=0;i<m.p.length;i++)m.prev[i].copy(saved.p[i]);
       const surface=bodySurface;
       const reports=[];
       for(let i=0;i<6;i++){reports.push(kinematicSurfaceContacts([m],constraints,surface,dt));if(shouldYield?.())yield;}
       const denseReports=[];
       for(let i=0;i<4;i++){
         const dense=recipes.map(r=>structuredDenseSurface(r,chart,m,sourcePose,r.lastDense??r.originalDense));
         const rows=denseContactRows(dense,surface,chart,m,dt);
         if(!rows.length)break;
         denseReports.push(solveBoundContactRows(m,rows));
         if(shouldYield?.())yield;
       }
       profile.denseContact=denseReports;
       for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]).sub(velocity[i]);
       profile.fitContact=reports.map(r=>({vertexFace:r.vertexFace,edgeEdge:r.edgeEdge,maxCorrectionM:r.maxCorrectionM}));
     }if(!initialized){const at=performance.now();profile.placement=yield* settlePlacementSteps([m],skin,dt,seams,shouldYield);profile.placementMs=performance.now()-at;}
     const physicalContact=initialized?function*(meshes,h,from,to){
       const after=performance.now(),passes=[],surface=bodySurface;let work=0;
       const beforeEnergy=shellEnergy(constraints(m),h);
       const dynamicStart=m.prev.map(p=>p.clone());
       const previous=from===0?recipes.map(r=>r.lastDense??r.originalDense):recipes.map(r=>structuredDenseSurface(r,chart,{...m,p:dynamicStart},sourcePose,r.lastDense??r.originalDense).values.slice());
       if(from===0)for(let i=0;i<m.p.length;i++)m.prev[i].copy(saved.p[i]);
       const startBody=surface.prev.map(p=>p.clone()),endBody=surface.p.map(p=>p.clone());
       if(from!==0||to!==1){
         for(let i=0;i<surface.p.length;i++){surface.prev[i].lerpVectors(startBody[i],endBody[i],from);surface.p[i].lerpVectors(startBody[i],endBody[i],to);}
         surface.sweepRevision={};
       }
       try{for(let i=0;i<10;i++){
         const a=performance.now(),dense=recipes.map((r,k)=>structuredDenseSurface(r,chart,m,sourcePose,previous[k])),b=performance.now();
         const rows=denseContactRows(dense,surface,chart,m,h),e=performance.now();
         const physical=kinematicSurfaceContacts([m],constraints,surface,h),f=performance.now();
         if(!rows.length&&physical.maxCorrectionM<=1e-8)break;
         const denseResult=solveBoundContactRows(m,rows,6,h);
         work+=physical.workBoundJ+denseResult.workBoundJ;
         m.contactEstimate.forceN+=(physical.normalImpulseNs+denseResult.normalImpulseNs)/h;
         passes.push({timing:{dense:b-a,witness:e-b,physical:f-e},dense:denseResult,coarse:{vertexFace:physical.vertexFace,edgeEdge:physical.edgeEdge,maxCorrectionM:physical.maxCorrectionM,workBoundJ:physical.workBoundJ}});
         if(shouldYield?.())yield;
       }}finally{
         // Restore the material interval time origin and posed-body sweep
         // on completion or cancellation of a cooperatively suspended trial.
         for(let i=0;i<m.p.length;i++)m.prev[i].copy(dynamicStart[i]);
         if(from!==0||to!==1){for(let i=0;i<surface.p.length;i++){surface.prev[i].copy(startBody[i]);surface.p[i].copy(endBody[i]);}surface.sweepRevision={};}
       }
       (profile.finalDense??=[]).push({from,to,passes,elapsed:performance.now()-after,before:beforeEnergy,after:shellEnergy(constraints(m),h)});
       return work;
     }:undefined;
     report=yield* stepClothSteps([m],shapes,seams,handles,{dt,preferIterations:true,profile,physicalContact,shouldYield});report.profile=profile;
     const dense=recipes.map(r=>{const surface=structuredDenseSurface(r,chart,m,sourcePose,r.lastDense??r.originalDense);surface.gradient=(i,n)=>boundContactGradient(r,chart,i,m.p,n);return surface;});
     const clearance=m.material.thickness*.5,orient=(p,n)=>{const c=p[0].clone().add(p[1]).add(p[2]).multiplyScalar(1/3),plus=c.clone().addScaledVector(n,clearance),minus=c.clone().addScaledVector(n,-clearance),a=plus.clone(),b=minus.clone();skin.project(a,a);skin.project(b,b);if(a.clone().sub(plus).dot(n)<-b.clone().sub(minus).dot(n))n.negate();return n;};
     report.rawBodyIntersections=staticMaterialContactRows(dense,bodySurface,clearance,orient).intersections;
     if(shouldYield?.())yield;
     // Numerical step success alone cannot establish material custody.
     // The existing native garment stays authoritative whenever this
     // proposed shared article actually crosses the body or itself.
     if(report.rawBodyIntersections)throw new FitGeometryError('Unresolved structured material body contact',{rawBodyIntersections:report.rawBodyIntersections});
     const occupancy=q=>{const x=q.clone();return skin.project(x,q,false)?x.distanceTo(q):0;};
     report.signedBodyInside=signedMaterialContactRows(dense,bodySurface,clearance,orient,occupancy,{verifyExterior:true}).inside;
     if(shouldYield?.())yield;
     report.rawShellSelf=staticSelfIntersections(coarseMaterialSurfaces([m])).proper;
     if(shouldYield?.())yield;
     report.rawDenseSelf=staticSelfIntersections(dense).proper;
     if(report.signedBodyInside||report.rawShellSelf||report.rawDenseSelf)throw new FitGeometryError('Unresolved structured material geometry',{signedBodyInside:report.signedBodyInside,rawShellSelf:report.rawShellSelf,rawDenseSelf:report.rawDenseSelf});
     lastBody=bodySurface.source;
     initialized=true;output();
     // Native sensing and grip receipts reference the same physical nodes.
     const c=sim.contact15;
     for(const side of ['L','R']){const n=m.contactNodes?.['hand'+side]?.size||0;if(n){c.hitCount+=n;c.reports[group.id]=(c.reports[group.id]??0)+n;}}
     c.total+=m.p.length;
     return true;
   }catch(error){
     old();
     if(!(error instanceof FitGeometryError)&&(!(error instanceof RangeError)||!['Nonfinite cloth state','Unresolved cloth energy'].includes(error.message)))throw error;
     report={checked:true,rejected:true,reason:error.message,...error.detail};
     if(active)output();
     return false;
   }
 }
 function restore(){
   if(!active)return;
   for(const r of recipes){barrier.replacePattern(r.it,r.original);r.it.labels=r.originalLabels;}
   // Return the measured physical positions to the original source sites
   // for the existing native transfer mechanism. Removed internal sites
   // are not owned by the active physical garment.
   for(let i=0;i<chart.map.length;i++){const q=chart.map[i];if(q!=null){m.p[q].clone().divideScalar(unit).toArray(g.p,3*i);if(g.v)m.p[q].clone().sub(m.prev[q]).divideScalar(unit*(m.stepSeconds??1/45)).toArray(g.v,3*i);}}
   sim.contact15.live.set(group.id,{p:g.p,seen:sim.contact15.clock});
   active=false;
 }
 const step=(dt,fit,anchored)=>runPhysicalSync(stepTrial(dt,fit,anchored));
 const stepAsync=(dt,fit,anchored,present)=>runScene(check=>stepTrial(dt,fit,anchored,check),present);
 return {g,items,group,piece,chart,recipes,step,stepAsync,publish,binding,restore,get active(){return active},get report(){return report}};
}

// This owned adapter leaves nonpaired patterns, and actual clothing transfer,
// with the existing native mechanism. It suppresses its duplicate physics
// only once a shared physical article has accepted its first interval.
export function installNativePairedLower(sim,barrier,supportRing){
 const pants=sim.weave?.pants,c=sim.contact15;
 if(!pants||!c||!barrier?.replacePattern)return null;
 const native=pants.step;let article=null,eligible=true,identity=null,fit=[1,1,1],anchored=true,material=null,lastReport=null,failedPreparation=null;
 const telemetry={nativeSteps:0,sharedSteps:0};
 const sameValues=(a,b)=>!!a&&!!b&&a.length===b.length&&a.every((v,i)=>v===b[i]);
 function release(){article?.restore();article=null;}
 pants.step=function(body,w,dt,reset){
   if(article?.active&&eligible&&!reset&&article.g===this.current&&article.items.every(it=>it.o.visible)){
     article.publish();return;
   }
   if(article)release();
   telemetry.nativeSteps++;return native.call(this,body,w,dt,reset);
 };
 function findArticle(){
     if(!eligible||!material)return;
     if(!article){
       const g=pants.current;
       if(!g||c.pointer?.hit?.id==='pants'||['L','R'].some(side=>c.holds?.[side]?.id==='pants'))return;
       // No repeated solve of the literally unchanged rejected material
       // and posed surface. A real change of fit, body or native cloth
       // coordinates immediately makes a new physical trial eligible.
       if(failedPreparation?.g===g&&sameValues(failedPreparation.p,g.p)&&sameValues(failedPreparation.body,sim.fabric?.B))return;
       article=buildNativeStructuredGroup(g,sim,barrier,supportRing,material,identity,fit);
     }
     return !!article;
 }
 function accept(accepted){
       if(accepted){telemetry.sharedSteps++;failedPreparation=null;}
       lastReport=article.report;
       if(!accepted&&!article.active){failedPreparation={g:article.g,p:article.g.p.slice(),body:sim.fabric?.B?.slice()};article.restore();article=null;}
 }
 return {
   prepare(options){const {changing=false,identity:next,fit:nextFit,anchored:nextAnchor,material:nextMaterial}=options;
     if(changing||identity!==next){release();failedPreparation=null;}
     if(!same(fit,nextFit)||anchored!==nextAnchor||material!==nextMaterial)failedPreparation=null;
     eligible=!changing;identity=next;fit=nextFit;anchored=nextAnchor;material=nextMaterial;
   },
   step(dt){if(findArticle())accept(article.step(dt,fit,anchored));},
   async stepAsync(dt){
     const progress=sim.nativeContactSolver?.progress;
     await progress?.('Checking structured garment material');
     if(!findArticle())return;
     accept(await article.stepAsync(dt,fit,anchored,()=>progress?.('Structured garment physical step in progress')));
   },
   owns:item=>article?.active&&article.items.includes(item),
   verified:item=>article?.active&&article.items.includes(item)&&article.report?.rawBodyIntersections===0&&article.report?.signedBodyInside===0&&article.report?.rawShellSelf===0&&article.report?.rawDenseSelf===0&&!article.report?.rejected,
   binding:(item,hit)=>article?.binding(item,hit),
   get article(){return article},get report(){return article?.report??lastReport;},get telemetry(){return {...telemetry};},
   release
 };
}
