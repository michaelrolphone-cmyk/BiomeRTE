import {intrinsicContactGraph} from './textile_intrinsic_contact.js';
import * as T from 'three';
import {V,blend,locate} from './textile_mesh.js';
import {materialAttachmentPoint,materialAttachmentGradient} from './textile_attachment_geometry.js';
import {H,interpolateCapsules} from './room_fabric.js';
import {makeShell,localImplicitObjective,predictBending,beginShell,solveShell,endShell,shellEnergy} from './textile_shell.js';
import {softContacts,projectCapsules} from './textile_contact.js';
import {runPhysicalAsync,runPhysicalSync} from './textile_async.js';
import {constrainedMaterialProposal} from './textile_global_step.js';
const cache=new WeakMap();
export function constraints(m){
 if(!cache.has(m))cache.set(m,makeShell(m));
 return cache.get(m);
}
export function invalidate(m){cache.delete(m);}
// A plain UV or nodal binding has a fixed stencil for the lifetime
// of the link. Preserve Map insertion order and last weight for a
// repeated index. Recompute directions every solve. Detailed samples
// depend on positions and must still be evaluated after moving side A.
function gradient(point,direction){
 if(point.samples)return materialAttachmentGradient(point,direction);
 if(!point.linear){
   const rows=new Map();
   for(let j=0;j<point.f.length;j++)rows.set(point.f[j],j);
   point.linear=Array.from(rows,([i,j])=>[i,V(),j]);
 }
 for(const row of point.linear)row[1].copy(direction).multiplyScalar(point.w[row[2]]);
 return point.linear;
}
function compliance(point,direction){
 const {inv}=constraints(point.m);let value=0;
 for(const [i,v] of gradient(point,direction))value+=v.lengthSq()*inv[i];return value;
}
function displace(point,direction,k){
 const {m}=point,{inv}=constraints(m);
 for(const [i,v] of point.linear??materialAttachmentGradient(point,direction))m.p[i].addScaledVector(v,k*inv[i]);
}
// Tension-only link. Reset multipliers once per physical step. A hand's
// maximum traction limits transmitted load and allows slip.
const stiffness=(h,b)=>h.stiffnessNPerM??(b?850:3000);
function elasticWork(link){
 const {a,b,h}=link;
 const dist=materialAttachmentPoint(a).distanceTo(b?materialAttachmentPoint(b):h.goal);
 const x=Math.max(0,dist-(h.slack??0)),k=stiffness(h,b);
 const elastic=Math.min(x,(h.capacityN??Infinity)/k);
 // Integral of the tensile force, including the constant slip limit.
 return k*elastic*(x-.5*elastic);
}
function connect(link,dt){
 const {a,b,h}=link;
 const d=(b?materialAttachmentPoint(b):h.goal.clone()).sub(materialAttachmentPoint(a));
 const len=d.length(),gap=len-(h.slack??0);
 if(len<1e-12)return;
 d.divideScalar(len);
 const alpha=1/(dt*dt*stiffness(h,b));
 const dl=(gap-alpha*link.lambda)/(compliance(a,d)+(b?compliance(b,d):0)+alpha);
 const next=Math.min((h.capacityN??Infinity)*dt*dt,Math.max(0,link.lambda+dl));
 const scale=next-link.lambda;
 displace(a,d,scale);if(b)displace(b,d,-scale);
 link.lambda=next;
}
// Couple tensile seam/actuator proposals with the same implicit membrane,
// hinge, inertia and neighboring tensile energy used by the shell. A
// single highly loaded stitch cannot inject unchecked adjacent strain
// after the material solve. The actual final continuous contact remains.
function coupledConnect(link,dt,incidence){
 const {a,b,h}=link,d=(b?materialAttachmentPoint(b):h.goal.clone()).sub(materialAttachmentPoint(a)),len=d.length();
 if(len<1e-12)return;
 d.divideScalar(len);
 const alpha=1/(dt*dt*stiffness(h,b)),dl=(len-(h.slack??0)-alpha*link.lambda)/(compliance(a,d)+(b?compliance(b,d):0)+alpha);
 const next=Math.min((h.capacityN??Infinity)*dt*dt,Math.max(0,link.lambda+dl)),increment=next-link.lambda;
 if(!increment)return;
 const regions=new Map(),neighbors=new Set([link]);
 for(const [point,sign] of [[a,1],[b,-1]])if(point){
   const {m,f,w}=point,s=constraints(m);
   if(!s.coupled){connect(link,dt);return;}
   if(!regions.has(s))regions.set(s,new Map());
   const nodes=regions.get(s);
   for(const [i,v] of materialAttachmentGradient(point,d)){
     if(!v.lengthSq()||!s.inv[i])continue;
     if(!nodes.has(i))nodes.set(i,{old:m.p[i].clone(),move:V()});
     nodes.get(i).move.addScaledVector(v,increment*sign*s.inv[i]);
     for(const other of incidence.get(m)?.[i]??[])neighbors.add(other);
   }
 }
 const terms=[...regions].map(([s,rows])=>{
   const nodes=[...rows.keys()];
   return {s,rows,nodes,element:{energyFaces:[...new Set(nodes.flatMap(i=>s.incident[i]))],energyHinges:[...new Set(nodes.flatMap(i=>s.hinges[i]))]}};
 });
 const objective=()=>terms.reduce((sum,{s,element,nodes})=>sum+localImplicitObjective(s,element,nodes,dt),0)+dt*dt*[...neighbors].reduce((sum,l)=>sum+elasticWork(l),0);
 const start=objective();
 if(!Number.isFinite(start))return;
 let step=1;
 while(step>Number.EPSILON){
   for(const {s,rows} of terms){
     s.beginTrial?.();
     for(const [i,{old,move}] of rows){const p=s.m.p[i];p.copy(old).addScaledVector(move,step);s.projectTrial?.(p,old,i);}
   }
   const end=objective();
   if(Number.isFinite(end)&&end<=start+32*Number.EPSILON*Math.max(Math.abs(start),Math.abs(end))){
     for(const {s} of terms)s.acceptTrial?.();link.lambda+=increment*step;return;
   }
   step*=.5;
 }
 for(const {s,rows} of terms)for(const [i,{old}] of rows)s.m.p[i].copy(old);
}
function coulomb(p,old,n,depth,r,slide){
 slide.subVectors(p,old);slide.addScaledVector(n,-slide.dot(n));
 const length=slide.length();
 if(length>0)p.addScaledVector(slide,length<=r.staticFriction*depth?-1:-r.kineticFriction*depth/length);
}
// On sustained support the terminal speed is not the mean speed over
// the interval. Integrate dv/dt = -drag*v - mu_k*N/m up to the stop
// event, including the last fraction of a sliding step. Store the
// endpoint velocity only after the sweeps finish, so CCD still sees
// the actual previous geometry during every projection.
function floorSlide(s,i,depth,dt,delta){
 const {m,r}=s,p=m.p[i],old=m.prev[i],b=r.drag;
 delta.subVectors(p,old);delta.y=0;
 const distance=delta.length();
 if(!distance)return;
 const acceleration=r.kineticFriction*depth/(dt*dt);
 const v=distance*Math.exp(b*dt)/dt;
 const stop=acceleration===0?Infinity:b?Math.log1p(v*b/acceleration)/b:v/acceleration;
 const t=Math.min(stop,dt);
 const k=b*t,decay=k?-Math.expm1(-k)/k:1;
 // Evaluate (1-decay)/k by series close to zero.
 const integral=k<1e-4?.5-k/6+k*k/24:(1-decay)/k;
 const travel=t*(v*decay-acceleration*t*integral);
 const speed=t===stop?0:v*Math.exp(-k)-acceleration*t*decay;
 const offset=(travel-speed*dt)/distance;
 const history=s.history??=new Float64Array(2*m.p.length);
 history[2*i]=delta.x*offset;history[2*i+1]=delta.z*offset;
 p.addScaledVector(delta,travel/distance-1);
}
export function binding(meshes,point){
 const m=meshes.find(m=>m.id===point.id);
 // Internal authored seams and four-node quilt handles already have
 // exact material weights. Saved workshop links always use their UVs,
 // which survive subdivision and cuts.
 if(m&&point.binding&&point.uv==null){
   const {f,w,samples}=point.binding;
   if(!f?.length||w?.length!==f.length||f.some(i=>!Number.isInteger(i)||!m.p[i])||
      w.some(k=>!Number.isFinite(k)||k<0)||Math.abs(w.reduce((a,b)=>a+b,0)-1)>1e-7)
     throw RangeError('Invalid material binding');
   if(samples&&(!Array.isArray(samples)||!samples.length||Math.abs(samples.reduce((a,b)=>a+b.weight,0)-1)>1e-7||samples.some(row=>!Number.isFinite(row.weight)||row.weight<0||row.f.length!==3||row.weights.length!==3||row.detail.length!==3||row.f.some(i=>!Number.isInteger(i)||!m.p[i])||row.weights.some(x=>!Number.isFinite(x))||row.detail.some(x=>!Number.isFinite(x)))))throw RangeError('Invalid material attachment sample');
   const result={m,f,w,samples};result.p=materialAttachmentPoint(result);return result;
 }
 return m&&locate(m,point.uv,point.near&&V(...point.near));
}

