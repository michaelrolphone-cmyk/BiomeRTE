// Exact local restrictions of the existing material tangent. Adjacent
// active thickness witnesses must be solved together when their
// one-ring physical coordinates overlap, rather than on independent
// diagonals. Outside a patch the candidate displacement is zero only
// for this construction iteration; there are no persistent anchors.
import {Vector3} from 'three';
import {implicitContactMetricSteps} from './textile_contact_metric.js';
import {runPhysicalSync} from './textile_async.js';
export function* contactPatchDirectionSteps(metric,rows,{sweeps=24,tolerance=1e-8,allowed=null,batch=false}={}){
 if(allowed)rows=rows.map(r=>({...r,gradient:new Map([...r.gradient].filter(([i])=>allowed.has(i)))})).filter(r=>r.gradient.size);
 const active=rows.filter(r=>r.depth>tolerance&&r.gradient.size);
 const patches=active.map(row=>({rows:[row],support:new Set(row.gradient.keys())}));
 // Include the actual incident element coordinates in each patch.
 for(const patch of patches){
   const seed=new Set(patch.support);
   for(const term of metric.terms)if(term.idx.some(i=>seed.has(Math.floor(i/3))))for(const i of term.idx)if(!allowed||allowed.has(Math.floor(i/3)))patch.support.add(Math.floor(i/3));
 }
 for(let i=0;i<patches.length;i++)for(let j=i+1;j<patches.length;){
   if([...patches[j].support].some(k=>patches[i].support.has(k))||rows.some(row=>[...row.gradient.keys()].some(k=>patches[i].support.has(k))&&[...row.gradient.keys()].some(k=>patches[j].support.has(k)))){
     for(const k of patches[j].support)patches[i].support.add(k);patches[i].rows.push(...patches[j].rows);patches.splice(j,1);j=i+1;
   }else j++;
 }
 const directions=[];
 for(const patch of patches){
   const ids=[...patch.support].sort((a,b)=>a-b),map=new Map(ids.map((k,i)=>[k,i])),n=3*ids.length,mass=new Float64Array(n),diag=new Float64Array(n),gradient=new Float64Array(n),terms=[];
   const index=k=>{const a=map.get(Math.floor(k/3));return a==null?null:3*a+k%3;};
   for(const [j,i] of ids.entries())for(let a=0;a<3;a++){mass[3*j+a]=metric.mass[3*i+a];diag[3*j+a]=metric.diag[3*i+a];}
   for(const t of metric.terms){const idx=[],G=[];for(const [j,k] of t.idx.entries()){const i=index(k);if(i!=null){idx.push(i);G.push(t.G[j]);}}if(idx.length)terms.push({...t,idx,G});}
   const local=rows.filter(row=>[...row.gradient.keys()].some(k=>patch.support.has(k))).map(row=>{const g=new Map();for(const [i,v] of row.gradient){const j=map.get(i);if(j!=null)g.set(j,v.clone());}return {...row,gradient:g};});
   const result=yield* implicitContactMetricSteps([{mass,diag,gradient,terms}],local,sweeps,tolerance,undefined,{batch,stagnationCheck:true});const direction=new Float64Array(metric.mass.length);
   for(const [j,i] of ids.entries())for(let a=0;a<3;a++)direction[3*i+a]=result.displacement[3*j+a];
   directions.push({direction,rows:local.length,positive:patch.rows.length,maxDepth:patch.rows.reduce((m,r)=>Math.max(m,r.depth),0),nodes:ids.length,remaining:result.remaining});
 }
 return directions;
}

export function contactPatchDirections(metric,rows,options){return runPhysicalSync(contactPatchDirectionSteps(metric,rows,options));}
