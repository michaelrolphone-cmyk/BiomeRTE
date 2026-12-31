// Global implicit proposal for connected cloth. Constitutive energy,
// inertia, actual elastic attachments and the physical contact constraints
// are evaluated on the same material coordinates. No independent
// post-projection is accepted merely because a different energy fell.
import {Vector3} from 'three';
import {materialAttachmentPoint,materialAttachmentGradient} from './textile_attachment_geometry.js';
import {implicitContactMetric,implicitMaterialObjective} from './textile_shell.js';
import {implicitContactMetricSteps} from './textile_contact_metric.js';
const V=(...x)=>new Vector3(...x);
const point=materialAttachmentPoint;
function energyLink({a,b,h},stiffness){
 const gap=Math.max(0,point(a).distanceTo(b?point(b):h.goal)-(h.slack??0)),k=stiffness(h,b),x=Math.min(gap,(h.capacityN??Infinity)/k);
 return k*x*(gap-.5*x);
}
export function connectedMaterialMetric(shells,links,dt,stiffness){
 const offsets=new Map(),parts=[],total=shells.reduce((sum,s)=>{offsets.set(s.m,sum/3);const m=implicitContactMetric(s,dt,{gradient:true});parts.push({m,offset:sum});return sum+m.mass.length;},0);
 const mass=new Float64Array(total),diag=new Float64Array(total),gradient=new Float64Array(total),terms=[];
 for(const {m,offset} of parts){mass.set(m.mass,offset);diag.set(m.diag,offset);gradient.set(m.gradient,offset);for(const t of m.terms)terms.push({...t,idx:t.idx.map(i=>i+offset)});}
 for(const {a,b,h} of links){
   const d=point(a).sub(b?point(b):h.goal),len=d.length(),gap=len-(h.slack??0),k=stiffness(h,b);
   if(!(gap>0&&len>1e-12))continue;
   const n=d.divideScalar(len),force=Math.min(k*gap,h.capacityN??Infinity),radial=force<k*gap?0:k,transverse=force/len;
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
export function* constrainedMaterialProposal(shells,links,dt,stiffness,query,{sweeps=6,tolerance=1e-8,trace}={}){
 const nodes=shells.flatMap(s=>s.m.p),start=nodes.map(p=>p.clone()),metric=connectedMaterialMetric(shells,links,dt,stiffness);
 const zero=new Float64Array(nodes.length*3),base=()=>shells.reduce((sum,s)=>sum+implicitMaterialObjective(s,dt),0)+dt*dt*links.reduce((sum,l)=>sum+energyLink(l,stiffness),0);
 const before=base(),initial=query(nodes,zero),rows=relativeContactRows(initial.rows??[],zero);
 let best=null,lastViolation=Infinity;
 for(let iteration=0;iteration<sweeps;iteration++){
   for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]);
   const solution=yield* implicitContactMetricSteps([metric],rows,sweeps,tolerance,trace),direction=solution.displacement;
   let fraction=1;
   // Existing local material trust region evaluated on every actual
   // affected triangle before a nonlinear candidate is considered.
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
   for(;;){
     const travel=direction.map(v=>v*fraction);
     for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]).add(V().fromArray(travel,3*i));
     const after=base();
     if(!Number.isFinite(after)||after>before+32*Number.EPSILON*Math.max(Math.abs(before),Math.abs(after))){
       if(!(fraction>Number.EPSILON))break;
       fraction*=.5;continue;
     }
     const contact=query(nodes,travel),violations=contact.rows??[];
     const violation=violations.reduce((max,row)=>Math.max(max,row.depth),0);
     const feasible=contact.feasible!==false&&violation<=tolerance;
     if(feasible&&Number.isFinite(after)&&after<=before+32*Number.EPSILON*Math.max(Math.abs(before),Math.abs(after))){
       const reactions=solution.duals.filter(r=>r.impulse>0).map(r=>({row:r.row,impulseNs:r.impulse*fraction/dt}));
       const workBoundJ=reactions.reduce((sum,r)=>sum+Math.max(0,-(r.row.bodyNormalTravel??0)*r.impulseNs/dt),0);
       return {accepted:true,before,after,workBoundJ,reactions,rows:rows.length,iterations:iteration+1,displacement:travel};
     }
     if(!feasible){
       // A real candidate witness is a separating constraint in the
       // common quadratic, including initially separated surfaces.
       rows.push(...relativeContactRows(violations,travel));
       lastViolation=Math.min(lastViolation,violation);
       break;
     }
     if(!(fraction>Number.EPSILON))break;
     fraction*=.5;
   }
 }
 for(let i=0;i<nodes.length;i++)nodes[i].copy(start[i]);
 return {accepted:false,before,after:before,workBoundJ:0,rows:rows.length,remaining:lastViolation,iterations:sweeps};
}