// Fresh material placement must relax the same sewn tension links as the
// ensuing dynamic interval. The links are genuine physical constraints,
// not extra body attachment or hidden position targets.
export function placementSeams(meshes,seams){
 const links=[];
 for(const h of seams){const a=binding(meshes,h.a),b=binding(meshes,h.b);if(a&&b)links.push({a,b,h,lambda:0});}
 return {
   links,stiffness,
   energy:()=>links.reduce((sum,link)=>sum+elasticWork(link),0),
   reset(){for(const link of links)link.lambda=0;},
   solve(dt){for(const link of links)connect(link,dt);},
   adjacency:boundarySeamAdjacency(links),intrinsicContact:meshes.every(m=>m.integration?.intrinsicContact)?intrinsicContactGraph(meshes,seams):null
 };
}

// Only actual boundary-to-boundary joins specify sewn topology.
// Interior stitch stacks, handles and slack ties remain separate contact
// surfaces. Require all nonzero binding nodes to belong to the true
// boundary, not an inferred garment identity.
export function boundarySeamAdjacency(links){
 const map=new WeakMap(),boundaries=new WeakMap();
 const boundary=point=>{
   if(!boundaries.has(point.m)){
     const e=constraints(point.m).edges,vertices=new Set(),edges=new Set();
     for(const {a,b,faces} of e.values())if(faces.length===1){
       vertices.add(a);vertices.add(b);edges.add(Math.min(a,b)+':'+Math.max(a,b));
     }
     boundaries.set(point.m,{vertices,edges});
   }
   const {vertices,edges}=boundaries.get(point.m);
   const f=point.f.filter((_,i)=>point.w[i]>0);
   if(f.length===1&&vertices.has(f[0]))return f;
   if(f.length===2&&edges.has(Math.min(...f)+':'+Math.max(...f)))return f;
   return null;
 };
 const add=(a,b,x,y)=>{
   let other=map.get(a);if(!other){other=new WeakMap();map.set(a,other);}
   let rows=other.get(b);if(!rows){rows=[];other.set(b,rows);}rows.push([x,y]);
 };
 for(const {a,b,h} of links){
   if(!b||a.m===b.m||h.boundaryJoin!==true)continue;
   const x=boundary(a),y=boundary(b);
   if(x&&y){
     add(a.m,b.m,x,y);add(b.m,a.m,y,x);
     // A physical stitch at an interpolated boundary edge is incident
     // to both endpoint neighborhoods, just like a subdivided welded
     // material edge. Interior layer stitches are still excluded above.
     for(const i of x)for(const j of y){add(a.m,b.m,[i],[j]);add(b.m,a.m,[j],[i]);}
   }
 }
 return map;
}

