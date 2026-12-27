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
export function* dressMaterialEquilibrium(shells,links,dt,stiffness,query,{trace,checkpoint,batch=false,tolerance=1e-8,rejectOnly=null}={}){
 const nodes=shells.flatMap(s=>s.m.p),zero=new Float64Array(nodes.length*3),potential=()=>connectedMaterialPotential(shells,links,dt,stiffness);
 let state=query(nodes,zero),energy=potential(),accepted=0,trials=0;const initial=energy,history=new Map();
 if(!state.feasible)return {accepted:0,initial,final:energy,reason:'initial material not feasible'};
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
   if(!progressed)return {accepted,trials,initial,final:energy,reason:'no measured local feasible energy descent'};
 }
}
