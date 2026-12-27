import {assemblyManifold} from './textile_assembly_manifold.js';
// Global implicit proposal for connected cloth. Constitutive energy,
// inertia, actual elastic attachments and the physical contact constraints
// are evaluated on the same material coordinates. No independent
// post-projection is accepted merely because a different energy fell.
import {Vector3} from 'three';
import {materialAttachmentPoint,materialAttachmentGradient} from './textile_attachment_geometry.js';
import {implicitContactMetric,implicitMaterialObjective,shellEnergy} from './textile_shell.js';
import {implicitContactMetricSteps} from './textile_contact_metric.js';
const V=(...x)=>new Vector3(...x);
const point=materialAttachmentPoint;
function energyLink({a,b,h},stiffness){
 const gap=Math.max(0,point(a).distanceTo(b?point(b):h.goal)-(h.slack??0)),k=stiffness(h,b),x=Math.min(gap,(h.capacityN??Infinity)/k);
 return k*x*(gap-.5*x);
}
export function connectedMaterialMetric(shells,links,dt,stiffness,{quasistatic=false}={}){
 const offsets=new Map(),parts=[],total=shells.reduce((sum,s)=>{offsets.set(s.m,sum/3);const m=implicitContactMetric(s,dt,{gradient:true,quasistatic});parts.push({m,offset:sum});return sum+m.mass.length;},0);
 const mass=new Float64Array(total),diag=new Float64Array(total),gradient=new Float64Array(total),terms=[];
 for(const {m,offset} of parts){mass.set(m.mass,offset);diag.set(m.diag,offset);gradient.set(m.gradient,offset);for(const t of m.terms)terms.push({...t,idx:t.idx.map(i=>i+offset)});}
 for(const {a,b,h} of links){
   const d=point(a).sub(b?point(b):h.goal),len=d.length(),slack=h.slack??0,gap=len-slack,k=stiffness(h,b),capacity=h.capacityN??Infinity;
   // A zero-slack spring at its exact rest point has zero force but
   // nonzero isotropic Hessian k I. Omitting it disconnects a perfectly
   // sewn boundary from the very first coupled material proposal.
   const atRest=len===0&&slack===0&&capacity>0;
   if(!atRest&&!(gap>0&&len>0&&capacity>0))continue;
   const n=atRest?V():d.divideScalar(len),force=atRest?0:Math.min(k*gap,capacity),
     radial=atRest?k:force<k*gap?0:k,transverse=atRest?k:force/len;
   const tangent=Array.from({length:3},(_,i)=>Array.from({length:3},(_,j)=>dt*dt*(transverse*(i===j?1:0)+(radial-transverse)*n.getComponent(i)*n.getComponent(j))));
   const coeff=new Map();
   for(const [p,sign] of [[a,1],[b,-1]])if(p)for(let axis=0;axis<3;axis++){
     const dir=V().setComponent(axis,1);
     for(const [i,v] of materialAttachmentGradient(p,dir))for(let coordinate=0;coordinate<3;coordinate++){
       const k=3*(offsets.get(p.m)+i)+coordinate,w=v.getComponent(coordinate)*sign;
       if(!w||!Number.isFinite(mass[k]))continue;
       if(!coeff.has(k))coeff.set(k,[0,0,0]);coeff.get(k)[axis]+=w;
     }
   }
   const idx=[],G=[];
   for(const [k,v] of coeff){
     idx.push(k);G.push(v);
     gradient[k]+=dt*dt*force*v.reduce((sum,w,i)=>sum+w*n.getComponent(i),0);
     let value=0;for(let i=0;i<3;i++)for(let j=0;j<3;j++)value+=v[i]*tangent[i][j]*v[j];diag[k]+=value;
   }
   if(idx.length)terms.push({idx,G,tangent});
 }
 return {mass,diag,gradient,terms};
}
// Actual static potential, excluding kinetic and rate-dependent damping.
export function connectedMaterialPotential(shells,links,dt,stiffness){
 return shells.reduce((sum,s)=>{const e=shellEnergy(s,dt);return sum+e.membraneJ+e.bendingJ+e.gravityJ;},0)+links.reduce((sum,h)=>sum+energyLink(h,stiffness),0);
}
// Exact correction from current physical coordinates. A newly found
// nonlinear contact row is mapped back to the same starting coordinates
// rather than being independently applied as a second motion.
export function relativeContactRows(rows,displacement){
 return rows.map(row=>{
   let depth=row.depth;
   for(const [i,v] of row.gradient)depth+=v.dot(V().fromArray(displacement,3*i));
   return {...row,depth};
 });
}
export function* constrainedMaterialProposal(shells,links,dt,stiffness,query,{sweeps=6,tolerance=1e-8,trace,batch=false,initialPlacement=false}={}){
 const nodes=shells.flatMap(s=>s.m.p),original=nodes.map(p=>p.clone()),zero=new Float64Array(nodes.length*3);
 const base=()=>shells.reduce((sum,s)=>sum+implicitMaterialObjective(s,dt),0)+dt*dt*links.reduce((sum,l)=>sum+energyLink(l,stiffness),0);
 const before=base();
 const assess=contact=>{
   const rows=contact.rows??[],max=rows.reduce((a,r)=>Math.max(a,r.depth),0);
   return {rows,max,priority:contact.priority??0,geometric:contact.selfProper??0,swept:contact.swept??0,violation:rows.reduce((sum,row)=>sum+Math.max(0,row.depth)**2,0),feasible:contact.feasible!==false&&max<=tolerance&&!(contact.swept??0)};
 };
 let state=assess(query(nodes,zero,{endpoint:true,initial:true})),currentEnergy=before,rows=state.rows.slice();
 let lastViolation=state.max,discoveredRows=state.rows.length;
 for(let iteration=0;iteration<sweeps;iteration++){
   const start=nodes.map(p=>p.clone()),metric=connectedMaterialMetric(shells,links,dt,stiffness);
   if(initialPlacement)metric.gradient.fill(0);
   // The exact already-coincident zero-slack material stitch joins
   // shared physical coordinates for the entire implicit time step,
   // not only static assembly. P^T M P retains both particle masses,
   // inertia, constitutive energy and real unilateral contact normals.
   // Noncoincident, interpolated or non-boundary links remain elastic.
   const manifold=assemblyManifold(shells,links,metric,rows);
   trace?.({phase:"assemblyManifold",joins:manifold.joins,coordinates:manifold.metric.mass.length,originalCoordinates:metric.mass.length});
   const solution=yield* implicitContactMetricSteps([manifold.metric],manifold.rows,sweeps,tolerance,trace,{batch}),direction=manifold.expand(solution.displacement);
   let fraction=1;
   let offset=0;
   for(const s of shells){
     const p=s.m.p;
     for(const t of s.tris){
       const U=V(),W=V(),du=V(),dv=V();
       for(let j=0;j<3;j++){const i=t.face[j];U.addScaledVector(p[i],t.u[j]);W.addScaledVector(p[i],t.v[j]);const d=V().fromArray(direction,3*(offset+i));du.addScaledVector(d,t.u[j]);dv.addScaledVector(d,t.v[j]);}
       const radius=.5*Math.max(1,U.length(),W.length()),size=Math.max(du.lengthSq(),dv.lengthSq());if(size*fraction*fraction>radius*radius)fraction=radius/Math.sqrt(size);
     }
     offset+=p.length;
   }
   let candidateRows=[],candidateViolation=Infinity,candidateGeometric=Infinity,candidatePriority=Infinity,advanced=false;
   while(fraction>Number.EPSILON&&direction.some(v=>Math.abs(v*fraction)>tolerance)){
     const travel=direction.map(v=>v*fraction);
     for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]).add(V().fromArray(travel,3*i));
     const after=base();
     if(Number.isFinite(after)&&(initialPlacement||after<=before+32*Number.EPSILON*Math.max(Math.abs(before),Math.abs(after)))){
       const sweep=assess(query(nodes,travel,{endpoint:false}));discoveredRows+=sweep.rows.length;
       // A swept separating plane is not proof of thickness at the new
       // static endpoint. Rebuild that actual witness independently;
       // otherwise the next interval begins in an unmeasured overlap.
       const endpoint=sweep.feasible?assess(query(nodes,zero,{endpoint:true})):null;
       if(endpoint)discoveredRows+=endpoint.rows.length;
       const contact=endpoint??sweep;
       if(sweep.feasible&&endpoint?.feasible){
         const reactions=solution.duals.filter(r=>r.impulse>0).map(r=>({row:r.row.originalRow??r.row,impulseNs:r.impulse*fraction/dt}));
         const workBoundJ=reactions.reduce((sum,r)=>sum+Math.max(0,-(r.row.bodyNormalTravel??0)*r.impulseNs/dt),0);
         return {accepted:true,before,after,workBoundJ,reactions,rows:rows.length,discoveredRows,iterations:iteration+1,displacement:nodes.flatMap((p,i)=>p.clone().sub(original[i]).toArray())};
       }
       // An intermediate nonlinear iterate is not a physical state.
       // Advance it only on actual constraint descent and relinearize
       // at the new geometry. Do not accumulate outdated separating
       // planes from several incompatible configurations.
       const numerical=Math.max(tolerance*tolerance,32*Number.EPSILON*state.violation);
       // A crossing's local clearance can remain constant until its
       // intersecting edge leaves the solid. Use the full actual
       // unilateral residual and energy as the filter, rather than
       // insisting that only the greatest witness must decrease.
       const merit=(contact.violation<state.violation-numerical||
         contact.violation<=state.violation+numerical&&after<currentEnergy)&&contact.max<=state.max+tolerance;
       const placementProgress=contact.swept<=state.swept&&(contact.priority<state.priority||contact.priority===state.priority&&
         (contact.geometric<state.geometric||contact.geometric===state.geometric&&merit));
       if(initialPlacement?placementProgress:placementProgress&&after<=before){
         state=contact;currentEnergy=after;rows=contact.rows.slice();lastViolation=contact.max;advanced=true;break;
       }
       if(contact.priority<candidatePriority||contact.priority===candidatePriority&&(contact.geometric<candidateGeometric||contact.geometric===candidateGeometric&&contact.violation<=candidateViolation)){
         candidateRows=relativeContactRows(contact.rows,travel).map(r=>({...r,key:r.key?(endpoint?"endpoint:":"sweep:")+r.key:r.key}));candidateViolation=contact.violation;candidateGeometric=contact.geometric;candidatePriority=contact.priority;
       }
       lastViolation=Math.min(lastViolation,contact.max);
     }
     fraction*=.5;
   }
   if(advanced)continue;
   for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]);
   if(!candidateRows.length)break;
   // Constraints generated from the closest rejected candidate are
   // linearized at the same current iterate. The next actual query,
   // not a prior plane, determines final physical feasibility.
   const known=new Map(state.rows.filter(row=>row.key).map(row=>[row.key,row]));
   const anonymous=state.rows.filter(row=>!row.key);
   for(const row of candidateRows){if(row.key)known.set(row.key,row);else anonymous.push(row);}
   rows=[...known.values(),...anonymous];
 }
 for(let i=0;i<nodes.length;i++)nodes[i].copy(original[i]);
 return {accepted:false,before,after:before,workBoundJ:0,rows:rows.length,discoveredRows,remaining:lastViolation,iterations:sweeps};
}
