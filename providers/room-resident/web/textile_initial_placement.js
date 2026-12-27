// Contact-aware construction in the exact matched sewn material manifold.
// A local diagonal material metric selects independent contact motions.
// Every accepted increment must retain actual geometric/swept clearance
// and reduce the true nonlinear thickness residual. No accepted physical
// time interval, source metric change, body pin, or contact tolerance
// relaxation is implied by this initial placement.
import {Vector3} from 'three';
import {assemblyManifold} from './textile_assembly_manifold.js';
import {contactPatchDirections} from './textile_contact_patch.js';
const V=()=>new Vector3();
export function contactAwareAssemblyProposal(shells,links,metricFor,query,{tolerance=1e-8,trace,checkpoint=null}={}){
 const nodes=shells.flatMap(s=>s.m.p),original=nodes.map(p=>p.clone()),n=3*nodes.length,zero=new Float64Array(n);
 const assess=c=>{const rows=c.rows??[],max=rows.reduce((s,r)=>Math.max(s,r.depth),0);return {rows,max,priority:c.priority??0,proper:c.selfProper??0,swept:c.swept??0,violation:rows.reduce((s,r)=>s+Math.max(0,r.depth)**2,0),feasible:c.feasible!==false&&max<=tolerance&&!(c.swept??0)};};
 let state=assess(query(nodes,zero)),accepted=0,trials=0,preferPatch=false;
 const saved=checkpoint?.({phase:"initial",nodes,shells,links,state});
 if(saved?.length===nodes.length&&saved.every(p=>p.length===3&&p.every(Number.isFinite))){
   for(const [i,p] of nodes.entries())p.fromArray(saved[i]);const restored=assess(query(nodes,zero));
   if(!restored.priority&&!restored.proper&&!restored.swept&&restored.violation<=state.violation){state=restored;preferPatch=true;trace?.({phase:"assemblyCheckpointRestored",rows:state.rows.length,max:state.max,violation:state.violation});}
   else for(const [i,p] of nodes.entries())p.copy(original[i]);
 }
 const initial={max:state.max,violation:state.violation,rows:state.rows.length};
 function proposedRows(manifold){
   const rows=[];
   for(const row of manifold.rows){
     if(!(row.depth>tolerance))continue;
     const entries=[];let effective=0;
     for(const [i,v] of row.gradient)for(let axis=0;axis<3;axis++){
       const k=3*i+axis,w=v.getComponent(axis),d=manifold.metric.diag[k];if(!w||!(d>0&&Number.isFinite(d)))continue;
       entries.push([k,w/d]);effective+=w*w/d;
     }
     if(effective>0)rows.push({row,delta:entries.map(([k,v])=>[k,v*row.depth/effective]),nodes:new Set(entries.map(([k])=>Math.floor(k/3)))});
   }
   return rows.sort((a,b)=>b.row.depth-a.row.depth);
 }
 function groupRows(rows){
   const groups=[];
   for(const row of rows){let group=groups.find(g=>[...row.nodes].every(i=>!g.nodes.has(i)));if(!group){group={rows:[],nodes:new Set()};groups.push(group);}group.rows.push(row);for(const i of row.nodes)group.nodes.add(i);}
   return groups.map(g=>g.rows);
 }
 while(!state.feasible){
   if(state.priority||state.proper||state.swept)break; // no valid initial manifold
   const metric=metricFor(),manifold=assemblyManifold(shells,links,metric,state.rows),groups=groupRows(proposedRows(manifold));
   const start=nodes.map(p=>p.clone());let advanced=false;
   function lineSearch(direction,group,label){
     let fraction=1;
     while(direction.some(v=>Math.abs(v*fraction)>tolerance)){
       const travel=direction.map(v=>v*fraction);for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]).add(V().fromArray(travel,3*i));
       const c=assess(query(nodes,travel));trials++;
       const descent=c.violation<state.violation-Math.max(tolerance*tolerance,32*Number.EPSILON*state.violation);
       if(!c.priority&&!c.proper&&!c.swept&&(c.feasible||descent)){
         trace?.({phase:"incrementalAssembly",method:label,accepted:accepted+1,group,joins:manifold.joins,fraction,trials,before:{rows:state.rows.length,max:state.max,violation:state.violation},after:{rows:c.rows.length,max:c.max,violation:c.violation,proper:c.proper,swept:c.swept}});
         state=c;accepted++;preferPatch=label==="coupled-patch"||fraction<1;
         checkpoint?.({phase:"accepted",nodes,shells,links,state});return true;
       }
       trace?.({phase:"incrementalTrial",method:label,group,fraction,trials,priority:c.priority,proper:c.proper,swept:c.swept,rows:c.rows.length,max:c.max,violation:c.violation});
       for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]);fraction*=.5;
     }
     return false;
   }
   function attempt(group){
     if(!group.length)return false;
     const d=new Float64Array(manifold.metric.mass.length);for(const row of group)for(const [i,v] of row.delta)d[i]+=v;
     if(lineSearch(manifold.expand(d),group.length,"independent-local"))return true;
     if(group.length>1){const m=Math.ceil(group.length/2);return attempt(group.slice(0,m))||attempt(group.slice(m));}
     return false;
   }
   // A measured rejected full independent patch indicates interacting
   // rows. Solve exact incident material tangent blocks, keeping the
   // full actual nonlinear/swept acceptance below.
   if(preferPatch){
     const patches=contactPatchDirections(manifold.metric,manifold.rows,{tolerance}),d=new Float64Array(manifold.metric.mass.length);
     trace?.({phase:"localContactPatches",patches:patches.map(p=>({nodes:p.nodes,rows:p.rows,remaining:p.remaining}))});
     for(const patch of patches)for(let i=0;i<d.length;i++)d[i]+=patch.direction[i];
     if(patches.length&&lineSearch(manifold.expand(d),patches.reduce((s,p)=>s+p.rows,0),"coupled-patch"))advanced=true;
     else for(const patch of patches)if(lineSearch(manifold.expand(patch.direction),patch.rows,"coupled-patch")){advanced=true;break;}
   }
   if(!advanced)for(const group of groups)if(attempt(group)){advanced=true;break;}
   if(!advanced)break;
 }
 if(!state.feasible)for(let i=0;i<nodes.length;i++)nodes[i].copy(original[i]);
 return {accepted:state.feasible,iterations:accepted,trials,remaining:state.max,rows:state.rows.length,initial,final:{max:state.max,violation:state.violation,priority:state.priority,proper:state.proper,swept:state.swept}};
}