function* advance(meshes,shapes,links,{dt=H,passes=6,gravity=9.81,profile,track,layered,physicalContact,physicalContactEachSweep=false,globalPhysicalQuery}={}){
 if(!(dt>0&&Number.isFinite(dt)&&Number.isInteger(passes)&&passes>0))throw RangeError('Invalid cloth step');
 let workBoundJ=0,contactFeasible=true;
 const delta=V(),before=V(),normal=V(),nearby=new Map();
 for(const m of meshes){
   const shell=constraints(m),drag=Math.exp(-shell.r.drag*dt);
   if(m.stepSeconds!=null&&!(m.stepSeconds>0&&Number.isFinite(m.stepSeconds)))throw RangeError('Invalid velocity interval');
   shell.history?.fill(0);
   // The constant support approximation requires a continuously
   // supported panel. Partial contact (drape, impact, layered load)
   // still uses the coupled impulse solve.
   const floor=.5*m.material.thickness;
   shell.supported=!layered&&!links.length&&m.p.every((p,i)=>
     Math.abs(p.y-floor)<=Number.EPSILON&&Math.abs(m.prev[i].y-floor)<=Number.EPSILON);
   m.contacts={};m.tension=0;
   if(m.contactNodes)m.contactNodes=Object.create(null);
   m.contactEstimate={forceN:0,model:'summed support normal impulse / dt',uncertainty:'unmeasured, depends on step and convergence'};
   const swept=new T.Box3().setFromPoints(m.p);
   for(let i=0;i<m.p.length;i++){
     const p=m.p[i],old=m.prev[i];
     if(shell.supported&&(p.x!==old.x||p.z!==old.z)){
       (shell.sliding??=new Uint8Array(m.p.length))[i]=1;
     }else if(shell.sliding)shell.sliding[i]=0;
     delta.subVectors(p,old).multiplyScalar(drag*dt/(m.stepSeconds??dt));
     old.copy(p);p.add(delta);p.y-=gravity*dt*dt;swept.expandByPoint(p);
   }
   m.stepSeconds=dt;beginShell(shell,dt);
   for(const {h,b} of links)if(!b&&h.id===m.id)swept.expandByPoint(h.goal);
   if(track)track.get(m).union(swept);
   swept.expandByScalar(.10);
   const local=shapes.filter(o=>!o.bounds||o.bounds.intersectsBox(swept));
   nearby.set(m,local);
   if(shell.projected){
     const projectors=local.filter(o=>o.projectTrial),rows=[],trialBefore=V(),trialNormal=V();
     shell.trialNormals=new Map();
     shell.beginTrial=()=>{rows.length=0;};
     shell.projectTrial=projectors.length?(p,old,i)=>{
       for(const o of projectors){
         trialBefore.copy(p);if(!o.projectTrial(p,old,m,i))continue;
         trialNormal.subVectors(p,trialBefore);const depth=trialNormal.length();
         if(depth<=1e-12)continue;
         rows.push({id:o.id,i,depth,normal:trialNormal.clone()});
       }
     }:undefined;
     shell.acceptTrial=()=>{
       for(const {id,i,depth,normal} of rows){
         m.contacts[id]=true;
         if(m.contactNodes)(m.contactNodes[id]??=new Set()).add(i);
         if(shell.inv[i])m.contactEstimate.forceN+=depth/(shell.inv[i]*dt*dt);
         if(!shell.trialNormals.has(id))shell.trialNormals.set(id,new Map());
         const byNode=shell.trialNormals.get(id),row=byNode.get(i);
         if(row){row.depth+=depth;row.normal.add(normal);}else byNode.set(i,{depth,normal});
       }
       rows.length=0;
     };
   }
 }
 for(const link of links)link.lambda=0;
 if(globalPhysicalQuery){
   const shells=meshes.map(constraints),offsets=new Map();let offset=0;
   for(const m of meshes){offsets.set(m,offset);offset+=m.p.length;for(let i=0;i<m.p.length;i++)m.p[i].copy(m.prev[i]);}
   const adjacency={seamAdjacency:boundarySeamAdjacency(links),intrinsicContact:meshes.every(m=>m.integration?.intrinsicContact)?intrinsicContactGraph(meshes,links.map(l=>l.h)):null,collectActive:true};
   function actualConstraints(_nodes,_travel,{endpoint=false,initial=false}={}){
     const atStart=endpoint&&initial&&meshes.every(m=>m.p.every((p,i)=>p.equals(m.prev[i])));
     const prior=endpoint?meshes.map(m=>m.prev.map(p=>p.clone())):null;
     if(prior)for(const m of meshes)for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]);
     try{
     if(globalPhysicalQuery.trace){
       const sewn=links.filter(l=>l.h.boundaryJoin&&l.h.slack===0);
       const gaps=sewn.map(l=>materialAttachmentPoint(l.a).distanceTo(materialAttachmentPoint(l.b)));
       globalPhysicalQuery.trace({phase:"dynamicSeamAudit",joins:sewn.length,maxGapM:gaps.reduce((a,b)=>Math.max(a,b),0),meanGapM:gaps.reduce((a,b)=>a+b,0)/(gaps.length||1)});
     }
     const actual=globalPhysicalQuery(meshes,dt,{endpoint,atStart}),rows=[...(actual.rows??[])];
     // All nonlinear iterates measure the same actual unilateral
     // families. A body-rejected candidate cannot look better simply
     // because its self/hand/floor rows were omitted from the merit.
     // Keep near active physical contacts with nonpositive depth too.
     let swept=actual.swept??0;
     function append(report){
       for(const hit of report.witnesses){
         if(hit.initialSeparation>=0&&hit.target-hit.depth<0)swept++;
         const gradient=new Map();
         for(const [m,ids,start] of [[hit.a,hit.aIds,0],[hit.b,hit.bIds,hit.aIds.length]]){
           if(!offsets.has(m))continue;
           for(let i=0;i<ids.length;i++){const w=hit.weights[start+i];if(!w)continue;const k=offsets.get(m)+ids[i];if(!gradient.has(k))gradient.set(k,V());gradient.get(k).addScaledVector(hit.normal,w);}
         }
         if(gradient.size)rows.push({gradient,depth:hit.depth,bodyNormalTravel:hit.bodyTravel.dot(hit.normal),key:"material:"+hit.a.id+":"+hit.aIds.join(",")+"/"+hit.b.id+":"+hit.bIds.join(",")});
       }
     }
     const self=softContacts(meshes,constraints,dt,profile,endpoint?{...adjacency}:adjacency,undefined,true);
     globalPhysicalQuery.trace?.({phase:"selfFeasibility",endpoint,witnesses:self.witnesses.length,maxDepthM:self.witnesses.reduce((a,r)=>Math.max(a,r.depth),0),groups:Object.fromEntries([...new Set(self.witnesses.map(r=>r.a.id+"/"+r.b.id))].map(k=>[k,self.witnesses.filter(r=>r.a.id+"/"+r.b.id===k).length]))});
     append(self);
     for(const m of meshes){
       const local=nearby.get(m),colliders=endpoint?local.map(shape=>shape.segment?{...shape,segment:{...shape.segment,a:atStart?shape.segment.oldA:shape.segment.a,b:atStart?shape.segment.oldB:shape.segment.b,oldA:atStart?shape.segment.oldA:shape.segment.a,oldB:atStart?shape.segment.oldB:shape.segment.b}}:shape):local;
       append(projectCapsules(m,colliders,constraints(m).inv,dt,undefined,true));
       const floor=m.material.thickness*.5;
       for(let i=0;i<m.p.length;i++)if(m.p[i].y<floor)rows.push({gradient:new Map([[offsets.get(m)+i,V(0,1,0)]]),depth:floor-m.p[i].y,bodyNormalTravel:0});
     }
     return {rows,priority:actual.priority??0,selfProper:actual.selfProper??0,swept,feasible:actual.feasible!==false&&!swept&&rows.every(r=>r.depth<=1e-8)};
     }finally{if(prior)for(const [j,m] of meshes.entries())for(let i=0;i<m.p.length;i++)m.prev[i].copy(prior[j][i]);}
   }
   let accepted=0,last;
   for(let pass=0;pass<passes;pass++){
     const start=profile&&performance.now();
     const result=yield* constrainedMaterialProposal(shells,links,dt,stiffness,actualConstraints,{sweeps:passes,trace:globalPhysicalQuery.trace,batch:globalPhysicalQuery.batch});
     if(profile){profile.contactMs+=performance.now()-start;(profile.globalProposals??=[]).push({accepted:result.accepted,before:result.before,after:result.after,rows:result.rows,remaining:result.remaining});}
     last=result;if(!result.accepted)break;
     accepted++;workBoundJ+=result.workBoundJ;
     const lookup=meshes.flatMap(m=>m.p.map((_,i)=>({m,i})));
     for(const {row,impulseNs} of result.reactions??[]){
       const total=[...row.gradient.values()].reduce((sum,v)=>sum+v.length(),0);
       for(const [i,v] of row.gradient){const {m,i:k}=lookup[i],id=row.contactId??'material-contact';m.contacts[id]=true;if(m.contactNodes)(m.contactNodes[id]??=new Set()).add(k);m.contactEstimate.forceN+=impulseNs*v.length()/(dt*total||1);}
     }
     if(result.before-result.after<=1e-12)break;
   }
   const actual=actualConstraints(),endpoint=actualConstraints(null,null,{endpoint:true});contactFeasible=actual.feasible&&endpoint.feasible;
   for(const m of meshes){if(track)observe(track.get(m),m);endShell(constraints(m),dt);}
   for(const {a,b,h} of links){const distance=materialAttachmentPoint(a).distanceTo(b?materialAttachmentPoint(b):h.goal),gap=Math.max(0,distance-(h.slack??0));h.forceEstimateN=Math.min(stiffness(h,b)*gap,h.capacityN??Infinity);if(b)h.strain=gap;else h.slipM=distance;}
   return {workBoundJ,contactFeasible,acceptedGlobal:accepted};
 }
 if(links.length){
   const start=profile&&performance.now();
   for(const m of meshes)predictBending(constraints(m),dt,links,stiffness);
   if(profile)profile.bendingMs+=performance.now()-start;
 }
 // A support correction moves a lower layer into the upper one.
 // Refit on every sweep for stacks, slits and seams. Leaving that
 // overlap until the final projection can create very high strain.

 const trial=layered?{seamAdjacency:boundarySeamAdjacency(links),intrinsicContact:meshes.every(m=>m.integration?.intrinsicContact)?intrinsicContactGraph(meshes,links.map(l=>l.h)):null}:undefined;
 const incidence=new Map();
 for(const link of links)for(const point of [link.a,link.b])if(point){
   if(!incidence.has(point.m))incidence.set(point.m,point.m.p.map(()=>[]));
   for(let j=0;j<point.f.length;j++)if(point.w[j])incidence.get(point.m)[point.f[j]].push(link);
 }
 for(let pass=0;pass<passes;pass++){
   for(const m of meshes){const s=constraints(m);s.trialNormals?.clear();solveShell(s,dt,profile);}
   const beforeLinks=profile&&performance.now();
   for(const link of links){
     if(link.a.m.integration?.coupledLinks&&(!link.b||link.b.m.integration?.coupledLinks))coupledConnect(link,dt,incidence);
     else connect(link,dt);
   }
   const beforeContacts=profile&&performance.now();
   if(profile)profile.gripSeamMs+=beforeContacts-beforeLinks;
   if(track)for(const m of meshes)observe(track.get(m),m);
   const check=layered||pass===Math.floor((passes-1)/2)||pass===passes-1;
   if(check)softContacts(meshes,constraints,dt,profile,trial);
   for(const m of meshes){
     const s=constraints(m),{r,inv}=s,local=nearby.get(m);
     const projection=projectCapsules(m,local,inv,dt);
     m.contactEstimate.forceN+=projection.normalImpulseNs/dt;
     workBoundJ+=projection.workBoundJ;
     for(let i=0;i<m.p.length;i++){
       const p=m.p[i],old=m.prev[i];
       for(const o of local){
         if(o.segment)continue;
         if(o.bounds&&(Math.max(p.x,old.x)<o.bounds.min.x||Math.min(p.x,old.x)>o.bounds.max.x||
           Math.max(p.y,old.y)<o.bounds.min.y||Math.min(p.y,old.y)>o.bounds.max.y||
           Math.max(p.z,old.z)<o.bounds.min.z||Math.min(p.z,old.z)>o.bounds.max.z))continue;
         before.copy(p);const projected=o.project(p,old),trial=s.trialNormals?.get(o.id)?.get(i);
         if(!projected&&!trial)continue;
         m.contacts[o.id]=true;
         if(m.contactNodes)(m.contactNodes[o.id]??=new Set()).add(i);
         normal.subVectors(p,before);
         const depth=normal.length();
         if(depth>=1e-12)m.contactEstimate.forceN+=depth/(inv[i]*dt*dt);
         // The normal reaction from all accepted nonlinear trials is
         // physical, but Coulomb friction acts once per contact sweep,
         // not once for each iterative candidate touching the same node.
         if(trial)normal.add(trial.normal);
         const total=depth+(trial?.depth??0);
         if(total>=1e-12&&normal.lengthSq()>1e-24)coulomb(p,old,normal.normalize(),total,r,delta);
       }
       const depth=m.material.thickness*.5-p.y;
       if(depth>0){
         if(m.contactNodes)(m.contactNodes.floor??=new Set()).add(i);
         p.y+=depth;m.contacts.floor=true;m.contactEstimate.forceN+=depth/(inv[i]*dt*dt);
         if(pass===0&&s.sliding?.[i])
           floorSlide(s,i,depth,dt,delta);
         else coulomb(p,old,normal.set(0,1,0),depth,r,delta);
       }
     }
     if(track)observe(track.get(m),m);
   }
   if(physicalContact&&physicalContactEachSweep){
     const pending=physicalContact(meshes,dt,{pass,final:pass===passes-1}),r=pending?.next?yield* pending:pending;
     workBoundJ+=typeof r==='number'?r:r?.workBoundJ??0;
     if(pass===passes-1&&r?.feasible===false)contactFeasible=false;
   }
   if(profile)profile.contactMs+=performance.now()-beforeContacts;
 }
 if(physicalContact&&!physicalContactEachSweep){
   const pending=physicalContact(meshes,dt,{pass:passes-1,final:true}),r=pending?.next?yield* pending:pending;
   workBoundJ+=typeof r==='number'?r:r?.workBoundJ??0;
   if(r?.feasible===false)contactFeasible=false;
 }
 for(const m of meshes){
   const s=constraints(m);
   if(s.history)for(let i=0;i<m.p.length;i++){
     m.prev[i].x+=s.history[2*i];m.prev[i].z+=s.history[2*i+1];
   }
   endShell(s,dt);
 }
 for(const {a,b,h,lambda} of links){
   const length=materialAttachmentPoint(a).distanceTo(b?materialAttachmentPoint(b):h.goal);
   h.forceEstimateN=lambda/(dt*dt);
   if(b)h.strain=Math.max(0,length-h.slack);
   else h.slipM=length;
 }
 return {workBoundJ,contactFeasible};
}

