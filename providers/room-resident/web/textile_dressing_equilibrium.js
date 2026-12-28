// Initial physical dressing is a constrained static potential minimization,
// not a time step or a change to reference geometry. The mass diagonal is
// only a positive numerical regularizer for a local tangent proposal.
import {Vector3} from 'three';
import {assemblyManifold} from './textile_assembly_manifold.js';
import {connectedMaterialMetric,connectedMaterialPotential,relativeContactRows} from './textile_global_step.js';
import {implicitContactMetricSteps} from './textile_contact_metric.js';
const V=()=>new Vector3();
export function restrictedDressingMetric(metric,rows,support){
 const nodes=[...support].sort((a,b)=>a-b),map=new Map(nodes.map((i,j)=>[i,j])),n=nodes.length*3;
 const mass=new Float64Array(n),diag=new Float64Array(n),gradient=new Float64Array(n),terms=[];
 const index=i=>map.has(Math.floor(i/3))?3*map.get(Math.floor(i/3))+i%3:null;
 for(const [j,i] of nodes.entries())for(let a=0;a<3;a++){mass[3*j+a]=metric.mass[3*i+a];diag[3*j+a]=metric.diag[3*i+a];gradient[3*j+a]=metric.gradient[3*i+a];}
 for(const t of metric.terms){
   const idx=[],G=[];for(const [j,k] of t.idx.entries()){const i=index(k);if(i!=null){idx.push(i);G.push(t.G[j]);}}
   if(idx.length)terms.push({...t,idx,G});
 }
 const local=rows.map(r=>({...r,gradient:new Map([...r.gradient].filter(([i])=>map.has(i)).map(([i,v])=>[map.get(i),v]))})).filter(r=>r.gradient.size);
 const expand=x=>{const d=new Float64Array(metric.mass.length);for(const [j,i] of nodes.entries())for(let a=0;a<3;a++)d[3*i+a]=x[3*j+a];return d;};
 return {metric:{mass,diag,gradient,terms},rows:local,expand,nodes};
}
export function* dressMaterialEquilibrium(shells,links,dt,stiffness,query,{trace,checkpoint,batch=false,tolerance=1e-8,rejectOnly=null,seamCandidates=null,qualificationSeamOnly=false,singleProposal=false}={}){
 const nodes=shells.flatMap(s=>s.m.p),zero=new Float64Array(nodes.length*3),potential=()=>connectedMaterialPotential(shells,links,dt,stiffness);
 let state=query(nodes,zero),energy=potential(),accepted=0,trials=0;const initial=energy,history=new Map();
 if(!state.feasible)return {accepted:0,initial,final:energy,reason:'initial material not feasible'};
 if(seamCandidates){
   // Process actual material-arc candidates before local tangent descent.
   // Recompute after each accepted change; never snap a knot or accept
   // geometry from a partial contact certificate.
   const physical=connectedMaterialMetric(shells,links,dt,stiffness,{quasistatic:true});
   const candidates=seamCandidates().map(c=>({...c,predicted:(c.entries?c.entries.reduce((sum,[i,v])=>sum+physical.gradient[i]*v,0):c.direction.reduce((sum,v,i)=>sum+physical.gradient[i]*v,0))/(dt*dt)})).filter(c=>c.predicted<0).sort((a,b)=>a.predicted-b.predicted);
   for(const c of candidates){
     if(c.entries){c.direction=new Float64Array(3*nodes.length);for(const [i,v] of c.entries)c.direction[i]=v;}
     const start=nodes.map(p=>p.clone()),actual=connectedMaterialMetric(shells,links,dt,stiffness,{quasistatic:true}),
       // Closest contact-compatible candidate in actual material mass
       // norm; the real nonlinear constitutive energy remains the
       // acceptance objective. This numerical dressing proposal neither
       // modifies physical mass nor introduces a tether.
       goalMetric={mass:actual.mass,diag:actual.mass.slice(),terms:[],gradient:actual.mass.map((m,i)=>Number.isFinite(m)?-m*c.direction[i]:0)};
     const manifold=assemblyManifold(shells,links,goalMetric,state.rows),desired=new Set();
     for(let i=0;i<nodes.length;i++)if(c.direction[3*i]||c.direction[3*i+1]||c.direction[3*i+2])desired.add(manifold.map?.[i]??i);
     const known=new Map(state.rows.filter(r=>r.key).map(r=>[r.key,r])),anonymous=state.rows.filter(r=>!r.key),discovered=new Set(),alternatives=[c.direction];
     function attempt(direction,fraction){
       const travel=direction.map(v=>v*fraction);
       if(!travel.some((v,i)=>start[Math.floor(i/3)].getComponent(i%3)+v!==start[Math.floor(i/3)].getComponent(i%3)))return {terminal:true};
       for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]).add(V().fromArray(travel,3*i));
       const after=potential();trials++;
       if(fraction===1)trace?.({phase:"dressingSeamCandidate",parentAffine:!!c.parentAffine,intrinsicTriangle:!!c.intrinsicTriangle,meshId:c.meshId,face:c.face,predictedJ:c.predicted,knot:c.knot,fanNodes:c.fanNodes??0,contactRows:discovered.size,beforeJ:energy,afterJ:after,maxMoveM:nodes.reduce((a,p,i)=>Math.max(a,p.distanceTo(start[i])),0)});
       let newRows=[];
       if(Number.isFinite(after)&&after<energy-tolerance){
         const sweep=rejectOnly?.(nodes,travel)??query(nodes,travel);
         const next=sweep.feasible&&!sweep.priority&&!sweep.selfProper&&!sweep.swept?query(nodes,zero):sweep;
         if(sweep.feasible&&!sweep.priority&&!sweep.selfProper&&!sweep.swept&&next.feasible&&!next.priority&&!next.selfProper&&!next.swept){
           const maxMove=nodes.reduce((a,p,i)=>Math.max(a,p.distanceTo(start[i])),0);
           trace?.({phase:"dressingSeamArcAccepted",knot:c.knot,fanNodes:c.fanNodes??0,parentAffine:!!c.parentAffine,intrinsicTriangle:!!c.intrinsicTriangle,meshId:c.meshId,face:c.face,predictedJ:c.predicted,controls:c.controls,materialSpanM:c.materialSpanM,moveM:maxMove,beforeJ:energy,afterJ:after,maxResidualM:next.rows.reduce((a,r)=>Math.max(a,r.depth),0),fraction,contactRows:discovered.size});
           state=next;energy=after;accepted++;checkpoint?.({phase:"dressingAccepted",nodes,shells,links,state,energy});return {accepted:true};
         }
         // A nonlinear endpoint witness and a swept witness can share
         // the same primitive ID but impose different inequalities. Retain
         // both actual constraints. Revisit an existing row if the current
         // geometric linearization materially changes its clearance,
         // rather than permanently freezing the first tangent.
         const phase=next===sweep?"sweep":"endpoint";
         newRows=relativeContactRows(next.rows.filter(r=>r.depth>tolerance),travel).map(r=>({...r,key:r.key?phase+":"+r.key:r.key})).filter(r=>{
           if(!r.key)return false;const prior=known.get(r.key);if(!prior)return true;
           let changed=Math.abs(r.depth-prior.depth);
           for(const i of new Set([...r.gradient.keys(),...prior.gradient.keys()])){
             const a=r.gradient.get(i)??V(),b=prior.gradient.get(i)??V();
             changed+=Math.abs(a.clone().sub(b).dot(V().fromArray(travel,3*i)));
           }
           return changed>tolerance;
         });
       }
       for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]);
       return {newRows,terminal:Math.abs(after-energy)<tolerance};
     }
     // Make the contact-coupled seam correction at the same exact
     // starting state. New witnesses add their real material degrees of
     // freedom, so neighboring blocking cloth can travel too.
     let direction=c.direction;
     for(;;){
       const r=attempt(direction,1);if(r.accepted||r.terminal||!r.newRows?.length)break;
       for(const row of r.newRows){known.set(row.key,row);discovered.add(row.key);}
       const current=assemblyManifold(shells,links,goalMetric,[...known.values(),...anonymous]),support=new Set(desired);
       for(const row of current.rows)for(const i of row.gradient.keys())support.add(i);
       const local=restrictedDressingMetric(current.metric,current.rows,support),solve=yield* implicitContactMetricSteps([local.metric],local.rows,24,tolerance,trace,{batch});
       if(!solve.accepted)break;
       const corrected=current.expand(local.expand(solve.displacement));
       // Repeated geometric linearizations that no longer change the
       // physical proposal by the query's actual accuracy cannot improve
       // this full-step candidate. Retain its best tested alternative for
       // the independent feasible line search.
       if(alternatives.some(old=>old.every((v,i)=>Math.abs(v-corrected[i])<=tolerance)))break;
       direction=corrected;alternatives.push(direction);
       trace?.({phase:"dressingSeamContactCoupled",rows:discovered.size,support:support.size,trials});
     }
     if(!accepted)for(const direction of alternatives.reverse()){
       for(let fraction=.5;fraction>Number.EPSILON;fraction*=.5){const r=attempt(direction,fraction);if(r.accepted||r.terminal)break;}
       if(accepted)break;
     }
     if(accepted)break;
   }
 }
 if(qualificationSeamOnly)return {accepted,trials,initial,final:energy,reason:"neutral seam candidate qualification"};
 if(singleProposal&&accepted)return {accepted,trials,initial,final:energy,reason:"measured feasible dressing proposal"};
 for(;;){
   const metric=connectedMaterialMetric(shells,links,dt,stiffness,{quasistatic:true}),manifold=assemblyManifold(shells,links,metric,state.rows),m=manifold.metric;
   const seeds=[];
   for(let i=0;i<m.mass.length;i+=3){
     let score=0;for(let a=0;a<3;a++)if(Number.isFinite(m.diag[i+a])&&m.diag[i+a]>0)score+=m.gradient[i+a]**2/m.diag[i+a];
     if(score>2*tolerance*dt*dt)seeds.push([i/3,score]);
   }
   const patches=[],unique=new Set(),incident=new Map();
   for(const t of m.terms){const ids=[...new Set(t.idx.map(i=>Math.floor(i/3)))];for(const i of ids){const near=incident.get(i)??new Set([i]);for(const j of ids)near.add(j);incident.set(i,near);}}
   for(const [seed,score] of seeds){
     const support=incident.get(seed)??new Set([seed]),key=[...support].sort((a,b)=>a-b).join(',');
     if(unique.has(key))continue;unique.add(key);patches.push({seed,support,key,priority:history.get(key)??score/(dt*dt)});
   }
   patches.sort((a,b)=>b.priority-a.priority);
   let progressed=false;const start=nodes.map(p=>p.clone());
   for(const {seed,support:initialSupport,key} of patches){
     const support=new Set(initialSupport);
     const known=new Map(state.rows.filter(r=>r.key).map(r=>[r.key,r])),anonymous=state.rows.filter(r=>!r.key),discovered=new Set(),fallback=[];
     const solveFor=function*(rows){
       const current=assemblyManifold(shells,links,metric,rows),local=restrictedDressingMetric(current.metric,current.rows,support);
       const solve=yield* implicitContactMetricSteps([local.metric],local.rows,24,tolerance,trace,{batch});
       const direction=current.expand(local.expand(solve.displacement)),predicted=direction.reduce((a,x,i)=>a+metric.gradient[i]*x,0);
       return {direction,predicted,local,joins:current.joins};
     };
     function attempt(candidate,fraction,discover){
       const {direction,predicted,local,joins}=candidate,travel=direction.map(v=>v*fraction);
       if(!travel.some((v,i)=>start[Math.floor(i/3)].getComponent(i%3)+v!==start[Math.floor(i/3)].getComponent(i%3)))return {terminal:true};
       for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]).add(V().fromArray(travel,3*i));
       const after=potential();trials++;let newRows=[];
       if(Number.isFinite(after)&&after<energy-tolerance){
         const sweep=rejectOnly?.(nodes,travel)??query(nodes,travel);
         const next=sweep.feasible&&!sweep.priority&&!sweep.selfProper&&!sweep.swept?query(nodes,zero):sweep;
         if(sweep.feasible&&!sweep.priority&&!sweep.selfProper&&!sweep.swept&&next.feasible&&!next.priority&&!next.selfProper&&!next.swept){
           trace?.({phase:'dressingAccepted',accepted:accepted+1,seed,support:local.nodes.length,joins,fraction,trials,beforeJ:energy,afterJ:after,maxResidualM:next.rows.reduce((a,r)=>Math.max(a,r.depth),0),predictedJ:-predicted*fraction/(dt*dt)});
           history.set(key,energy-after);state=next;energy=after;accepted++;progressed=true;checkpoint?.({phase:'dressingAccepted',nodes,shells,links,state,energy});return {accepted:true};
         }
         if(discover)newRows=relativeContactRows(next.rows.filter(r=>r.depth>tolerance),travel).filter(r=>r.key&&!discovered.has(r.key));
       }
       for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]);
       return {newRows};
     }
     // Discover actual new topological contact witnesses on rejected
     // full candidate; relinearize them at the same starting geometry.
     for(;;){
       const candidate=yield* solveFor([...known.values(),...anonymous]);if(!(candidate.predicted<0))break;
       fallback.push(candidate);
       const r=attempt(candidate,1,true);if(r.accepted||r.terminal)break;
       if(!r.newRows.length)break;
       for(const row of r.newRows){
         known.set(row.key,row);discovered.add(row.key);
         for(const i of row.gradient.keys()){
           const j=manifold.map?.[i]??i;
           for(const k of incident.get(j)??[j])support.add(k);
         }
       }
       trace?.({phase:"dressingRelinearized",seed,rows:r.newRows.length,witnesses:discovered.size,support:support.size,trials});
     }
     // A conflicting local active-set restriction must not erase the
     // actual descent candidates already generated by the material.
     if(!progressed)for(const candidate of fallback.reverse()){
       for(let fraction=.5;fraction>Number.EPSILON&&-candidate.predicted*fraction/(dt*dt)>=tolerance;fraction*=.5){
         const r=attempt(candidate,fraction,false);if(r.accepted||r.terminal)break;
       }
       if(progressed)break;
     }
     if(progressed)break;history.set(key,0);
   }
   if(singleProposal&&progressed)return {accepted,trials,initial,final:energy,reason:'measured feasible dressing proposal'};
   if(!progressed)return {accepted,trials,initial,final:energy,reason:'no measured local feasible energy descent'};
 }
}
