// Contact-aware construction in the exact matched sewn material manifold.
// A local diagonal material metric selects independent contact motions.
// Every accepted increment must retain actual geometric/swept clearance
// and reduce the true nonlinear thickness residual. No accepted physical
// time interval, source metric change, body pin, or contact tolerance
// relaxation is implied by this initial placement.
import {Vector3} from 'three';
import {assemblyManifold} from './textile_assembly_manifold.js';
import {contactPatchDirectionSteps} from './textile_contact_patch.js';
import {runPhysicalSync} from './textile_async.js';
const V=()=>new Vector3();
export function* contactAwareAssemblyProposalSteps(shells,links,metricFor,query,{tolerance=1e-8,trace,checkpoint=null,batch=false}={}){
 const nodes=shells.flatMap(s=>s.m.p),original=nodes.map(p=>p.clone()),n=3*nodes.length,zero=new Float64Array(n);
 const assess=c=>{const rows=c.rows??[],max=rows.reduce((s,r)=>Math.max(s,r.depth),0);return {rows,max,geometrySites:c.geometrySites,priority:c.priority??0,proper:c.selfProper??0,swept:c.swept??0,violation:rows.reduce((s,r)=>s+Math.max(0,r.depth)**2,0),feasible:c.feasible!==false&&max<=tolerance&&!(c.swept??0)};};
 let state=assess(query(nodes,zero)),accepted=0,trials=0,preferPatch=false;const safeTravel=new Map();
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
   // A contact constraint can need a displacement below the residual
   // tolerance from each of several nodes. Stop only when the actual
   // coordinates cannot represent further motion, not at an
   // individual-coordinate threshold unrelated to the constraint.
   const moves=(direction,fraction)=>direction.some((v,i)=>{const x=start[Math.floor(i/3)].getComponent(i%3);return x+v*fraction!==x;});
   function trust(direction,depth){
     let movement=0;const support=[];
     for(let i=0;i<direction.length;i+=3){const d=Math.hypot(direction[i],direction[i+1],direction[i+2]);if(d>0)support.push(i/3);movement=Math.max(movement,d);}
     const key=support.join(','),proven=safeTravel.get(key)??0,radius=depth+proven;
     // Start at the actual measured thickness residual displacement
     // rather than extrapolating a linear local metric several times
     // beyond that contact geometry. This only sets the next candidate
     // increment; it never caps total movement or final clearance.
     // The exact previously accepted travel on this same actual
     // material support can expand the next trial. A changed support
     // starts conservatively from the current measured deficit again.
     return {movement,key,proven,fraction:movement>radius&&radius>0?radius/movement:1};
   }
   function predictedAt(direction,fraction){
     let violation=0;
     for(const row of state.rows){let d=row.depth;for(const [i,v] of row.gradient)d-=v.dot(V().fromArray(direction,3*i))*fraction;violation+=Math.max(0,d)**2;}
     return state.violation-violation;
   }
   const predicted=(direction,depth)=>predictedAt(direction,trust(direction,depth).fraction);
   function attemptAt(direction,group,label,startTrust,fraction){
     if(moves(direction,fraction)){
       const travel=direction.map(v=>v*fraction);for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]).add(V().fromArray(travel,3*i));
       const sweep=assess(query(nodes,travel));trials++;
       // An accepted construction coordinate is the next actual static
       // base, not the previous swept interval. Recompute all closest
       // features on that endpoint before storing its gradients.
       const c=!sweep.priority&&!sweep.proper&&!sweep.swept?assess(query(nodes,zero)):sweep;
       const descent=c.violation<state.violation-Math.max(Number.MIN_VALUE,32*Number.EPSILON*state.violation);
       if(!sweep.priority&&!sweep.proper&&!sweep.swept&&!c.priority&&!c.proper&&!c.swept&&(c.feasible||descent)){
         trace?.({phase:"incrementalAssembly",method:label,accepted:accepted+1,group,requestedMaxM:startTrust.movement,previousSafeM:startTrust.proven,initialFraction:startTrust.fraction,joins:manifold.joins,fraction,trials,before:{rows:state.rows.length,max:state.max,violation:state.violation},after:{rows:c.rows.length,max:c.max,violation:c.violation,proper:c.proper,swept:c.swept},sweptResidualM:sweep.max});
         const expected=predictedAt(direction,fraction),actual=state.violation-c.violation;state=c;accepted++;safeTravel.set(startTrust.key,startTrust.movement*fraction);preferPatch=label==="coupled-patch"||actual<expected;
         checkpoint?.({phase:"accepted",nodes,shells,links,state});return true;
       }
       trace?.({phase:"incrementalTrial",method:label,group,fraction,initialFraction:startTrust.fraction,requestedMaxM:startTrust.movement,trials,priority:c.priority,proper:c.proper,swept:c.swept,rows:c.rows.length,max:c.max,violation:c.violation});
       for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]);
     }
     return false;
   }
   function lineSearch(direction,group,label,depth=state.max){
     const startTrust=trust(direction,depth);
     for(let fraction=startTrust.fraction;moves(direction,fraction);fraction*=.5)
       if(attemptAt(direction,group,label,startTrust,fraction))return true;
     return false;
   }
   function groupDirection(group){
     const d=new Float64Array(manifold.metric.mass.length);for(const row of group)for(const [i,v] of row.delta)d[i]+=v;return manifold.expand(d);
   }
   function attempt(group){
     if(!group.length)return false;
     if(lineSearch(groupDirection(group),group.length,"independent-local",Math.max(...group.map(r=>r.row.depth))))return true;
     if(group.length>1){const m=Math.ceil(group.length/2);return attempt(group.slice(0,m))||attempt(group.slice(m));}
     return false;
   }
   // A measured rejected full independent patch indicates interacting
   // rows. Solve exact incident material tangent blocks, keeping the
   // full actual nonlinear/swept acceptance below.
   const candidates=groups.map(group=>{const direction=groupDirection(group),depth=Math.max(...group.map(r=>r.row.depth));return {direction,depth,group,label:"independent-local",count:group.length,score:predicted(direction,depth)};});
   if(preferPatch){
     const patches=yield* contactPatchDirectionSteps(manifold.metric,manifold.rows,{tolerance,batch});
     trace?.({phase:"localContactPatches",patches:patches.map(p=>({nodes:p.nodes,rows:p.rows,positive:p.positive,remaining:p.remaining}))});
     for(const patch of patches){const direction=manifold.expand(patch.direction),depth=patch.maxDepth;candidates.push({direction,depth,label:"coupled-patch",count:patch.rows,score:predicted(direction,depth)});}
   }
   // The measured predicted residual decrease prioritizes local
   // candidates, but only actual nonlinear and swept evidence accepts.
   if(state.geometrySites?.size){
     const allowed=new Set([...state.geometrySites].map(i=>manifold.map?.[i]??i));
     const patches=yield* contactPatchDirectionSteps(manifold.metric,manifold.rows,{tolerance,allowed,batch});
     trace?.({phase:"localSewnConstruction",nodes:allowed.size,patches:patches.map(p=>({nodes:p.nodes,rows:p.rows,positive:p.positive,remaining:p.remaining}))});
     for(const patch of patches){
       const direction=manifold.expand(patch.direction),depth=patch.maxDepth;
       candidates.push({direction,depth,label:"sewn-construction",count:patch.rows,score:predictedAt(direction,1),fullTrial:true});
     }
   }
   const search=candidates.map(c=>{const startTrust=trust(c.direction,c.depth);if(c.fullTrial)startTrust.fraction=1;return {...c,startTrust,fraction:startTrust.fraction};});
   // Interleave actual trial fractions by predicted material descent.
   // A rejected candidate no longer starves other feasible directions
   // while it repeatedly halves toward a negligible motion.
   while(search.length&&!advanced){
     search.sort((a,b)=>b.score-a.score);const c=search.shift();
     if(attemptAt(c.direction,c.count,c.label,c.startTrust,c.fraction)){advanced=true;break;}
     c.fraction*=.5;
     if(moves(c.direction,c.fraction)){c.score=predictedAt(c.direction,c.fraction);search.push(c);}
   }
   if(!advanced)for(const c of candidates)if(c.group?.length>1){const m=Math.ceil(c.group.length/2);if(attempt(c.group.slice(0,m))||attempt(c.group.slice(m))){advanced=true;break;}}
   if(!advanced)break;
 }
 if(!state.feasible)for(let i=0;i<nodes.length;i++)nodes[i].copy(original[i]);
 return {accepted:state.feasible,iterations:accepted,trials,remaining:state.max,rows:state.rows.length,initial,final:{max:state.max,violation:state.violation,priority:state.priority,proper:state.proper,swept:state.swept}};
}

export function contactAwareAssemblyProposal(shells,links,metricFor,query,options){return runPhysicalSync(contactAwareAssemblyProposalSteps(shells,links,metricFor,query,options));}