// A last contact projection can store more strain energy than impact can
// supply. Retry that interval from its actual start, including branch memory.
// Never erase velocity, pin a node, or damp the result to hide an error.
function checkpoint(s,level){
 const {m}=s;
 const saved=(s.checkpoints??=[])[level]??=new Float64Array(m.p.length*6+s.tris.length*3);
 let at=0;
 for(let i=0;i<m.p.length;i++){
   m.p[i].toArray(saved,at);m.prev[i].toArray(saved,at+3);at+=6;
 }
 if(m.relaxedStrain)saved.set(m.relaxedStrain,at);
 saved.step=m.stepSeconds;
 saved.nodes=m.contactNodes;saved.contacts=m.contacts;saved.estimate=m.contactEstimate;saved.tension=m.tension;
 saved.refinement=m.refinement;saved.phase=m.refinementPhase;
}
function restore(s,level){
 const {m}=s,saved=s.checkpoints[level];
 let at=0;
 for(let i=0;i<m.p.length;i++){
   m.p[i].fromArray(saved,at);m.prev[i].fromArray(saved,at+3);at+=6;
 }
 if(m.relaxedStrain){
   let n=0;
   for(const t of s.tris)for(let j=0;j<3;j++)m.relaxedStrain[n++]=t.q[j]=saved[at++];
 }
 m.stepSeconds=saved.step;
 if(saved.nodes)m.contactNodes=saved.nodes;
 m.contacts=saved.contacts;m.contactEstimate=saved.estimate;m.tension=saved.tension;
 m.refinement=saved.refinement;m.refinementPhase=saved.phase;
}
function* integrate(meshes,shapes,seams,handles,{dt=H,passes=6,gravity=9.81,adaptive=true,preferIterations=false,profile,trace,physicalContact,physicalContactEachSweep=false,globalPhysicalQuery},track,restart=false){
 const shells=meshes.map(constraints),layered=meshes.length>1||seams.length||meshes.some(m=>m.revision>0);
 const checkWork=adaptive;
 // Exhaust the usual subdivision budget before paying for four
 // extra halvings on a rejected step. Narrow cut faces can require a
 // much shorter interval during impact than adjacent broad faces.
 // Retain the same work test, collision checks and outer rollback.
 const initialDepthLimit=7,maxDepth=initialDepthLimit+(restart?4:0);
 // Bind once per outer step. A retry cannot change material ownership
 // by choosing the other lip of a slit halfway through the interval.
 const elastic=[],driven=[];
 for(const h of handles){
   const a=binding(meshes,h);
   if(!a)continue;
   const link={a,h,lambda:0};
   if(h.origin&&!h.origin.equals(h.goal)){
     link.source=h;
     link.h={...h,goal:h.origin.clone()};
     driven.push(link);
   }
   elastic.push(link);
 }
 for(const h of seams){
   const a=binding(meshes,h.a),b=binding(meshes,h.b);
   if(a&&b)elastic.push({a,b,h,lambda:0});
 }
 const run=(colliders,seconds,n,from,to)=>advance(meshes,colliders,elastic,{dt:seconds,passes:n,gravity,profile,track,layered,physicalContactEachSweep,globalPhysicalQuery:globalPhysicalQuery?Object.assign((ms,h,opts)=>globalPhysicalQuery(ms,h,from,to,opts),{trace:globalPhysicalQuery.trace,batch:globalPhysicalQuery.batch}):undefined,physicalContact:physicalContact?(ms,h,stage)=>physicalContact(ms,h,from,to,stage):undefined});
 function total(){
   let sum=0;
   for(const s of shells){
     const e=shellEnergy(s,s.m.stepSeconds??dt);
     sum+=e.membraneJ+e.bendingJ+e.kineticJ+e.gravityJ*gravity/9.81;
   }
   for(const link of elastic)sum+=elasticWork(link);
   return sum;
 }
 const report={substeps:0,iterationRetries:0,retries:0,maxAcceptedSweeps:0,unresolvedJ:0,checked:!!checkWork,workBoundJ:0};
 // Reuse the previous accepted temporal resolution as a starting guess.
 // Test coarser intervals periodically and refine immediately on failure.
 const initial=checkWork&&!restart?shells.reduce((level,s)=>Math.max(level,s.m.refinement??0),0):0;
 const depth=Math.min(maxDepth,initial&&!shells[0].m.refinementPhase?initial-1:initial);
 // A measured actuator travels with the swept hand. At fixed material
 // positions its work is the change in elastic potential, including slip.
 // Each trial reconstructs both endpoints so abandoned retries add no work.
 let energy=checkWork?total():0;
 const initialEnergy=energy;
 function* interval(from,to,level){
   const h=(to-from)*dt,tolerance=1e-8*(to-from);
   const start=energy;
   for(const shell of shells)checkpoint(shell,level);
   const trialShapes=interpolateCapsules(shapes,from,to);
   function* trial(n){
     let input=0;
     for(const link of driven){
       const {origin,goal}=link.source,target=link.h.goal;
       target.lerpVectors(origin,goal,from);
       const before=elasticWork(link);
       target.lerpVectors(origin,goal,to);
       input+=Math.max(0,elasticWork(link)-before);
     }
     const result=yield* run(trialShapes,h,n,from,to),work=result.workBoundJ+input;
     const end=checkWork?total():0;
     const finite=result.contactFeasible&&Number.isFinite(end+work)&&shells.every(s=>Number.isFinite(s.m.tension+s.m.contactEstimate.forceN))
       &&elastic.every(({h})=>Number.isFinite(h.forceEstimateN+(h.strain??h.slipM)));
     const gain=finite?end-start-work:Infinity;
     if(trace)trace({ids:meshes.map(m=>m.id),from,to,level,passes:n,gain,work});
     return {gain,end,work,n};
   }
   function rewind(){
     for(const shell of shells)restore(shell,level);
     energy=start;
   }
   let best=yield* trial(passes);
   // A contact already inside the support can be iteration-limited.
   // Try additional spatial sweeps first on those workloads. Accept only
   // under the same work test, and retain time subdivision as fallback.
   let extra;
   if(preferIterations&&best.gain>tolerance&&level<maxDepth){
     rewind();report.iterationRetries++;
     extra=yield* trial(2*passes);
     if(extra.gain<=tolerance)best=extra;
   }
   const {substeps,workBoundJ,unresolvedJ,maxAcceptedSweeps}=report;
   if(best.gain>tolerance&&(level<maxDepth||best.gain>Math.abs(start)+best.work)){
     rewind();
     const middle=(from+to)/2;
     // The selection criterion sums only positive residuals. Once the
     // first child alone exceeds the parent, the other child cannot
     // win. Never propagate that losing (possibly unstable) geometry.
     if(level<maxDepth)report.retries++;
     if(level<maxDepth&&(yield* interval(from,middle,level+1))&&report.unresolvedJ-unresolvedJ<=best.gain&&
        (yield* interval(middle,to,level+1))&&report.unresolvedJ-unresolvedJ<=best.gain)return true;
     // Resolve an existing overlap by converging at the coarser step.
     // A smaller h can amplify the kinetic error of a projection by 1/h².
     const original=best;
     if(extra&&extra.gain<best.gain)best=extra;
     for(const n of extra?[4*passes]:[2*passes,4*passes]){
       rewind();report.iterationRetries++;
       const candidate=yield* trial(n);
       if(candidate.gain<best.gain)best=candidate;
       if(best.gain<=tolerance||n===4*passes){
         if(candidate!==best&&Number.isFinite(best.gain)){rewind();best=yield* trial(best.n);}
         break;
       }
     }
     if(trace)trace({from,to,level,decision:'coarser',passes:best.n,gain:best.gain,initialGain:original.gain});
   }
   if(!Number.isFinite(best.gain)){rewind();return false;}
   report.workBoundJ=workBoundJ+best.work;
   report.unresolvedJ=unresolvedJ+Math.max(0,best.gain);report.substeps=substeps+1;
   report.maxAcceptedSweeps=Math.max(maxAcceptedSweeps,best.n);
   // Keep all transient touch evidence over this frame. The checkpoint
   // is immutable, so a rollback cannot leak contacts from a losing trial.
   if(from>0)for(const s of shells){
     const {m}=s,prior=s.checkpoints[level];
     Object.assign(m.contacts,prior.contacts);
     if(prior.nodes)for(const id of Object.keys(prior.nodes)){
       const nodes=m.contactNodes[id]??=new Set();
       for(const i of prior.nodes[id])nodes.add(i);
     }
     if(prior.estimate)m.contactEstimate.forceN=(prior.estimate.forceN*from+
       m.contactEstimate.forceN*(to-from))/to;
   }
   energy=best.end;return true;
 }
 const count=2**depth;
 for(let i=0;i<count;i++)if(!(yield* interval(i/count,(i+1)/count,depth))){
   const error=new RangeError('Nonfinite cloth state');
   error.detail={ids:meshes.map(m=>m.id),from:i/count,to:(i+1)/count,depth,retries:report.retries};
   throw error;
 }
 // Catastrophic finite gain can precede a NaN by dozens of steps.
 // Reject a trial whose unexplained increase alone exceeds the entire
 // starting energy above the floor plus the bound for external work.
 // This is a failure detector, never a rescaling of positions or speed.
 const gain=energy-initialEnergy-report.workBoundJ;
 if(checkWork&&gain>1e-8&&gain>Math.abs(initialEnergy)+report.workBoundJ){
   // A newly introduced rigid solid may already cover material (e.g.
   // lowering a machine onto the table). Reconstruct its displacement
   // directly from the saved geometry. Keep this diagnostic separate
   // from verified work and leave the full residual visible.
   for(const s of shells){checkpoint(s,'candidate');restore(s,'outer');}
   let projected=false;
   for(const m of meshes)for(const o of shapes){
     if(o.segment||!o.distance)continue;
     for(const p of m.p)if(o.distance(p)<0&&o.project(p,p))projected=true;
   }
   for(const link of driven)link.h.goal.copy(link.source.origin);
   const imposed=projected?Math.max(0,total()-initialEnergy):0;
   for(const s of shells)restore(s,'candidate');
   if(!Number.isFinite(imposed)||gain>Math.abs(initialEnergy)+report.workBoundJ+imposed){
     const error=new RangeError('Unresolved cloth energy');
     error.detail={ids:meshes.map(m=>m.id),initialEnergy,gain,workBoundJ:report.workBoundJ,retries:report.retries};
     // The last successful refinement is a scheduling hint. On impact it
     // can be too fine for an existing support overlap: a fixed projection
     // divided by the shorter interval produces a larger apparent velocity.
     // Retry once from the exact outer state with no inherited subdivisions.
     // The work bound and convergence test remain unchanged.
     if(!restart&&(depth>0||report.substeps>=2**maxDepth)){
       const prior={depth,gain,retries:report.retries,substeps:report.substeps};
       for(const s of shells)restore(s,'outer');
       try{
         const next=yield* integrate(meshes,shapes,seams,handles,
           {dt,passes,gravity,adaptive,preferIterations,profile,trace,physicalContact,physicalContactEachSweep,globalPhysicalQuery},track,true);
         next.restartedFrom=prior;
         next.retries+=report.retries+1;next.iterationRetries+=report.iterationRetries;
         return next;
       }catch(retry){
         if(!(retry instanceof RangeError&&retry.detail))throw retry;
         error.detail.retryGain=retry.detail.gain;
       }
     }
     throw error;
   }
   report.initialOverlapEstimateJ=imposed;
 }
 for(const {source,h} of driven){
   source.forceEstimateN=h.forceEstimateN;source.slipM=h.slipM;
 }
 for(const s of shells){
   s.m.refinementPhase=((s.m.refinementPhase??0)+1)%4;
   // Only the next scheduling hint is persisted here. Python and older
   // readers accept 0..7. Keep the real integration interval in stepSeconds
   // and the complete count in the report, even after a deep retry.
   s.m.refinement=checkWork?Math.min(initialDepthLimit,Math.floor(Math.log2(report.substeps))):0;
 }
 return report;
}

// An outer snapshot includes successful left siblings of a failed retry.
function transaction(meshes,links){
 const shells=meshes.map(constraints);
 for(const s of shells)checkpoint(s,'outer');
 const saved=links.map(h=>[h,h.forceEstimateN,h.slipM,h.strain]);
 return ()=>{
   for(const s of shells)restore(s,'outer');
   for(const [h,force,slip,strain] of saved){
     if(force===undefined)delete h.forceEstimateN;else h.forceEstimateN=force;
     if(slip===undefined)delete h.slipM;else h.slipM=slip;
     if(strain===undefined)delete h.strain;else h.strain=strain;
   }
 };
}
function observe(box,m){
 for(const p of m.p)box.expandByPoint(p);
}
// Sweep on the longest scene axis. Test all three axes before union.
// Include free flight and prescribed targets, then audit projections.
function components(meshes,seams,handles,dt,gravity){
 const nodes=new Map(),bounds=new Map(),domain=new T.Box3(),v=V();
 for(const m of meshes){
   const box=new T.Box3();
   for(let i=0;i<m.p.length;i++){
     const p=m.p[i];
     box.expandByPoint(p);
     v.subVectors(p,m.prev[i]).multiplyScalar(dt/(m.stepSeconds??dt)).add(p);
     box.expandByPoint(v);v.y-=gravity*dt*dt;box.expandByPoint(v);
   }
   domain.union(box);bounds.set(m,box);
   nodes.set(m.id,{m,box,parent:null,skin:m.material.thickness/2});
 }
 for(const h of handles)nodes.get(h.id)?.box.expandByPoint(h.goal);
 function root(a){
   while(a.parent){a.parent=a.parent.parent||a.parent;a=a.parent;}
   return a;
 }
 function join(a,b){
   if(!a||!b)return false;
   a=root(a);b=root(b);
   if(a===b)return false;
   b.parent=a;return true;
 }
 for(const s of seams)join(nodes.get(s.a.id),nodes.get(s.b.id));
 domain.getSize(v);
 const axis=v.x>=v.y&&v.x>=v.z?'x':v.y>=v.z?'y':'z';
 const list=[...nodes.values()];
 function merge(){
   let changed=false;
   for(const n of list)n.padded=(n.padded??new T.Box3()).copy(n.box).expandByScalar(n.skin);
   list.sort((a,b)=>a.padded.min[axis]-b.padded.min[axis]);
   for(let i=0;i<list.length;i++){
     const a=list[i];
     for(let j=i+1;j<list.length;j++){
       const b=list[j];
       if(b.padded.min[axis]>a.padded.max[axis])break;
       if(a.padded.intersectsBox(b.padded)&&join(a,b))changed=true;
     }
   }
   return changed;
 }
 function groups(){
   const rows=new Map();
   for(const node of nodes.values()){
     const k=root(node);
     if(!rows.has(k))rows.set(k,{pieces:[],joins:[],grips:[]});
     rows.get(k).pieces.push(node.m);
   }
   for(const s of seams)if(nodes.has(s.a.id))rows.get(root(nodes.get(s.a.id))).joins.push(s);
   for(const h of handles)if(nodes.has(h.id))rows.get(root(nodes.get(h.id))).grips.push(h);
   return [...rows.values()];
 }
 merge();return {bounds,merge,groups};
}
export function* stepClothSteps(meshes,shapes,seams,handles,options={}){
 const {dt=H,gravity=9.81,profile}=options;
 if(profile)Object.assign(profile,{membraneMs:0,bendingMs:0,contactMs:0,gripSeamMs:0,orderedPairs:0,candidatePairs:0});
 const rollback=transaction(meshes,[...seams,...handles]);
 try{
   if(meshes.length<=1)return yield* integrate(meshes,shapes,seams,handles,options);
   const partition=components(meshes,seams,handles,dt,gravity);
   let merges=0;
   for(;;){
     const groups=partition.groups();
     const report={checked:true,substeps:0,retries:0,iterationRetries:0,maxAcceptedSweeps:0,workBoundJ:0,unresolvedJ:0,merges,components:[]};
     for(const {pieces,joins,grips} of groups){
       const r=yield* integrate(pieces,shapes,joins,grips,options,groups.length>1?partition.bounds:null);
       report.components.push({ids:pieces.map(m=>m.id),...r});
       report.checked&&=r.checked;report.maxAcceptedSweeps=Math.max(report.maxAcceptedSweeps,r.maxAcceptedSweeps);
       for(const key of ['substeps','retries','iterationRetries','workBoundJ','unresolvedJ'])report[key]+=r[key];
     }
     // A tool, collision or stored strain can push cloth outside its
     // predicted sweep. Rewind before accepting any cross-contact.
     // Every replay strictly decreases the number of components.
     if(groups.length===1||!partition.merge())return report;
     merges++;rollback();
   }
 }catch(error){
   rollback();throw error;
 }
}

export function stepCloth(meshes,shapes,seams,handles,options={}){
 return runPhysicalSync(stepClothSteps(meshes,shapes,seams,handles,options),options.contactSolver);
}
export async function stepClothAsync(meshes,shapes,seams,handles,options={}){
 return runPhysicalAsync(stepClothSteps(meshes,shapes,seams,handles,options),options.contactSolver);
}

// The endpoint of the last accepted subinterval encodes velocity. It
// is not the start of a render-frame sweep. In particular, extrapolating
// the final velocity across the entire frame misses a reversal at impact.
export function sweepStart(m,i,out){
 if(m.worldStart)return out.copy(m.worldStart[i]);
 const outer=cache.get(m)?.checkpoints?.outer;
 return outer?out.fromArray(outer,i*6):out.copy(m.prev[i]);
}

// Couple the articulated rig clock to the room clock. A mesh must only
// receive gravity and its internal elastic update once per time interval.
// Pass world-space sweeps, keeping actual inertial mass on both sides.
export function sweptBounds(m,dt=0){
 const box=new T.Box3(),v=V();
 for(let i=0;i<m.p.length;i++){
   const p=m.p[i],last=m.prev[i];
   box.expandByPoint(p);box.expandByPoint(last);
   if(!dt)box.expandByPoint(sweepStart(m,i,v));
   if(dt){
     v.subVectors(p,last).multiplyScalar(dt/(m.stepSeconds||dt)).add(p);
     box.expandByPoint(v);v.y-=9.81*dt*dt;box.expandByPoint(v);
   }
 }
 return box.expandByScalar(.5*m.material.thickness);
}
export function coupleSurfaces(room,rig,dt=H){
 const a=room.map(m=>sweptBounds(m)),b=rig.map(m=>sweptBounds(m));
 const left=room.filter((_,i)=>b.some(x=>x.intersectsBox(a[i])));
 if(!left.length)return;
 const right=rig.filter((_,i)=>a.some(x=>x.intersectsBox(b[i])));
 const meshes=left.concat(right),partition=new Set(left);
 // A correction is a change in final position over dt. Preserve the
 // velocity increment even if the previous *accepted* substep was shorter.
 const state=meshes.map(m=>({
   m,seconds:m.stepSeconds??dt,prev:m.prev,p:m.p.map(v=>v.clone()),
   before:shellEnergy(constraints(m),m.stepSeconds??dt).totalJ
 }));
 for(const {m,seconds,prev} of state){
   m.contacts??={};
   m.prev=m.p.map((_,i)=>sweepStart(m,i,V()));
 }
 let report;
 try{
   const trial={};
   for(let pass=0;pass<6;pass++){
     const r=softContacts(meshes,constraints,dt,undefined,trial,partition);
     if(!report)report=r;
     else{
       for(const k of ['normalImpulseNs','uncertain','vertexFace','edgeEdge'])report[k]+=r[k];
       report.maxCorrectionM=Math.max(report.maxCorrectionM,r.maxCorrectionM);
     }
     if(r.maxCorrectionM<1e-8&&!r.uncertain)break;
   }
 }finally{
   for(const {m,seconds,prev,p} of state){
     m.prev=prev;
     if(seconds!==dt)for(let i=0;i<p.length;i++)
       prev[i].addScaledVector(p[i].sub(m.p[i]),seconds/dt-1);
   }
 }
 delete report.trial;
 report.energyChangeJ=state.reduce((sum,{m,seconds,before})=>sum+shellEnergy(constraints(m),seconds).totalJ-before,0);
 return report;
}

// Geometric deformation and estimated support are separate observations.
export function textileReading(m,rejection=m.rejection){
 const shell=constraints(m),{mat,r}=shell,center=V(),velocity=V();
 let massKg=0;
 const seconds=m.stepSeconds??H;
 for(let i=0;i<m.p.length;i++){
   if(!shell.inv[i])continue;
   const mass=1/shell.inv[i];
   center.addScaledVector(m.p[i],mass);
   velocity.addScaledVector(m.p[i],mass).addScaledVector(m.prev[i],-mass);
   massKg+=mass;
 }
 if(!massKg)return;
 const {membraneJ,bendingJ,kineticJ}=shellEnergy(shell,seconds);
 const strain=[0,0,0];
 for(const t of shell.tris)for(let j=0;j<3;j++)
   if(Math.abs(t.e[j])>Math.abs(strain[j]))strain[j]=t.e[j];
 return {id:m.id,material:mat.name,faces:m.faces.length,nodes:m.p.length,
   centerM:center.divideScalar(massKg).toArray(),velocityMps:velocity.divideScalar(massKg*seconds).toArray(),
   peakStrain:strain,massKg,membraneJ,bendingJ,kineticJ,thicknessM:mat.thickness,densityKgM2:mat.density,
   staticFriction:r.staticFriction,kineticFriction:r.kineticFriction,
   ...(rejection?{accepted:false,rejection:{reason:rejection.reason||'Rejected cloth step',gain:rejection.gain,
     workBoundJ:rejection.workBoundJ,retries:rejection.retries},contacts:[]}:
     {accepted:true,supportEstimateN:m.contactEstimate?.forceN,contacts:Object.keys(m.contacts||{})})};
}
