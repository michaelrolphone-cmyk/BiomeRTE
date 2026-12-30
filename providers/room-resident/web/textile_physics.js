import {deviceOccupancy} from "./textile_occupancy.js";
import * as T from 'three';
import {V,blend,locate} from './textile_mesh.js';
import {materialAttachmentPoint,materialAttachmentGradient} from './textile_attachment_geometry.js';
import {constrainedMaterialProposal} from './textile_global_step.js';
import {intrinsicContactGraph} from './textile_intrinsic_contact.js';
import {H,interpolateCapsules,deviceBox,deviceCapsule,deviceRigid,describeCollider} from './room_fabric.js';
import {makeShell,responseAt,predictBending,beginShell,solveShell,endShell,shellEnergy,implicitContactMetric} from './textile_shell.js';
import {softContacts,projectCapsules,kinematicTriangleQuery,localMaterialContacts} from './textile_contact.js';
import {deviceSurfaceFor} from './textile_kinematic_surface.js';
import {runPhysicalAsync,runPhysicalSync} from './textile_async.js';
const cache=new WeakMap();
let variationalDevice;
export function setVariationalDevice(device){
 variationalDevice?.settle(false);variationalDevice=device;
}
// The shared solver retains authority over elastic work, rollback, retry
// depth, tactile readings and geometric validation for both backends.
function intervalBoxes(m,shapes,links,dt,gravity,all=false){
 if(!shapes.length)return {boxes:[],capsules:[]};
 // Use exactly the same velocity prediction, handle sweep and contact
 // margin as advance(). A nearby unsupported shape requires the CPU path.
 const bounds=new T.Box3().setFromPoints(m.p),tmp=V();
 const factor=Math.exp(-constraints(m).r.drag*dt)*dt/(m.stepSeconds??dt);
 for(let i=0;i<m.p.length;i++){
   const p=m.p[i];
   tmp.subVectors(p,m.prev[i]).multiplyScalar(factor).add(p);tmp.y-=gravity*dt*dt;
   bounds.expandByPoint(tmp);
 }
 for(const {h,b} of links)if(!b&&h.id===m.id)bounds.expandByPoint(h.goal);
 bounds.expandByScalar(.10);
 const boxes=[],capsules=[];
 for(const o of shapes){
   if(!all&&o.bounds&&!o.bounds.intersectsBox(bounds))continue;
   if(o.segment){const c=deviceCapsule(o);if(!c)return {unsupported:(describeCollider(o)?.type??'modified-capsule')+':'+(o.id??'anonymous')};capsules.push(c);continue;}
   const b=deviceBox(o)??deviceRigid(o)??deviceOccupancy(o);
   if(!b)return {unsupported:(describeCollider(o)?.type??'custom-projector')+':'+(o.id??'anonymous')};
   boxes.push(b);
 }
 return {boxes,capsules};
}
function applyDeviceLinks(links,dt,lambdas){
 for(const [i,link] of links.entries()){
   const {a,b,h}=link;link.lambda=lambdas[i];h.forceEstimateN=link.lambda/(dt*dt);
   const length=materialAttachmentPoint(a).distanceTo(b?materialAttachmentPoint(b):h.goal);
   if(b)h.strain=Math.max(0,length-h.slack);else h.slipM=length;
 }
}
function applyDeviceInterval(m,links,dt,result){
 const s=constraints(m);
 m.contacts={};m.stepSeconds=dt;m.tension=result.tension;
 m.contactEstimate={forceN:0,model:'summed support normal impulse / dt',uncertainty:'unmeasured, depends on step and convergence'};
 if(m.contactNodes)m.contactNodes=Object.create(null);
 for(let i=0;i<m.p.length;i++){
   m.p[i].fromArray(result.p,3*i);m.prev[i].fromArray(result.prev,3*i);
   for(const {id,force,order} of result.boxes??[]){
     if(force[i]<0)continue;
     m.contacts[id]=true;m.contactEstimate.forceN+=force[i];
     if(m.contactNodes&&!order)(m.contactNodes[id]??=new Set()).add(i);
   }
   if(result.floor[i]){
     m.contacts.floor=true;m.contactEstimate.forceN+=result.floor[i];
     if(m.contactNodes)(m.contactNodes.floor??=new Set()).add(i);
   }
 }
 for(const {id,order} of result.boxes??[])if(order?.length&&m.contactNodes){const set=m.contactNodes[id]??=new Set();for(const i of order)set.add(i);}
 for(let i=0;i<s.tris.length;i++)for(let j=0;j<3;j++){
   const k=3*i+j;s.tris[i].q[j]=result.history[k];
   if(m.relaxedStrain)m.relaxedStrain[k]=result.history[k];
 }
 applyDeviceLinks(links,dt,result.lambdas);
 for(const {id,nodes} of result.crossContacts??[]){
   m.contacts[id]=true;
   if(m.contactNodes&&nodes.length){const set=m.contactNodes[id]??=new Set();for(const i of nodes)set.add(i);}
 }
 const cap=result.capsuleContact;
 if(cap){
   m.contactEstimate.forceN+=cap.force;
   for(const {id,nodes} of cap.contacts)if(nodes.length){
     m.contacts[id]=true;
     if(m.contactNodes){const set=m.contactNodes[id]??=new Set();for(const i of nodes)set.add(i);}
   }
 }
 const skin=result.skinContact;
 if(skin){
   m.contactEstimate.forceN+=skin.force;
   if(skin.nodes.length){m.contacts[skin.id]=true;if(m.contactNodes){const set=m.contactNodes[skin.id]??=new Set();for(const i of skin.nodes)set.add(i);}}
 }
 return {workBoundJ:(cap?.work??0)+(skin?.work??0),capsuleWorkJ:cap?.signedWork??0,contactFeasible:true};
}
function applyCoupledInterval(meshes,links,dt,result){
 let workBoundJ=0,capsuleWorkJ=0;
 for(const [i,m] of meshes.entries()){
   const r=applyDeviceInterval(m,[],dt,result.articles[i]);workBoundJ+=r.workBoundJ;capsuleWorkJ+=r.capsuleWorkJ;
 }
 applyDeviceLinks(links,dt,result.lambdas);return {workBoundJ,capsuleWorkJ,contactFeasible:true};
}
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
   if(x&&y){add(a.m,b.m,x,y);add(b.m,a.m,y,x);}
 }
 return map;
}

export function repairLocalMaterialContacts(meshes,seams,dt,sites){
 const links=[];
 for(const h of seams){const a=binding(meshes,h.a),b=binding(meshes,h.b);if(a&&b)links.push({a,b,h});}
 const trial=links.length?{seamAdjacency:boundarySeamAdjacency(links)}:undefined;
 return localMaterialContacts(meshes,constraints,dt,sites,trial);
}

// Interactive projection begins with the same immutable material metric
// as the full solver. A new chart must not reclassify deformation as rest.
export function interactiveEdges(s){
 const m=s.m;
 const rest=s.interactiveMaterialRest??=Float64Array.from(s.edges.values(),e=>e.materialLength);
 if(!rest.every(x=>Number.isFinite(x)&&x>0))throw RangeError('Invalid intrinsic material edge');
 m.interactiveRest=rest;return rest;
}
// A fragment cannot consume more mechanical work than was available to the
// entire connected material interval. Recover only affected local vertices
// from the last accepted endpoint, preserving unaffected material/history.
function interactiveEdgeEnergy(edge,length,target){
 const d=length-target,strain=d/target,k=Math.max(Number.EPSILON,d<0?edge.materialCompression:edge.materialElastic);
 return .5*d*d*(k+.5*edge.materialHardening*strain*strain);
}
export function repairInteractiveFragments(m,s,rest,accepted,maxNewWork){
 const bad=new Set();
 const rows=[...s.edges.values()];
 const finite=p=>p&&Number.isFinite(p.x)&&Number.isFinite(p.y)&&Number.isFinite(p.z);
 for(let i=0;i<m.p.length;i++)if(!finite(m.p[i])||!finite(m.prev[i]))bad.add(i);
 for(let i=0;i<rows.length;i++){
   const edge=rows[i],{a,b}=edge,target=rest[i];
   if(!finite(m.p[a])||!finite(m.p[b]))continue;
   const prior=interactiveEdgeEnergy(edge,accepted[a].distanceTo(accepted[b]),target);
   const now=interactiveEdgeEnergy(edge,m.p[a].distanceTo(m.p[b]),target);
   // The available energy is a conservative upper bound on any local
   // increase. Float roundoff is expressed in energy units, not a length cap.
   if(now-prior>maxNewWork+Number.EPSILON*64*Math.max(1,prior,now)) {
     // Identify the endpoint with larger departure from accepted geometry.
     const da=m.p[a].distanceToSquared(accepted[a]),db=m.p[b].distanceToSquared(accepted[b]);
     if(da>=db)bad.add(a);else bad.add(b);
   }
 }
 for(const i of bad){m.p[i].copy(accepted[i]);m.prev[i].copy(accepted[i]);}
 return bad;
}
function solveInteractiveShell(s,dt,rest){
 const {m,inv}=s,delta=V();
 let k=0;
 for(const edge of s.edges.values()){
  const {a,b}=edge,length=delta.subVectors(m.p[b],m.p[a]).length(),target=rest[k++];
  if(!(length>0)||!(target>0))continue;
  const strain=length/target-1,stiffness=Math.max(Number.EPSILON,(strain<0?edge.materialCompression:edge.materialElastic)+edge.materialHardening*strain*strain);
  const compliance=1/(stiffness*dt*dt);
  const correction=(length-target)/(length*(inv[a]+inv[b]+compliance));
  m.p[a].addScaledVector(delta,correction*inv[a]);m.p[b].addScaledVector(delta,-correction*inv[b]);
 }
}
// An invalid fragment may not consume the entire outfit's stored work.
// Derive each original edge's permissible elastic energy from its
// accepted constitutive energy plus the actual incident kinetic work and
// measured moving-body contact work. The repair contracts only actual
// violating material displacements toward the last accepted endpoint.
export function boundFittedMaterialWork(m,old,incoming,contacts,dt){
 const s=constraints(m),edges=[...s.edges.values()],n=m.p.length;
 if(!s.fittedIncident||s.fittedIncident.edges!==s.edges){
   const rows=Array.from({length:n},()=>[]);
   for(const [k,e] of edges.entries()){rows[e.a].push(k);rows[e.b].push(k);}
   s.fittedIncident={edges:s.edges,rows};
 }
 const incident=s.fittedIncident.rows,available=new Float64Array(n),limits=new Float64Array(edges.length*2);
 const delta=m.p.map((p,i)=>p.clone().sub(old[i]));
 const parent=Int32Array.from({length:n},(_,i)=>i),size=new Uint32Array(n).fill(1),scale=new Float64Array(n).fill(1);
 const safe=new Float64Array(edges.length).fill(1);
 const root=i=>{while(parent[i]!==i){parent[i]=parent[parent[i]];i=parent[i];}return i;};
 for(let i=0;i<n;i++){
   const inv=s.inv[i];let work=inv?incoming[i].lengthSq()/(2*inv):0;
   for(const r of contacts?.get(i)??[])work+=Math.max(0,r.impulseNs*r.bodyTravel.dot(r.normal)/dt);
   available[i]=work/Math.max(1,incident[i].length);
 }
 const extension=(k,h,L,E)=>Math.sqrt(Math.max(0,4*E/(k+Math.sqrt(k*k+4*h*E/(L*L)))));
 const base=V(),q=V();
 // A uniform material-island interpolation remains inside the
 // actual allowed strain interval over its complete path from the
 // known accepted endpoint. Compute the first boundary, not a cap.
 function lastSafe(test,end){let lo=0,hi=end;while(hi-lo>Number.EPSILON*32){const mid=(lo+hi)*.5;if(test(mid))lo=mid;else hi=mid;}return lo;}
 for(const [k,e] of edges.entries()){
   const {a,b}=e,L=e.materialLength,prior=old[a].distanceTo(old[b]),energy=interactiveEdgeEnergy(e,prior,L)+available[a]+available[b],hard=e.materialHardening;
   if(!(L>0&&Number.isFinite(energy)&&energy>=0))throw RangeError('Unbound local material work');
   const lower=Math.max(0,L-extension(Math.max(Number.EPSILON,e.materialCompression),hard,L,energy));
   const upper=L+extension(Math.max(Number.EPSILON,e.materialElastic),hard,L,energy);
   const lo=Math.min(prior,lower),hi=Math.max(prior,upper),tol=Number.EPSILON*64*Math.max(1,hi);
   limits[2*k]=Math.max(0,lo-tol);limits[2*k+1]=hi+tol;
   base.subVectors(old[b],old[a]);q.subVectors(delta[b],delta[a]);
   const at=t=>{const x=base.x+t*q.x,y=base.y+t*q.y,z=base.z+t*q.z;return x*x+y*y+z*z;};
   const min2=limits[2*k]**2,max2=limits[2*k+1]**2;
   let end=1;if(at(1)>max2)end=lastSafe(t=>at(t)<=max2,1);
   const denom=q.lengthSq(),tmin=denom>0?Math.max(0,Math.min(1,-base.dot(q)/denom)):0;
   if(tmin>0&&at(tmin)<min2)end=Math.min(end,lastSafe(t=>at(t)>=min2,tmin));
   safe[k]=end;
 }
 // Simultaneous actual invalid edges create coherent material islands.
 // Every union reduces the number of distinct islands; all within-island
 // edges have a precomputed safe prefix. No per-edge correction queue,
 // oscillating rewrites, fixed retry count, or global garment reset.
 for(;;){
   let merged=false,lowered=false;
   for(const [k,e] of edges.entries()){
     let a=root(e.a),b=root(e.b);
     if(a===b){if(scale[a]>safe[k]){scale[a]=safe[k];lowered=true;}continue;}
     const u=scale[a],v=scale[b],x=old[e.b].x+v*delta[e.b].x-old[e.a].x-u*delta[e.a].x,
       y=old[e.b].y+v*delta[e.b].y-old[e.a].y-u*delta[e.a].y,
       z=old[e.b].z+v*delta[e.b].z-old[e.a].z-u*delta[e.a].z,
       L=Math.hypot(x,y,z);
     if(L>=limits[2*k]&&L<=limits[2*k+1])continue;
     if(size[a]<size[b])[a,b]=[b,a];
     parent[b]=a;size[a]+=size[b];scale[a]=Math.min(u,v,safe[k]);merged=true;
   }
   if(!merged&&!lowered)break;
 }
 const changed=new Set();
 for(let i=0;i<n;i++){
   const x=scale[root(i)];if(x<1){m.p[i].copy(old[i]).addScaledVector(delta[i],x);changed.add(i);}
 }
 for(const [k,e] of edges.entries()){
   const L=m.p[e.a].distanceTo(m.p[e.b]),tol=Number.EPSILON*64*Math.max(1,limits[2*k+1]);
   if(!(L>=limits[2*k]-tol&&L<=limits[2*k+1]+tol))throw RangeError('Local fitted work remained invalid');
 }
 return changed;
}
export function dampFittedMaterialVelocity(m,velocities,dt){
 const s=constraints(m),n=V(),relative=V();
 for(const e of s.edges.values()){
   const {a,b}=e,inv=s.inv[a]+s.inv[b];
   if(!(inv>0)||!(e.materialViscous>0))continue;
   n.subVectors(m.p[b],m.p[a]);const length=n.length();if(!(length>0))continue;n.divideScalar(length);
   const rate=relative.subVectors(velocities[b],velocities[a]).dot(n);
   const impulse=rate*(-Math.expm1(-e.materialViscous*inv*dt))/inv;
   velocities[a].addScaledVector(n,impulse*s.inv[a]);velocities[b].addScaledVector(n,-impulse*s.inv[b]);
 }
}
export function dissipateFittedContactVelocity(v,incoming,inv,dt,rows){
 const body=V(),relative=V(),tangent=V(),before=V();
 for(const r of rows??[]){
   body.copy(r.bodyTravel).divideScalar(dt);relative.subVectors(v,body);
   before.subVectors(incoming,body);
   // Cloth against a support has no restitution spring. Do not turn
   // a positional penetration repair into a new outward impulse.
   const normal=relative.dot(r.normal),allowed=Math.max(0,before.dot(r.normal));
   relative.addScaledVector(r.normal,Math.min(allowed,Math.max(0,normal))-normal);
   tangent.copy(relative).addScaledVector(r.normal,-relative.dot(r.normal));
   const speed=tangent.length(),normalChange=r.impulseNs*inv;
   if(speed>0){
     const change=speed<=r.staticFriction*normalChange?speed:Math.min(speed,r.kineticFriction*normalChange);
     relative.addScaledVector(tangent,-change/speed);
   }
   v.copy(body).add(relative);
 }
 return v;
}
function* interactiveIntegrate(meshes,shapes,seams,handles,options){
 const {dt=H,gravity=9.81,profile}=options,passes=options.passes??1;
 const links=[];
 for(const h of handles){const a=binding(meshes,h);if(a)links.push({a,h,lambda:0});}
 for(const h of seams){const a=binding(meshes,h.a),b=binding(meshes,h.b);if(a&&b)links.push({a,b,h,lambda:0});}
 // The approximate law is bound before prediction and remains stable until
 // material resolution/topology genuinely changes, even on rollback.
 const rests=new Map(meshes.map(m=>[m,interactiveEdges(constraints(m))]));
 let handleWorkJ=0;
 for(const l of links)if(!l.b&&l.h.origin&&!l.h.origin.equals(l.h.goal)){
   const before=elasticWork({...l,h:{...l.h,goal:l.h.origin}}),after=elasticWork(l);
   handleWorkJ+=Math.max(0,after-before);
 }
 const start=new Map(meshes.map(m=>[m,m.p.map(p=>p.clone())]));
 const incoming=options.passiveFitted?new Map(meshes.map(m=>{
   const {r}=constraints(m),decay=Math.exp(-r.drag*dt),h=m.stepSeconds??dt;
   return [m,m.p.map((p,i)=>{const v=p.clone().sub(m.prev[i]).multiplyScalar(decay/h);v.y-=gravity*dt;return v;})];
 })):null;
 const predictedJ=meshes.reduce((sum,m)=>{
  const {inv,r}=constraints(m),decay=Math.exp(-r.drag*dt),h=m.stepSeconds??dt;
  return sum+m.p.reduce((n,p,i)=>{const v=p.clone().sub(m.prev[i]).multiplyScalar(decay/h);v.y-=gravity*dt;return n+(inv[i]?v.lengthSq()/(2*inv[i]):0);},0);
 },0);
 const response=yield* advance(meshes,shapes,links,{...options,dt,passes,gravity,layered:meshes.length>1||seams.length>0,interactiveRests:rests,physicalContact:options.physicalContact?(ms,h,stage)=>options.physicalContact(ms,h,0,1,stage):undefined});
 let kineticJ=0,maxTravelM=0;
 for(const m of meshes){const old=start.get(m),{inv}=constraints(m);for(let i=0;i<m.p.length;i++){
  const d=m.p[i].distanceTo(old[i]);maxTravelM=Math.max(maxTravelM,d);
  kineticJ+=inv[i]?d*d/(2*inv[i]*dt*dt):0;
 }}
 // Position constraints do not create kinetic energy. Retain actual
 // displacement direction while removing numerical projection energy;
 // observed actuator/contact work is the available external budget.
 const external=Math.max(0,response.workBoundJ)+handleWorkJ;
 let budget=predictedJ+external;
 // A previously stored deformation may release elastic work. Account for it
 // conservatively across all articles, instead of assuming a fixed limit.
 let storedJ=0;
 for(const m of meshes){const s=constraints(m),r=rests.get(m),old=start.get(m);let i=0;
   for(const edge of s.edges.values())storedJ+=interactiveEdgeEnergy(edge,old[edge.a].distanceTo(old[edge.b]),r[i++]);
 }
 let repaired=0;
 for(const m of meshes)repaired+=repairInteractiveFragments(m,constraints(m),rests.get(m),start.get(m),budget+storedJ).size;
 // Actual fitted contact repair is done after the energy correction,
 // before retained velocity and constitutive history are committed.
 const repairBegan=profile&&performance.now();
  const surfaceRepair=options.interactiveRepair?.(meshes,dt,start,incoming);
  if(profile)profile.interactiveRepairMs=(profile.interactiveRepairMs??0)+performance.now()-repairBegan;
 if(surfaceRepair){repaired+=surfaceRepair.count??0;const work=surfaceRepair.workBoundJ??0;
   if(!Number.isFinite(work))throw RangeError('Invalid fitted repair work');
   response.workBoundJ+=work;budget+=Math.max(0,work);
 }
 if(repaired){kineticJ=0;maxTravelM=0;for(const m of meshes){const old=start.get(m),{inv}=constraints(m);for(let i=0;i<m.p.length;i++){const d=m.p[i].distanceTo(old[i]);maxTravelM=Math.max(maxTravelM,d);kineticJ+=inv[i]?d*d/(2*inv[i]*dt*dt):0;}}}
 // The fitted surface must not promote high frequency correction
 // jitter into next-step kinetic energy. Use calibrated membrane
 // viscosity and actual inelastic Coulomb contact reactions.
 let fittedVelocity,projectionBeforeDamping=kineticJ;
 if(options.passiveFitted){
   fittedVelocity=new Map();kineticJ=0;
   for(const m of meshes){
     const old=start.get(m),{inv}=constraints(m),v=m.p.map((p,i)=>p.clone().sub(old[i]).divideScalar(dt));
     dampFittedMaterialVelocity(m,v,dt);
     const contacts=options.fittedVelocityContacts?.get(m);
     for(let i=0;i<v.length;i++){
       if(contacts?.has(i))dissipateFittedContactVelocity(v[i],incoming.get(m)[i],inv[i],dt,contacts.get(i));
       kineticJ+=inv[i]?v[i].lengthSq()/(2*inv[i]):0;
     }
     fittedVelocity.set(m,v);
   }
 }
 const scale=kineticJ>budget?Math.sqrt(budget/kineticJ):1;
 for(const m of meshes){const old=start.get(m);for(let i=0;i<m.p.length;i++){
  const v=fittedVelocity?fittedVelocity.get(m)[i].multiplyScalar(dt*scale):m.p[i].clone().sub(old[i]).multiplyScalar(scale);
  m.prev[i].copy(m.p[i]).sub(v);
  if(!m.p[i].toArray().every(Number.isFinite)||!m.prev[i].toArray().every(Number.isFinite))throw RangeError('Nonfinite interactive material');
 }m.stepSeconds=dt;m.refinement=0;endShell(constraints(m),dt);let edge=0;m.tension=0;
 const {inv}=constraints(m);
 let membraneJ=0,kineticJ=0,gravityJ=0;
 for(const e of constraints(m).edges.values()){const length=rests.get(m)[edge++],actual=m.p[e.a].distanceTo(m.p[e.b]);if(length>0)m.tension=Math.max(m.tension,actual/length-1);membraneJ+=interactiveEdgeEnergy(e,actual,length);}
 for(const [i,p] of m.p.entries())if(inv[i]){kineticJ+=p.distanceToSquared(m.prev[i])/(2*inv[i]*dt*dt);gravityJ+=gravity*p.y/inv[i];}
 m.interactiveEnergy={membraneJ,bendingJ:0,kineticJ,gravityJ,totalJ:membraneJ+kineticJ+gravityJ};
 }
 if(!response.contactFeasible||!Number.isFinite(kineticJ+budget+maxTravelM))throw RangeError('Invalid interactive material contact');
 const report={checked:true,fullWorkChecked:false,quality:'interactive-position',substeps:1,retries:0,iterationRetries:0,maxAcceptedSweeps:passes,
   unresolvedJ:0,workBoundJ:response.workBoundJ,capsuleWorkJ:response.capsuleWorkJ,handleWorkJ,
   approximation:{kineticPredictedJ:predictedJ,projectionKineticJ:projectionBeforeDamping,...(fittedVelocity?{dampedKineticJ:kineticJ}:{}),retainedKineticJ:kineticJ*scale*scale,velocityScale:scale,maxTravelM,repairedFragments:repaired}};
 const endpointBegan=profile&&performance.now();
  const measured=options.interactiveEndpoint?.(report);if(profile)profile.endpointMs+=performance.now()-endpointBegan;if(!measured?.accepted)throw RangeError('Interactive endpoint outside measured contact resolution');report.approximation.endpoint=measured;
 return report;
}
function* advance(meshes,shapes,links,{dt=H,passes=6,gravity=9.81,profile,track,layered,shouldYield,physicalContact,physicalContactEachSweep=false,globalPhysicalQuery,interactiveRests,passiveFitted=false}={}){
 if(!(dt>0&&Number.isFinite(dt)&&Number.isInteger(passes)&&passes>0))throw RangeError('Invalid cloth step');
 let workBoundJ=0,capsuleWorkJ=0,contactFeasible=true;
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
   m.stepSeconds=dt;if(!interactiveRests)beginShell(shell,dt);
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

 const trial=layered?{seamAdjacency:boundarySeamAdjacency(links)}:undefined;
 for(let pass=0;pass<passes;pass++){
   for(const m of meshes){const s=constraints(m);s.trialNormals?.clear();if(interactiveRests){const began=profile&&performance.now();solveInteractiveShell(s,dt,interactiveRests.get(m));if(profile)profile.interactiveShellMs=(profile.interactiveShellMs??0)+performance.now()-began;}else solveShell(s,dt,profile);}
   const beforeLinks=profile&&performance.now();
   for(const link of links)connect(link,dt);
   const beforeContacts=profile&&performance.now();
   if(profile)profile.gripSeamMs+=beforeContacts-beforeLinks;
   if(track)for(const m of meshes)observe(track.get(m),m);
   const check=layered||pass===Math.floor((passes-1)/2)||pass===passes-1;
   const beforeSelf=profile&&performance.now();
   if(check&&!passiveFitted)softContacts(meshes,constraints,dt,profile,trial);
   if(profile)profile.selfMs+=performance.now()-beforeSelf;
   for(const m of meshes){
     const s=constraints(m),{r,inv}=s,local=nearby.get(m);
     const beforeSweep=profile&&performance.now();
     const projection=projectCapsules(m,local,inv,dt);
     const beforeProjection=profile&&performance.now();
     if(profile)profile.capsuleMs+=beforeProjection-beforeSweep;
     m.contactEstimate.forceN+=projection.normalImpulseNs/dt;
     workBoundJ+=projection.workBoundJ;
     capsuleWorkJ+=projection.signedWorkJ??0;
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
     if(profile)profile.rigidMs+=performance.now()-beforeProjection;
     if(track)observe(track.get(m),m);
   }
   if(physicalContact&&physicalContactEachSweep){
     const pending=physicalContact(meshes,dt,{pass,final:pass===passes-1}),r=pending?.next?yield* pending:pending;
     workBoundJ+=typeof r==='number'?r:r?.workBoundJ??0;
     if(track)for(const m of meshes)observe(track.get(m),m);
     if(pass===passes-1&&r?.feasible===false)contactFeasible=false;
   }
   if(profile)profile.contactMs+=performance.now()-beforeContacts;
   if(shouldYield?.())yield;
 }
 if(physicalContact&&!physicalContactEachSweep){
   const pending=physicalContact(meshes,dt,{pass:passes-1,final:true}),r=pending?.next?yield* pending:pending;
   workBoundJ+=typeof r==='number'?r:r?.workBoundJ??0;
   if(track)for(const m of meshes)observe(track.get(m),m);
   if(r?.feasible===false)contactFeasible=false;
 }
 for(const m of meshes){
   const s=constraints(m);
   if(s.history)for(let i=0;i<m.p.length;i++){
     m.prev[i].x+=s.history[2*i];m.prev[i].z+=s.history[2*i+1];
   }
   const beginHistory=profile&&performance.now();
   if(!interactiveRests)endShell(s,dt);
   if(profile)profile.historyMs+=performance.now()-beginHistory;
 }
 for(const {a,b,h,lambda} of links){
   const length=materialAttachmentPoint(a).distanceTo(b?materialAttachmentPoint(b):h.goal);
   h.forceEstimateN=lambda/(dt*dt);
   if(b)h.strain=Math.max(0,length-h.slack);
   else h.slipM=length;
 }
 return {workBoundJ,capsuleWorkJ,contactFeasible};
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
 saved.clearance=m.requireClearance;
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
 if(saved.clearance)m.requireClearance=true;else delete m.requireClearance;
 m.refinement=saved.refinement;m.refinementPhase=saved.phase;
}
// Untangling is an inverse problem when there is no longer a valid t=0
// separating plane. Query actual edge/triangle crossings in addition to
// the usual distance witnesses. A private query owner avoids aliasing a
// dynamic body's inverse masses with the static query's zero masses.
function crossings(owner,edges){
 const query=kinematicTriangleQuery(owner),hits=[],box=new T.Box3();
 const u=V(),v=V(),d=V(),h=V(),q=V(),r=V(),p=owner.p;
 for(const {a,b} of edges.values()){
   const x=p[a],y=p[b];d.subVectors(y,x);
   query(box.setFromPoints([x,y]),face=>{
     if(face.includes(a)||face.includes(b))return;
     const t=p[face[0]];
     u.subVectors(p[face[1]],t);v.subVectors(p[face[2]],t);
     h.crossVectors(d,v);const det=u.dot(h);
     if(Math.abs(det)<=Number.EPSILON*Math.sqrt(u.lengthSq()*h.lengthSq()))return;
     q.subVectors(x,t);const i=q.dot(h)/det;
     if(i < -1e-10||i>1+1e-10)return;
     r.crossVectors(q,u);const j=d.dot(r)/det;
     if(j < -1e-10||i+j>1+1e-10)return;
     const f=v.dot(r)/det;
     if(f>1e-8&&f<1-1e-8)hits.push([a,b,face,f,[1-i-j,i,j]]);
   });
 }
 return hits;
}

// Least-squares predictor for an infeasible contact set. The linearized
// system is M + h²K + Jᵀ W J. W is scaled by each constraint's effective
// mass. The Krylov limit is only a search budget. The resulting direction
// never certifies contact or produces a physical force or work allowance.
function restorationDirection({mass,gradient,diag,terms},rows,k=1){
 const n=mass.length, x=new Float64Array(n),rhs=gradient?gradient.map(v=>-v):new Float64Array(n)
 // implicitContactMetric emits all xyz axes together for each free node.
 // The contact rows have the same 3x3 structure. Build the current pattern
 // from these exact stencils, including zero entries. Only the scalar
 // diagonal was inserted before the first term in the original rows.
 // A new solve can have different contacts, skipped degenerate faces or
 // changed topology. Reuse this structure only during its Krylov products.
 const blocks=Array.from({length:n/3},()=>new Map())
 for(const {idx} of terms)for(let i=0;i<idx.length;i+=3){
   const row=blocks[idx[i]/3]
   for(let j=0;j<idx.length;j+=3)row.set(idx[j],0)
 }
 for(const {gradient:g} of rows)for(const i of g.keys())for(const j of g.keys())blocks[i].set(3*j,0)
 const starts=new Int32Array(blocks.length+1)
 for(let i=0;i<blocks.length;i++)starts[i+1]=starts[i]+blocks[i].size
 const cols=new Int32Array(starts[blocks.length]),values=new Float64Array(9*cols.length)
 for(let i=0,at=0;i<blocks.length;i++){
   const row=blocks[i]
   for(const j of row.keys()){
     row.set(j,9*at);cols[at++]=j
   }
   const slot=row.get(3*i)
   if(slot!==undefined)for(let a=0;a<3;a++)values[slot+4*a]=mass[3*i+a]
 }
 const tmp=new Float64Array(9)
 for(const {idx,G,tangent:T} of terms){
   for(let i=0;i<idx.length;i+=3){
     for(let a=0;a<3;a++)for(let u=0;u<T.length;u++){
       let s=0;for(let t=0;t<T.length;t++)s+=G[i+a][t]*T[t][u]
       tmp[3*a+u]=s
     }
     for(let j=0;j<idx.length;j+=3){
       let slot=blocks[idx[i]/3].get(idx[j])
       for(let a=0;a<3;a++)for(let b=0;b<3;b++){
         let v=0;for(let t=0;t<T.length;t++)v+=tmp[3*a+t]*G[j+b][t]
         values[slot]=(values[slot]||0)+v;slot++
       }
     }
   }
 }
 for(const {gradient:g,depth} of rows){
   let c=0
   for(const [i,v] of g)c+=v.lengthSq()/mass[3*i]
   const rho=k/c
   for(const [i,v] of g){
     for(let a=0;a<3;a++){
       tmp[a]=v.getComponent(a)*rho
       rhs[3*i+a]+=tmp[a]*depth
     }
     for(const [j,w] of g){
       let slot=blocks[i].get(3*j)
       for(let a=0;a<3;a++)for(let b=0;b<3;b++){
         values[slot]=(values[slot]||0)+tmp[a]*w.getComponent(b);slot++
       }
     }
   }
 }
 for(let i=0;i<blocks.length;i++){
   const slot=blocks[i].get(3*i)
   for(let a=0;a<3;a++)diag[3*i+a]=slot===undefined?mass[3*i+a]:values[slot+4*a]
 }
 let d=rhs.map((v,i)=>v/diag[i]),z=0,y=new Float64Array(n)
 for(let i=0;i<n;i++)z+=d[i]*rhs[i]
 for(let it=0;it<80&&z>1e-19;it++){
   let dot=0
   for(let r=0;r<blocks.length;r++){
     // Diagonal first, then exactly the original column insertion order
     // for each axis. Do not group partial sums of neighboring columns.
     const i=3*r
     let a=0+d[i]*diag[i],b=0+d[i+1]*diag[i+1],c=0+d[i+2]*diag[i+2]
     for(let l=starts[r];l<starts[r+1];l++){
       const j=cols[l],p=9*l,u=d[j],v=d[j+1],w=d[j+2]
       if(i!==j)a+=u*values[p]
       a+=v*values[p+1];a+=w*values[p+2]
       b+=u*values[p+3]
       if(i!==j)b+=v*values[p+4]
       b+=w*values[p+5]
       c+=u*values[p+6];c+=v*values[p+7]
       if(i!==j)c+=w*values[p+8]
     }
     y[i]=a;y[i+1]=b;y[i+2]=c
     dot+=a*d[i];dot+=b*d[i+1];dot+=c*d[i+2]
   }
   if(!(dot>0))break;const a=z/dot;let next=0
   for(let i=0;i<n;i++){x[i]+=d[i]*a;rhs[i]-=y[i]*a;next+=rhs[i]**2/diag[i]}
   for(let i=0;i<n;i++)d[i]=rhs[i]/diag[i]+d[i]*next/z
   z=next
 }
 return x
}

// Local and coarse estimates of the side of an existing crossing. Diffuse
// a copy of the incident one-ring field only. These points are neither
// material targets nor possible output positions. The final certificate
// uses unsmoothed nonlinear distances, independent of the guide.
function separatingField(s){
 let guide=s.m.p.map(v=>v.clone());
 for(let j=0;j<60;j++)guide=guide.map((v,i)=>{
   const sum=V(),adj=s.neighbors[i];
   for(const k of adj)sum.add(guide[k]);
   return adj.size?sum.multiplyScalar(.5/adj.size).addScaledVector(v,.5):v;
 });
 return guide;
}
const gapTolerance=1e-8;
function staticContacts(m,s,shapes,dt,active=false){
 const self=softContacts([m],()=>s,dt,undefined,undefined,undefined,true,active);
 const rigid=projectCapsules(m,shapes,s.inv,dt,undefined,true,active);
 const maximum=r=>r.witnesses.reduce((d,w)=>Math.max(d,w.depth),0);
 return {self,rigid,selfM:maximum(self),rigidM:maximum(rigid),uncertain:self.uncertain+rigid.uncertain};
}
function recoveryRows(s,guide,axis,hits,contact,polish,orient){
 const p=s.m.p,h=s.mat.thickness,rows=[];
 function add(ids,w,n,depth){
   if(depth>gapTolerance&&n.lengthSq()>0)rows.push({gradient:new Map(ids.map((i,j)=>[i,n.clone().multiplyScalar(w[j])])),depth});
 }
 for(const [a,b,f,t,bary] of hits){
   const n=guide[a].clone().lerp(guide[b],t);
   f.forEach((i,j)=>n.addScaledVector(guide[i],-bary[j]));
   add([a,b,...f],[1-t,t,...bary.map(x=>-x)],n.normalize(),h);
 }
 function place({aIds,bIds,weights,normal,target,a},cap){
   const ids=cap?bIds:[...aIds,...bIds],w=cap?weights.slice(aIds.length):weights;
   const pos=V(),dir=V();
   ids.forEach((i,j)=>{pos.addScaledVector(p[i],w[j]);dir.addScaledVector(guide[i],w[j]);});
   if(cap){
     aIds.forEach((i,j)=>{pos.addScaledVector(a.p[i],weights[j]);dir.addScaledVector(a.p[i],weights[j]);});
     if(orient)dir.normalize().lerp(axis,.4);
   }
   const threshold=cap?(polish?.1:.6):(polish?.9:.1);
   const n=orient&&dir.lengthSq()>1e-10&&normal.dot(dir.normalize())<threshold?dir:normal;
   const radius=h*(cap?(polish?.75:3):(polish?.5:1));
   const deficit=target-pos.dot(n);
   // A small interior step avoids dithering between boundary constraints.
   const interior=polish&&!orient&&deficit>gapTolerance?100*gapTolerance:0;
   add(ids,w,n,Math.min(deficit+interior,radius));
 }
 for(const w of contact.self.witnesses)place(w,false);
 for(const w of contact.rigid.witnesses)place(w,true);
 p.forEach((v,i)=>{if(v.y<h/2)add([i],[1],V(0,1,0),h/2-v.y);});
 return rows;
}

// The unobserved history of an already crossed surface cannot be replayed
// as a normal CCD step. Keep the input immutable until we find a feasible,
// passive endpoint. No inferred motion of the body is credited as work.
function* recoverCrossings(shell,shapes,dt,gravity,initialEnergy,shouldYield,trace){
 const source=shell.m,prior=source.stepSeconds??dt,p=source.p.map(v=>v.clone());
 const m={...source,relaxedStrain:source.relaxedStrain?.slice(),p,prev:p,contacts:{},contactNodes:{},stepSeconds:dt};
 const s=makeShell(m),h=m.material.thickness;
 if(s.inv.some((v,i)=>!(v>0)||v!==shell.inv[i]))return null;
 const first=crossings(m,s.edges);
 if(!first.length)return null;
 const initial=staticContacts(m,s,shapes,dt);
 const guide=separatingField(s),axis=V();
 for(const w of initial.rigid.witnesses)axis.addScaledVector(w.normal,w.depth);
 axis.normalize();
 const predicted=p.map((v,i)=>v.clone().addScaledVector(v.clone().sub(source.prev[i]),dt/prior)
   .setY(v.y+(v.y-source.prev[i].y)*dt/prior-gravity*dt**2));
 beginShell(s,dt);s.predicted=predicted;
 const solid=shapes.filter(o=>!o.segment),trial=V();
 const supports=[],box=new T.Box3(),old=V(),hit=V();
 const obstacles=solid;

 let iterations=0,peak=0;
 // First recover side order. A feasibility-only solve may leave very
 // high membrane energy. Relax against the actual material gradient,
 // then certify all exact distances again before any writeback.
 for(const stage of ['orient','separate','relax','certify']){
   const polish=stage!=='orient',relax=stage==='relax';
   for(let j=0;j<=(relax?79:polish?195:250);j++){
     if(shouldYield?.())yield;
     const hits=crossings(m,s.edges);
     const contact=staticContacts(m,s,shapes,dt);
     // Switch from the forced material predictor to minimum-norm
     // feasibility restoration when the crossing set has become sparse.
     if(!polish&&(hits.length<=Math.floor(first.length*.02)||j===250))break;
     const rows=recoveryRows(s,guide,axis,hits,contact,polish,!polish||stage==='separate'&&j<120);
     if(trace&&j%10===0)trace({decision:'restoration',polish,j,crossings:hits.length,
        selfM:contact.selfM,rigidM:contact.rigidM,rows:rows.length});
     if(!hits.length&&!rows.length&&!contact.uncertain&&contact.selfM<=gapTolerance&&contact.rigidM<=gapTolerance){
       // Check every solid against the endpoint, including ones outside
       // the original broad phase. A moving obstacle needs ordinary CCD.
       for(const v of p)for(const o of solid){
         if(o.bounds&&!o.bounds.containsPoint(v))continue;
         if(o.project(trial.copy(v),v)&&trial.distanceTo(v)>gapTolerance)return;
       }
       if(stage==='separate')break;
       if(!relax)return finishRecovery(shell,s,shapes,dt,gravity,initialEnergy,{iterations,peak,
         startCrossings:first.length,endCrossings:hits.length,startSelfM:initial.selfM,startRigidM:initial.rigidM,
         endSelfM:contact.selfM,endRigidM:contact.rigidM});
     }
     // A shorter metric horizon changes the preconditioner only. Time,
     // constitutive memory and strength are unchanged in every trial.
     rows.push(...supports);supports.length=0;
     const metric=implicitContactMetric(s,!relax&&polish?dt*(j>=120?.005:.1):dt,{gradient:!polish||relax});
     const x=restorationDirection(metric,rows,(relax?800:polish?(j>=120?4000:150):1800)*Math.min(20,Math.max(1,j/50)));
     const max=p.reduce((d,v,i)=>Math.max(d,trial.fromArray(x,3*i).length()),0);
     if(!(max>0&&Number.isFinite(max)))return;
     const radius=relax?.045*h:polish?.3*h:Math.max(.05*h,1.5*h*Math.exp(-j/100));
     const step=Math.min(relax?.18:polish?(j>=120?.95:.6):.45,radius/max);
     for(let i=0;i<p.length;i++){
       const v=p[i];old.copy(v);v.addScaledVector(trial.fromArray(x,3*i),step);
       for(const o of obstacles){
         if(o.bounds&&!o.bounds.intersectsBox(box.setFromPoints([v,old])))continue;
         hit.copy(v);
         if(o.project(v,old)){
           const dir=v.clone().sub(hit);
           if(dir.lengthSq()>1e-20)supports.push({gradient:new Map([[i,dir.normalize()]]),depth:0});
         }
       }
       if(v.y<h/2)supports.push({gradient:new Map([[i,V(0,1,0)]]),depth:0});
       v.y=Math.max(h/2,v.y);peak=Math.max(peak,v.distanceTo(source.p[i]));
     }
     iterations++;
   }
 }
}

// Velocity impulses at the reconstructed endpoint. Use the actual
// displacement for velocity, including the overlap displacement. Opposed
// weights preserve momentum at internal contacts. Only closing velocities
// can produce load and Coulomb friction, never the iteration multipliers.
function finishRecovery(shell,s,shapes,dt,gravity,initialEnergy,info){
 const {m,r,inv}=s,source=shell.m,contacts=staticContacts(m,s,shapes,dt,true);
 const delta=m.p.map((v,i)=>v.clone().sub(source.p[i]));
 const incoming=V(),outgoing=V();
 let mass=0,impulse=0,normalLoss=0,frictionLoss=0;
 for(let i=0;i<delta.length;i++){
   incoming.addScaledVector(V().subVectors(source.p[i],source.prev[i]),1/(inv[i]*(source.stepSeconds??dt)));
   mass+=1/inv[i];
 }
 // Split the incompatible rigid translation from the relative motion
 // of the reconstruction. The mass-orthogonal projection leaves every
 // internal relative velocity intact. Only actual body and support
 // impulses may change the momentum of the free component.
 const reconstructed=V(),external=V(),drag=Math.exp(-r.drag*dt);
 const target=incoming.clone().multiplyScalar(drag);
 target.y-=gravity*mass*dt;
 let rawKineticJ=0,projectedKineticJ=0,inertialDefectJ=0;
 const prior=source.stepSeconds??dt;
 const initial=shellEnergy(shell,prior);
 for(let i=0;i<delta.length;i++){
   reconstructed.addScaledVector(delta[i],1/(inv[i]*dt));
   rawKineticJ+=delta[i].lengthSq()/(2*inv[i]*dt*dt);
   const incomingStep=source.p[i].clone().sub(source.prev[i]).multiplyScalar(dt/prior);
   inertialDefectJ+=delta[i].distanceToSquared(incomingStep)/(2*inv[i]*dt*dt);
 }
 const common=target.clone().sub(reconstructed).multiplyScalar(dt/mass);
 for(let i=0;i<delta.length;i++){
   delta[i].add(common);
   projectedKineticJ+=delta[i].lengthSq()/(2*inv[i]*dt*dt);
 }
 function impact(ids,w,n,id){
   const travel=V();let den=0;
   for(let j=0;j<ids.length;j++){travel.addScaledVector(delta[ids[j]],w[j]);den+=inv[ids[j]]*w[j]**2;}
   const closing=-travel.dot(n);
   if(!(closing>0&&den>0))return;
   const slide=travel.addScaledVector(n,closing),length=slide.length();
   const stop=length<=r.staticFriction*closing?length:closing*r.kineticFriction;
   const correction=n.clone().multiplyScalar(closing);
   if(length)correction.addScaledVector(slide,-stop/length);
   for(let j=0;j<ids.length;j++)if(w[j]){
     const i=ids[j];delta[i].addScaledVector(correction,w[j]*inv[i]/den);
     if(id){
       (m.contactNodes[id]??=new Set()).add(i);
       external.addScaledVector(correction,w[j]/(den*dt));
     }
   }
   normalLoss+=.5*closing**2/(den*dt*dt);
   frictionLoss+=stop*(length-.5*stop)/(den*dt*dt);
   if(id){m.contacts[id]=true;impulse+=closing/(den*dt);}
 }
 for(const w of contacts.self.witnesses)impact([...w.aIds,...w.bIds],w.weights,w.normal);
 for(const w of contacts.rigid.witnesses)impact(w.bIds,w.weights.slice(w.aIds.length),w.normal,w.a.id);
 for(let i=0;i<delta.length;i++){
   const p=m.p[i];
   if(p.y<=m.material.thickness*.5+gapTolerance)impact([i],[1],V(0,1,0),'floor');
   for(const o of shapes)if(!o.segment&&o.distance&&o.distance(p)<=gapTolerance){
     // Recover an actual incoming face normal from the signed distance.
     const n=V();
     for(let j=0;j<3;j++){
       const a=V().setComponent(j,gapTolerance);
       n.setComponent(j,o.distance(p.clone().add(a))-o.distance(p.clone().sub(a)));
     }
     if(n.lengthSq())impact([i],[1],n.normalize(),o.id);
   }
   outgoing.addScaledVector(delta[i],1/(dt*inv[i]));
 }
 m.prev=m.p.map((v,i)=>v.clone().sub(delta[i]));
 const before=shellEnergy(s,dt);
 let viscosityJ=0,endpointStressWorkJ=0;
 // Separate the numerical work of using endpoint stresses from
 // Kelvin-Voigt dissipation. This is a diagnostic, never work credit.
 for(const t of s.tris){
   const {stress}=responseAt(r,t.e,t.q);
   for(let i=0;i<3;i++)endpointStressWorkJ+=t.A*stress[i]*(t.e[i]-t.start[i]);
 }
 // Reuse beginShell's signed dihedral calculation on the endpoint
 // without altering the initial strain or relaxation history.
 const endGeometry=makeShell({...m,prev:m.p});
 beginShell(endGeometry,dt);
 for(let i=0;i<s.bends.length;i++){
   const b=s.bends[i],turn=endGeometry.bends[i].start-b.start;
   const change=Math.atan2(Math.sin(turn),Math.cos(turn)),e=endGeometry.bends[i].start-b.rest;
   endpointStressWorkJ+=b.k*Math.atan2(Math.sin(e),Math.cos(e))*change;
   viscosityJ+=b.k*r.viscosity/dt*change**2;
 }
 for(const t of s.tris)for(let i=0;i<3;i++)for(let j=0;j<3;j++)
   viscosityJ+=t.A*r.viscosity/dt*(t.e[i]-t.start[i])*r.membrane[i][j]*(t.e[j]-t.start[j]);
 endShell(s,dt);
 const after=shellEnergy(s,dt),end=after.totalJ+after.gravityJ*(gravity/9.81-1);
 const relaxationJ=before.membraneJ-after.membraneJ;
 const net=end-initialEnergy,loss=viscosityJ+relaxationJ+normalLoss+frictionLoss;
 const residual=outgoing.clone().sub(target).sub(external).length();
 if(!Number.isFinite(net+loss+impulse+residual)||net+loss>1e-8||residual>1e-9)return;
 const stressDefectJ=endpointStressWorkJ-(before.membraneJ+before.bendingJ-initial.membraneJ-initial.bendingJ);
 const translationDefectJ=rawKineticJ-projectedKineticJ;
 const workResidualJ=net+loss+stressDefectJ+translationDefectJ+inertialDefectJ;
 if(!Number.isFinite(workResidualJ))return;
 Object.assign(info,{inertialDefectJ,stressDefectJ,translationDefectJ,workResidualJ,
   rawKineticJ,projectedKineticJ,reconstructedMomentum:reconstructed.toArray(),
   dragImpulseNs:incoming.clone().multiplyScalar(drag-1).toArray(),externalImpulseNs:external.toArray(),
   momentumResidualNs:residual,peakDisplacementM:Math.max(...m.p.map((v,i)=>v.distanceTo(source.p[i])))});
 Object.assign(info,{initialEnergy,end,viscosityJ,relaxationJ,normalLoss,frictionLoss,
   remainingBalanceJ:net+loss,normalImpulseNs:impulse,initialMomentum:incoming.toArray(),
   finalMomentum:outgoing.toArray(),gravityImpulseNs:-gravity*mass*dt});
 for(let i=0;i<m.p.length;i++){
   source.p[i].copy(m.p[i]);source.prev[i].copy(m.prev[i]);
 }
 if(m.relaxedStrain)for(let i=0;i<s.tris.length;i++)for(let j=0;j<3;j++)
   shell.tris[i].q[j]=source.relaxedStrain[i*3+j]=m.relaxedStrain[i*3+j];
 source.contacts=m.contacts;if(source.contactNodes)source.contactNodes=m.contactNodes;
 source.tension=m.tension;source.requireClearance=true;source.stepSeconds=dt;source.refinement=source.refinementPhase=0;
 source.contactEstimate={forceN:impulse/dt,model:'endpoint normal impulse / dt',uncertainty:'reconstructed contact'};
 return {reconstructed:true,substeps:0,retries:0,iterationRetries:0,maxAcceptedSweeps:info.iterations,
   unresolvedJ:0,checked:true,workBoundJ:0,handleWorkJ:0,capsuleWorkJ:0,recovery:info};
}

// The last projection against one surface can violate another. Solve
// the endpoint constraints together before publishing a recovered fold.
// Use a separate frozen owner so no stale t=0 feature or impulse is reused.
function* closeEndpoint(shell,shapes,dt,shouldYield){
 const source=shell.m, p=source.p.map(v=>v.clone());
 const m={...source,p,prev:p,contacts:{},contactNodes:{}},trial=V(),old=V();
 const solid=shapes.filter(o=>!o.segment),box=new T.Box3();
 const supports=[];
 const s=makeShell(m);
 for(let j=0;j<=96;j++){
   if(shouldYield?.())yield;
   const contact=staticContacts(m,s,shapes,dt);
   if(!contact.uncertain&&Math.max(contact.rigidM,contact.selfM)<=gapTolerance){
     if(crossings(m,s.edges).length)return;
     let maximum=0;
     for(let i=0;i<p.length;i++){
       const v=p[i];
       if(v.y<m.material.thickness*.5-gapTolerance)return;
       for(const o of solid)if(!o.bounds||o.bounds.containsPoint(v)){
         if(o.project(trial.copy(v),v)&&trial.distanceTo(v)>gapTolerance)return;
       }
       maximum=Math.max(maximum,v.distanceTo(source.p[i]));
     }
     for(let i=0;i<p.length;i++){
       // A correction acts across the outer interval. Retain the exact
       // velocity representation of the final (possibly short) substep.
       trial.subVectors(p[i],source.p[i]);
       source.prev[i].addScaledVector(trial,1-source.stepSeconds/dt);
       source.p[i].copy(p[i]);
     }
     return {iterations:j,maximumM:maximum,selfM:contact.selfM,rigidM:contact.rigidM};
   }
   const rows=recoveryRows(s,p,null,[],contact,true,false);
   if(!rows.length)return;
   rows.push(...supports);supports.length=0;
   // First use material compliance, then a local mass metric at
   // the last few nanometres of clearance.
   const horizon=dt*Math.max(.005,.25*Math.exp(-j/12));
   const x=restorationDirection(implicitContactMetric(s,horizon),rows,4000);
   for(let i=0;i<p.length;i++){
     const v=p[i];old.copy(v);
     v.addScaledVector(trial.fromArray(x,3*i),.95);
     for(const o of solid){
       if(o.bounds&&!o.bounds.intersectsBox(box.setFromPoints([v,old])))continue;
       trial.copy(v);
       if(o.project(v,old)){
         const dir=v.clone().sub(trial);
         if(dir.lengthSq()>1e-20)supports.push({gradient:new Map([[i,dir.normalize()]]),depth:0});
       }
     }
     if(v.y<m.material.thickness*.5){
       v.y=m.material.thickness*.5;
       supports.push({gradient:new Map([[i,V(0,1,0)]]),depth:0});
     }
   }
 }
}

// Optional accepted material endpoint receipts; unchanged integration.
export const acceptedMaterialSubsteps=Symbol("acceptedMaterialSubsteps");
export const acceptedFineHistory=Symbol("acceptedFineHistory");
function* integrate(meshes,shapes,seams,handles,{dt=H,passes=6,gravity=9.81,adaptive=true,preferIterations=false,strictLocalWork=false,profile,trace,shouldYield,physicalContact,physicalContactEachSweep=false,reconstruct=false,globalPhysicalQuery,captureMaterialSubsteps,deviceFineHistory,compactDeviceFineHistory=false},track,restart=false){
 const shells=meshes.map(constraints),layered=meshes.length>1||seams.length||meshes.some(m=>m.revision>0);
 const checkWork=adaptive;
 // Exhaust the usual subdivision budget before paying for four
 // extra halvings on a rejected step. Narrow cut faces can require a
 // much shorter interval during impact than adjacent broad faces.
 // Retain the same work test, collision checks and outer rollback.
 const initialDepthLimit=7,maxDepth=initialDepthLimit+(restart&&!restart.rebalance?4:0);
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
 const run=(colliders,seconds,n,from,to)=>advance(meshes,colliders,elastic,{dt:seconds,passes:n,gravity,profile,track,layered,shouldYield,physicalContactEachSweep,globalPhysicalQuery:globalPhysicalQuery?Object.assign((ms,h,opts)=>globalPhysicalQuery(ms,h,from,to,opts),{trace:globalPhysicalQuery.trace,batch:globalPhysicalQuery.batch}):undefined,physicalContact:physicalContact?(ms,h,stage)=>physicalContact(ms,h,from,to,stage):undefined});
 function total(){
   const at=profile&&performance.now();
   let sum=0;
   for(const s of shells){
     const e=shellEnergy(s,s.m.stepSeconds??dt);
     sum+=e.membraneJ+e.bendingJ+e.kineticJ+e.gravityJ*gravity/9.81;
   }
   for(const link of elastic)sum+=elasticWork(link);
   if(profile)profile.energyMs+=performance.now()-at;
   return sum;
 }
 const report={substeps:0,iterationRetries:0,retries:0,maxAcceptedSweeps:0,unresolvedJ:0,checked:!!checkWork,workBoundJ:0,handleWorkJ:0,capsuleWorkJ:0};
 const captured=meshes.filter(m=>captureMaterialSubsteps?.has(m.id)),history=[];
 if(captured.length)report[acceptedMaterialSubsteps]=history;
 const compactFines=compactDeviceFineHistory&&captured.length?meshes.map(m=>{
   if(!captured.includes(m))return null;
   const source=deviceFineHistory?.get(m.id),d=typeof source==='function'?source():source;
   return d?.initial?{...d,base:0,keep:[]}:null;
 }):[];
 const nativeFineEligible=!captured.length||compactFines.length&&captured.every(m=>compactFines[meshes.indexOf(m)]);
 function retainOuterEnvelope(candidate){
   if(!track)return;
   for(const [i,m] of meshes.entries()){
     const b=(candidate.candidate.articles?.[i]??candidate.candidate).sweptBounds;
     if(!b)throw Error('Missing native outer component sweep envelope');
     track.get(m).expandByPoint(V(...b.slice(0,3))).expandByPoint(V(...b.slice(3)));
   }
 }
 function retainCompactHistory(candidate){
   if(!captured.length)return true;
   const rows=meshes.map((m,i)=>({m,token:(candidate.candidate.articles?.[i]??candidate.candidate).fineToken}));
   if(captured.some(m=>!rows.find(r=>r.m===m)?.token))return false;
   for(const interval of candidate.intervals)history.push({...interval,rows:rows.filter(r=>captured.includes(r.m)).map(r=>({id:r.m.id,p:null,fineToken:r.token}))});
   return true;
 }

 // Reuse the previous accepted temporal resolution as a starting guess.
 // Test coarser intervals periodically and refine immediately on failure.
 const initial=checkWork&&!restart?shells.reduce((level,s)=>Math.max(level,s.m.refinement??0),0):0;
 const depth=restart?.depth??Math.min(maxDepth,initial&&!shells[0].m.refinementPhase?initial-1:initial);
 // A measured actuator travels with the swept hand. At fixed material
 // positions its work is the change in elastic potential, including slip.
 // Each trial reconstructs both endpoints so abandoned retries add no work.
 let energy=checkWork?total():0;
 const initialEnergy=energy;
 // A free connected component with demonstrably invalid initial topology
 // needs an inverse solve before sweep normals are meaningful. External
 // constraints, moving contacts and active seam assemblies stay coupled
 // to their original solver and rollback boundary.
 // An inverse solution is a candidate initial condition, never proof
 // of the unobserved sweep. Only isolated replay requests reconstruction.
 if(reconstruct&&checkWork&&!restart&&shells.length===1&&!elastic.length&&!physicalContact&&
    !shapes.some(o=>o.segment&&(!o.segment.a.equals(o.segment.oldA)||!o.segment.b.equals(o.segment.oldB)))&&
    shells[0].tris.some(t=>Math.max(...t.e)>1)){
   const restored=yield* recoverCrossings(shells[0],shapes,dt,gravity,initialEnergy,shouldYield,trace);
   if(restored===undefined){
     const e=new RangeError('No passive clearance solution for intersecting material');
     e.detail={ids:meshes.map(m=>m.id),initialEnergy,reason:e.message};
     throw e;
   }
   if(restored){
     if(track)observe(track.get(meshes[0]),meshes[0]);
     return restored;
   }
 }
 function* interval(from,to,level){
   const h=(to-from)*dt,tolerance=strictLocalWork?0:1e-8*(to-from);
   const start=energy,historyStart=history.length;
   for(const shell of shells)checkpoint(shell,level);
   const trialShapes=interpolateCapsules(shapes,from,to);
   function* trial(n){
     if(globalPhysicalQuery&&variationalDevice)variationalDevice.fallback?.("nondeclarative-global-contact-metric");
     if(profile){profile.trials++;profile.sweeps+=n;}
     let input=0,handleWorkJ=0;
     for(const link of driven){
       const {origin,goal}=link.source,target=link.h.goal;
       target.lerpVectors(origin,goal,from);
       const before=elasticWork(link);
       target.lerpVectors(origin,goal,to);
       const work=elasticWork(link)-before;
       handleWorkJ+=work;input+=Math.max(0,work);
     }
     let deviceResult;
     if(variationalDevice&&!globalPhysicalQuery){
       // The exact numerical rewind/rebase preserves the same resident
       // device topology through the existing adaptive retry tree.
       // Unsupported physical callbacks still use the original solver.
       if(checkWork&&!reconstruct){
         const skins=meshes.map(m=>physicalContact?deviceSurfaceFor(physicalContact,from,to,m,physicalContactEachSweep):null);
         const colliders=meshes.map(m=>intervalBoxes(m,trialShapes,elastic,h,gravity));
         const fines=meshes.map(m=>{
           const source=deviceFineHistory?.get(m.id),d=typeof source==='function'?source():source;if(!d?.initial)return null;
           const keep=[];
           for(const r of history){
             const row=r.rows.find(x=>x.id===m.id);
             if(!row)continue;if(!row.fineToken)return null;keep.push(row.fineToken);
           }
           return {...d,base:keep.at(-1)??0,keep};
         });
         if(colliders.every(c=>c&&!c.unsupported)&&(!physicalContact||skins.every(Boolean))){
           const start=profile&&performance.now();
           if(meshes.length===1)deviceResult=variationalDevice.solve(meshes[0],elastic,h,n,gravity,layered,colliders[0].boxes,colliders[0].capsules,skins[0],!!track,fines[0],level);
           else if(variationalDevice.solveCoupled)deviceResult=variationalDevice.solveCoupled(meshes,elastic,h,n,gravity,colliders,skins,!!track,fines,level);
           if(profile)profile.deviceTrialMs+=performance.now()-start;
         }else{variationalDevice.settle(false);variationalDevice.fallback?.(colliders.some(c=>c?.unsupported)?'unsupported-environment-collider:'+colliders.find(c=>c?.unsupported).unsupported:'nondeclarative-skin');}
       }else{variationalDevice.settle(false);variationalDevice.fallback?.(track?'component-swept-bound':reconstruct?'initial-placement-reconstruction':'unchecked-material-work');}
     }
     if(track&&deviceResult)for(const [i,m] of meshes.entries()){
       const b=(deviceResult.articles?.[i]??deviceResult).sweptBounds;
       if(!b)throw Error('Missing physical component sweep envelope');
       track.get(m).expandByPoint(V(...b.slice(0,3))).expandByPoint(V(...b.slice(3)));
       for(const {h,b} of elastic)if(!b&&h.id===m.id)track.get(m).expandByPoint(h.goal);
     }
     const result=deviceResult?(deviceResult.articles?applyCoupledInterval(meshes,elastic,h,deviceResult):applyDeviceInterval(meshes[0],elastic,h,deviceResult)):
       yield* run(trialShapes,h,n,from,to);
     const work=result.workBoundJ+input;
     const end=checkWork?total():0;
     const finite=result.contactFeasible&&Number.isFinite(end+work)&&shells.every(s=>Number.isFinite(s.m.tension+s.m.contactEstimate.forceN))
       &&elastic.every(({h})=>Number.isFinite(h.forceEstimateN+(h.strain??h.slipM)));
     const gain=finite?end-start-work:Infinity;
     if(trace)trace({ids:meshes.map(m=>m.id),from,to,level,passes:n,gain,work});
     return {gain,end,work,n,handleWorkJ,capsuleWorkJ:result.capsuleWorkJ,fineTokens:deviceResult?meshes.map((m,i)=>(deviceResult.articles?.[i]??deviceResult).fineToken):null};
   }
   function rewind(){
     if(profile)profile.rewinds++;
     for(const shell of shells)restore(shell,level);
     energy=start;history.length=historyStart;
   }
   let best=yield* trial(passes);
   // A contact already inside the support can be iteration-limited.
   // Try additional spatial sweeps first on those workloads. Accept only
   // under the same work test, and retain time subdivision as fallback.
   let extra;
   if(strictLocalWork&&best.gain>0){
     // Mirror native strict endpoints. A later negative gain cannot
     // cancel an unresolved local correction in this caller's receipt.
     let last=best;
     for(const factor of [2,4,8]){
       if(factor===8&&best!==last)break;
       rewind();report.iterationRetries++;
       last=yield* trial(factor*passes);
       if(last.gain<best.gain)best=last;
       if(best.gain<=0)break;
     }
     if(best.gain>0){
       rewind();
       if(level===maxDepth){
         if(Number.isFinite(best.gain))report.unresolvedJ+=best.gain;
         return false;
       }
       report.retries++;
       const middle=(from+to)/2;
       return (yield* interval(from,middle,level+1))&&(yield* interval(middle,to,level+1));
     }
   }
   if(preferIterations&&best.gain>tolerance&&level<maxDepth){
     rewind();report.iterationRetries++;
     extra=yield* trial(2*passes);
     if(extra.gain<=tolerance)best=extra;
   }
   // A deepest temporal leaf may still need spatial convergence. Retry
   // the same interval and work test from the exact prior state.
   if(preferIterations&&level===maxDepth&&best.gain>tolerance){
     for(const n of [2*passes,4*passes]){
       rewind();report.iterationRetries++;
       const candidate=yield* trial(n);
       if(candidate.gain<best.gain)best=candidate;
       if(best.gain<=tolerance||n===4*passes){
         if(candidate!==best&&Number.isFinite(best.gain)){rewind();best=yield* trial(best.n);}
         break;
       }
     }
   }
   const {substeps,workBoundJ,unresolvedJ,maxAcceptedSweeps,handleWorkJ,capsuleWorkJ}=report;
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
   // Replacing a refined branch must also discard every losing child's
   // measured work. The one-sided safety bound remains independent.
   report.handleWorkJ=handleWorkJ+best.handleWorkJ;
   report.capsuleWorkJ=capsuleWorkJ+best.capsuleWorkJ;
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
   if(captured.length)history.push({seconds:h,from,to,rows:captured.map(m=>({id:m.id,p:m.p.map(q=>q.clone()),fineToken:best.fineTokens?.[meshes.indexOf(m)]??0}))});
   energy=best.end;return true;
 }
 // The native worker now owns the complete adaptive work tree for
 // standalone or coupled articles with declarative contacts and driven handles.
 // The compact fine-history consumer and swept component bounds retain
 // accepted time and actual device state. Explicit intermediate geometry
 // observers and unsupported reconstruction keep the original path.
 let nativeOuter=false,nativeRejection=null;
 if(!globalPhysicalQuery&&variationalDevice?.solveOuter&&checkWork&&meshes.length===1&&!reconstruct&&nativeFineEligible&&!meshes[0].requireClearance){
   const m=meshes[0],skin=physicalContact?deviceSurfaceFor(physicalContact,0,1,m,physicalContactEachSweep):null;
   const colliders=intervalBoxes(m,shapes,elastic,dt,gravity,true);
   const supported=(!physicalContact||skin)&&
     colliders&&!colliders.unsupported;
   if(supported){
     const start=profile&&performance.now(),trials=variationalDevice.stats.attempts,sweeps=variationalDevice.stats.nativeOuterSweeps??0;
     const candidate=variationalDevice.solveOuter(m,elastic,dt,passes,gravity,layered,colliders.boxes,colliders.capsules,skin,depth,maxDepth,preferIterations,initialEnergy,compactFines[0]??null,!!track,strictLocalWork);
     if(profile){profile.deviceTrialMs+=performance.now()-start;profile.trials+=variationalDevice.stats.attempts-trials;profile.sweeps+=(variationalDevice.stats.nativeOuterSweeps??0)-sweeps;}
     if(candidate?.numericalOuterRejected)nativeRejection=candidate.report;
     else if(candidate){
       for(const link of driven)link.h.goal.copy(link.source.goal);
       applyDeviceInterval(m,elastic,candidate.finalDt,candidate.candidate);
       const actual=total(),gain=actual-initialEnergy-candidate.report.workBoundJ,tolerance=Math.max(1e-8,Math.sqrt(Number.EPSILON)*(Math.abs(initialEnergy)+Math.abs(actual)+Math.abs(candidate.report.workBoundJ)));
       if(Number.isFinite(actual)&&gain<=tolerance&&Math.abs(actual-candidate.report.end)<=tolerance&&retainCompactHistory(candidate)){
         m.contacts=candidate.contacts;if(m.contactNodes)m.contactNodes=candidate.nodes;
         m.contactEstimate.forceN=candidate.force;retainOuterEnvelope(candidate);energy=actual;nativeOuter=true;
         for(const k of ['substeps','retries','iterationRetries','maxAcceptedSweeps','workBoundJ','capsuleWorkJ','handleWorkJ','unresolvedJ'])report[k]=candidate.report[k];
         Object.defineProperty(report,'nativeOuter',{value:{trials:candidate.report.trials,sweeps:candidate.report.sweeps,acceptedSubsteps:candidate.report.substeps},enumerable:false});
       }else{restore(shells[0],'outer');for(const link of driven)link.h.goal.copy(link.source.origin);variationalDevice.settle(false);energy=initialEnergy;}
     }
   }
 }
 if(!globalPhysicalQuery&&variationalDevice?.solveCoupledOuter&&checkWork&&meshes.length>1&&!reconstruct&&nativeFineEligible&&!meshes.some(m=>m.requireClearance)){
   const skins=meshes.map(m=>physicalContact?deviceSurfaceFor(physicalContact,0,1,m,physicalContactEachSweep):null);
   const colliders=meshes.map(m=>intervalBoxes(m,shapes,elastic,dt,gravity,true));
   if((!physicalContact||skins.every(Boolean))&&colliders.every(c=>c&&!c.unsupported)){
     const start=profile&&performance.now(),trials=variationalDevice.stats.attempts,sweeps=variationalDevice.stats.nativeOuterSweeps??0;
     const candidate=variationalDevice.solveCoupledOuter(meshes,elastic,dt,passes,gravity,colliders,skins,depth,maxDepth,preferIterations,initialEnergy,compactFines,!!track,strictLocalWork);
     if(profile){profile.deviceTrialMs+=performance.now()-start;profile.trials+=variationalDevice.stats.attempts-trials;profile.sweeps+=(variationalDevice.stats.nativeOuterSweeps??0)-sweeps;}
     if(candidate?.numericalOuterRejected)nativeRejection=candidate.report;
     else if(candidate){
       for(const link of driven)link.h.goal.copy(link.source.goal);
       applyCoupledInterval(meshes,elastic,candidate.finalDt,candidate.candidate);
       const actual=total(),gain=actual-initialEnergy-candidate.report.workBoundJ,tolerance=Math.max(1e-8,Math.sqrt(Number.EPSILON)*(Math.abs(initialEnergy)+Math.abs(actual)+Math.abs(candidate.report.workBoundJ)));
       if(Number.isFinite(actual)&&gain<=tolerance&&Math.abs(actual-candidate.report.end)<=tolerance&&retainCompactHistory(candidate)){
         for(const [i,m] of meshes.entries()){const row=candidate.observations[i];m.contacts=row.contacts;if(m.contactNodes)m.contactNodes=row.nodes;m.contactEstimate.forceN=row.force;}
         retainOuterEnvelope(candidate);energy=actual;nativeOuter=true;
         for(const k of ['substeps','retries','iterationRetries','maxAcceptedSweeps','workBoundJ','capsuleWorkJ','handleWorkJ','unresolvedJ'])report[k]=candidate.report[k];
         Object.defineProperty(report,'nativeOuter',{value:{trials:candidate.report.trials,sweeps:candidate.report.sweeps,acceptedSubsteps:candidate.report.substeps},enumerable:false});
       }else{for(const shell of shells)restore(shell,'outer');for(const link of driven)link.h.goal.copy(link.source.origin);variationalDevice.settle(false);energy=initialEnergy;}
     }
   }
 }
 // Native numerical rejection is distinct from unsupported or failed
 // execution. Its worker has already restored the exact original state.
 // Apply the existing whole-interval recovery policy in the same native
 // session, not a redundant JS-per-substep replay of the rejected tree.
 if(nativeOuter&&strictLocalWork&&report.unresolvedJ>0){
   // Older workers ignore the optional header bit. Keep their failed
   // candidate out of the accepted state even across a mixed deployment.
   variationalDevice.settle(false);
   nativeRejection={...report,netWorkResidualJ:energy-initialEnergy-report.workBoundJ};
 }
 if(nativeRejection){
   const {netWorkResidualJ:gain,workBoundJ,workToleranceJ,unresolvedJ,retries,iterationRetries,substeps}=nativeRejection;
   const error=new RangeError('Unresolved cloth energy');
   error.detail={ids:meshes.map(m=>m.id),initialEnergy,gain,workBoundJ,workToleranceJ,unresolvedJ,retries,partial:!!nativeRejection.partial,nativeOuterRejected:true};
   if(!restart){
     const prior={depth,gain,retries,substeps};
     for(const factor of strictLocalWork?[2,4,1]:[1,2,4]){
       if(factor===1&&!depth&&substeps<2**maxDepth&&!nativeRejection.partial)continue;
       for(const shell of shells)restore(shell,'outer');
       for(const link of driven)link.h.goal.copy(link.source.origin);
       try{
         const next=yield* integrate(meshes,shapes,seams,handles,
           {dt,passes:passes*factor,gravity,adaptive,preferIterations:true,profile,trace,shouldYield,physicalContact,physicalContactEachSweep,globalPhysicalQuery,strictLocalWork,reconstruct,captureMaterialSubsteps,deviceFineHistory,compactDeviceFineHistory},
           track,factor===1?true:{depth:0,rebalance:true});
         next.restartedFrom=prior;
         next.retries+=retries+1;next.iterationRetries+=iterationRetries;
         return next;
       }catch(retry){
         if(!(retry instanceof RangeError&&retry.detail))throw retry;
         error.detail.retryGain=retry.detail.gain;
       }
     }
   }
   for(const shell of shells)restore(shell,'outer');
   for(const link of driven)link.h.goal.copy(link.source.origin);
   throw error;
 }
 const count=2**depth;
 if(!nativeOuter)for(let i=0;i<count;i++)if(!(yield* interval(i/count,(i+1)/count,depth))){
   if(strictLocalWork&&report.unresolvedJ>0)break;
   const error=new RangeError('Nonfinite cloth state');
   error.detail={ids:meshes.map(m=>m.id),from:i/count,to:(i+1)/count,depth,retries:report.retries};
   throw error;
 }
 if(checkWork&&shells.length===1&&meshes[0].requireClearance&&!elastic.length&&!physicalContact&&
    !shapes.some(o=>o.segment&&(!o.segment.a.equals(o.segment.oldA)||!o.segment.b.equals(o.segment.oldB)))){
   const closure=yield* closeEndpoint(shells[0],shapes,dt,shouldYield);
   const end=total();
   if(!closure||!Number.isFinite(end)||end>initialEnergy+1e-8){
     // Fixed penetration corrections are disproportionately costly at
     // very short h. Rebalance spatial and temporal resolution from
     // the original material state, never from the failed correction.
     if(!restart){
       for(const factor of [2,4]){
         restore(shells[0],'outer');
         try{
           const next=yield* integrate(meshes,shapes,seams,handles,
             {dt,passes:passes*factor,gravity,adaptive,preferIterations:true,profile,trace,shouldYield,physicalContact,physicalContactEachSweep,globalPhysicalQuery,strictLocalWork,captureMaterialSubsteps,deviceFineHistory,compactDeviceFineHistory},
             track,{depth:0,rebalance:true});
           next.restartedFrom={gain:end-initialEnergy,depth,substeps:report.substeps,passes:passes*factor};
           next.retries+=report.retries+1;
           return next;
         }catch(retry){
           if(!(retry instanceof RangeError&&retry.detail))throw retry;
         }
       }
     }
     const error=new RangeError('Unresolved endpoint contact or work');
     error.detail={ids:meshes.map(m=>m.id),initialEnergy,gain:end-initialEnergy,reason:error.message,closure};
     throw error;
   }
   report.clearance={...closure,changeJ:end-energy};
   const shell=shells[0];
   shell.m.tension=shell.tris.reduce((v,t)=>Math.max(v,t.e[0],t.e[1]),0);
   energy=end;
   if(track)observe(track.get(meshes[0]),meshes[0]);
 }
 // Catastrophic finite gain can precede a NaN by dozens of steps.
 // Reject a trial whose unexplained increase alone exceeds the entire
 // starting energy above the floor plus the bound for external work.
 // This is a failure detector, never a rescaling of positions or speed.
 const gain=energy-initialEnergy-report.workBoundJ;
 // If a free stationary-support problem exhausts the saved temporal
 // range, clamping the next trial back to that range can reintroduce
 // energy drift. Retry both temporal and spatial resolution together.
 // Every comparison starts with the same mesh and material history.
 const exhausted=initial===initialDepthLimit&&shells.length===1&&
   shells[0].checkpoints.outer.step<dt/(2**initialDepthLimit);
 if(exhausted&&!elastic.length&&!physicalContact&&report.workBoundJ===0&&
    !meshes[0].requireClearance&&report.unresolvedJ>1e-8&&
    !shapes.some(o=>o.segment&&(!o.segment.a.equals(o.segment.oldA)||!o.segment.b.equals(o.segment.oldB)))){
   const old=report.substeps;
   for(const scale of [4,8,16]){
     for(const s of shells)restore(s,'outer');
     try{
       const next=yield* integrate(meshes,shapes,seams,handles,
         {dt,passes:passes*scale,gravity,adaptive,preferIterations,profile,trace,shouldYield,physicalContact,physicalContactEachSweep,globalPhysicalQuery,strictLocalWork,captureMaterialSubsteps,deviceFineHistory,compactDeviceFineHistory},track,{depth:initialDepthLimit+2});
       const revised=total()-initialEnergy-next.workBoundJ;
       if(revised<=1e-8&&next.unresolvedJ<=(strictLocalWork?0:1e-8)){
         next.driftRetry={gain,revised,originalSubsteps:old,passes:passes*scale};
         next.retries+=report.retries+1;next.iterationRetries+=report.iterationRetries;
         return next;
       }
     }catch(e){
       if(!(e instanceof RangeError&&e.detail))throw e;
     }
   }
   const error=new RangeError('Passive refinement failed work test');
   error.detail={ids:meshes.map(m=>m.id),initialEnergy,gain,workBoundJ:0,retries:report.retries};
   throw error;
 }
 // Verify the signed energy balance over the *entire* accepted interval.
 // Positive local trial residuals can be offset by later physical
 // dissipation, but unexplained net creation of energy cannot accumulate
 // with the amount already stored in a strained textile. The square-root
 // roundoff allowance accounts for the composed nonlinear energy sums;
 // it depends on measured energy/work, never a strain or travel cap.
 const balanceTolerance=Math.max(1e-8,Math.sqrt(Number.EPSILON)*
   (Math.abs(initialEnergy)+Math.abs(energy)+Math.abs(report.workBoundJ)));
 report.netWorkResidualJ=gain;report.workToleranceJ=balanceTolerance;
 if(checkWork&&(gain>balanceTolerance||(strictLocalWork&&report.unresolvedJ>0))){
   const error=new RangeError('Unresolved cloth energy');
   error.detail={ids:meshes.map(m=>m.id),initialEnergy,gain,workBoundJ:report.workBoundJ,
     workToleranceJ:balanceTolerance,unresolvedJ:report.unresolvedJ,retries:report.retries,partial:strictLocalWork&&report.unresolvedJ>0};
   // The saved temporal depth is only a convergence hint. Reattempt with
   // a fresh spatial/temporal resolution from the exact prior checkpoint.
   // A static overlap insertion is not measured external work and must
   // be reconstructed explicitly rather than credited as energy.
   if(!restart){
     const prior={depth,gain,retries:report.retries,substeps:report.substeps};
     for(const factor of strictLocalWork?[2,4,1]:[1,2,4]){
       if(factor===1&&!depth&&report.substeps<2**maxDepth&&!error.detail.partial)continue;
       for(const s of shells)restore(s,'outer');
       try{
         const next=yield* integrate(meshes,shapes,seams,handles,
           {dt,passes:passes*factor,gravity,adaptive,preferIterations:true,profile,trace,shouldYield,physicalContact,physicalContactEachSweep,globalPhysicalQuery,strictLocalWork,reconstruct,captureMaterialSubsteps,deviceFineHistory,compactDeviceFineHistory},
           track,factor===1?true:{depth:0,rebalance:true});
         next.restartedFrom=prior;
         next.retries+=report.retries+1;next.iterationRetries+=report.iterationRetries;
         return next;
       }catch(retry){
         if(!(retry instanceof RangeError&&retry.detail))throw retry;
         error.detail.retryGain=retry.detail.gain;
       }
     }
   }
   throw error;
 }
 if(deviceFineHistory&&variationalDevice?.readFine&&history.length){
   const fine=new Map();
   for(const m of captured)if(deviceFineHistory.has(m.id)){
     const rows=history.flatMap(r=>r.rows.filter(x=>x.id===m.id));
     if(rows.length&&rows.every(x=>x.fineToken)){
       const q=variationalDevice.readFine(m,rows.at(-1).fineToken);if(q)fine.set(m.id,q);
     }
   }
   if(nativeOuter&&captured.some(m=>!fine.has(m.id))){
     for(const shell of shells)restore(shell,'outer');
     variationalDevice.settle(false);
     const compactRetry=yield* integrate(meshes,shapes,seams,handles,{dt,passes,gravity,adaptive,preferIterations,profile,trace,shouldYield,physicalContact,physicalContactEachSweep,globalPhysicalQuery,strictLocalWork,reconstruct,captureMaterialSubsteps,deviceFineHistory,compactDeviceFineHistory:false},track,restart);
     return compactRetry;
   }
   if(fine.size)report[acceptedFineHistory]=fine;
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
   delete s.m.interactiveRest;delete s.m.interactiveEnergy;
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
 if(profile)Object.assign(profile,{membraneMs:0,bendingMs:0,contactMs:0,gripSeamMs:0,orderedPairs:0,candidatePairs:0,
   capsuleMs:0,rigidMs:0,selfMs:0,refitMs:0,energyMs:0,trials:0,sweeps:0,rewinds:0,
   assemblyMs:0,predictorMs:0,faceGradientMs:0,hingeGradientMs:0,directionMs:0,lineSearchMs:0,
   lineAccepted:0,lineEvaluations:0,historyMs:0,endpointMs:0,deviceTrialMs:0});
 const rollback=transaction(meshes,[...seams,...handles]);
 variationalDevice?.beginFrame?.(meshes);
 try{
   // Run the assembly's geometric postcondition before discarding the
   // shared transaction. A failed endpoint restores history and contacts.
   const checkEndpoint=report=>{
     const start=profile&&performance.now();
     try{options.validateEndpoint?.(report);}
     finally{if(profile)profile.endpointMs+=performance.now()-start;}
   };
   const validated=report=>{
     checkEndpoint(report);
     variationalDevice?.settle(report.checked&&!report.rejected&&report.accepted!==false);
     variationalDevice?.endFrame?.(report);
     return report;
   };
   if(options.interactive){const report=yield* interactiveIntegrate(meshes,shapes,seams,handles,options);checkEndpoint(report);variationalDevice?.settle(false);variationalDevice?.endFrame?.(report);return report;}
    if(!variationalDevice&&options.localPhysicalCandidate){
     const candidate=yield {kind:'local-physical-trial',promise:options.localPhysicalCandidate(meshes,shapes,seams,handles,options)};
     if(candidate){
       let report;
       try{report=candidate.adopt();}catch(error){
         rollback();candidate.rollback();
         yield {kind:'local-physical-trial',promise:candidate.finish(false,error.message)};
       }
       if(report){
         try{checkEndpoint(report);}
         catch(error){rollback();candidate.rollback();yield {kind:'local-physical-trial',promise:candidate.finish(false,error.message)};throw error;}
         let committed;
         try{committed=yield {kind:'local-physical-trial',promise:candidate.finish(true)};}
         catch(error){rollback();candidate.rollback();throw error;}
         if(committed){variationalDevice?.endFrame?.(report);return report;}
         // Host revocation or stale receipt leaves the original exact
         // parent in custody. Replay the same existing CPU integrator.
         rollback();candidate.rollback();
       }
     }
   }
   if(meshes.length<=1)return validated(yield* integrate(meshes,shapes,seams,handles,options));
   const partition=components(meshes,seams,handles,dt,gravity);
   let merges=0;
   for(;;){
     const groups=partition.groups();
     const report={checked:true,substeps:0,retries:0,iterationRetries:0,maxAcceptedSweeps:0,workBoundJ:0,handleWorkJ:0,capsuleWorkJ:0,unresolvedJ:0,merges,components:[]};
     for(const {pieces,joins,grips} of groups){
       const r=yield* integrate(pieces,shapes,joins,grips,options,groups.length>1?partition.bounds:null);
       report.components.push({ids:pieces.map(m=>m.id),...r});
       report.checked&&=r.checked;report.maxAcceptedSweeps=Math.max(report.maxAcceptedSweeps,r.maxAcceptedSweeps);
       for(const key of ['substeps','retries','iterationRetries','workBoundJ','handleWorkJ','capsuleWorkJ','unresolvedJ'])report[key]+=r[key];
     }
     // A tool, collision or stored strain can push cloth outside its
     // predicted sweep. Rewind before accepting any cross-contact.
     // Every replay strictly decreases the number of components.
     if(groups.length===1||!partition.merge())return validated(report);
     merges++;rollback();
   }
 }catch(error){
   variationalDevice?.settle(false);rollback();variationalDevice?.endFrame?.(null);throw error;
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
// The numerical operation is a contact-only projection between already
// accepted clocks. It never integrates gravity or advances history/time.
export function projectNativeCrossClock(meshes,left,dt){
 const candidate=variationalDevice?.solveCrossClock?.(meshes,left,dt);
 if(!candidate)return null;
 for(const [i,m] of meshes.entries()){
   for(let j=0;j<m.p.length;j++)m.p[j].fromArray(candidate.p[i],3*j);
   for(const row of candidate.contacts[i]){
     (m.contacts??={})[row.id]=true;
     if(m.contactNodes)for(const n of row.nodes)(m.contactNodes[row.id]??=new Set()).add(n);
   }
 }
 return {...candidate.report,checked:true,scope:'cross-clock-contact-only'};
}
export function coupleSurfaces(room,rig,dt=H,commit){return runPhysicalSync(coupleSurfacesSteps(room,rig,dt,commit));}
export function* coupleSurfacesSteps(room,rig,dt=H,commit,localPhysicalCandidate){
 const a=room.map(m=>sweptBounds(m)),b=rig.map(m=>sweptBounds(m));
 const left=room.filter((_,i)=>b.some(x=>x.intersectsBox(a[i])));
 if(!left.length)return;
 const right=rig.filter((_,i)=>a.some(x=>x.intersectsBox(b[i])));
 const meshes=left.concat(right),partition=new Set(left);
 // A correction is a change in final position over dt. Preserve the
 // velocity increment even if the previous *accepted* substep was shorter.
 const state=meshes.map(m=>({
   m,seconds:m.stepSeconds??dt,prev:m.prev,p:m.p.map(v=>v.clone()),
   history:commit&&m.prev.map(v=>v.clone()),
   contacts:commit&&m.contacts&&{...m.contacts},
   nodes:commit&&m.contactNodes&&Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,new Set(v)])),
   before:shellEnergy(constraints(m),m.stepSeconds??dt).totalJ
 }));
 for(const {m,seconds,prev} of state){
   m.contacts??={};
   m.prev=m.p.map((_,i)=>sweepStart(m,i,V()));
 }
 let report,staged;
 try{
   if(localPhysicalCandidate&&!variationalDevice){
     staged=yield {kind:'local-physical-trial',promise:localPhysicalCandidate(meshes,[],[],[],{dt,crossClock:left.length})};
     if(staged){
       try{report=staged.adopt();}
       catch(error){
         for(const {m,p,history,contacts,nodes} of state){
           for(let j=0;j<p.length;j++)m.p[j].copy(p[j]);
           if(m.contacts){for(const k of Object.keys(m.contacts))delete m.contacts[k];Object.assign(m.contacts,contacts);}
           if(m.contactNodes){for(const k of Object.keys(m.contactNodes))delete m.contactNodes[k];Object.assign(m.contactNodes,nodes);}
         }
         staged.rollback();yield {kind:'local-physical-trial',promise:staged.finish(false)};staged=null;
       }
     }
   }
   report??=projectNativeCrossClock(meshes,left.length,dt);
   if(!report){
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
   }
 }finally{
   const delta=V();
   for(const {m,seconds,prev,p} of state){
     m.prev=prev;
     if(seconds!==dt)for(let i=0;i<p.length;i++)
       prev[i].addScaledVector(delta.subVectors(p[i],m.p[i]),seconds/dt-1);
   }
 }
 delete report.trial;
 report.energyChangeJ=state.reduce((sum,{m,seconds,before})=>sum+shellEnergy(constraints(m),seconds).totalJ-before,0);
 // A generation change can invalidate the fitted garment between
 // sampling and writeback. Both participants must accept the exchange.
 if(commit&&report.maxCorrectionM>0&&commit()===false){
   for(const {m,p,history,contacts,nodes} of state){
     for(let i=0;i<p.length;i++){
       m.p[i].copy(p[i]);m.prev[i].copy(history[i]);
     }
     // The wardrobe adapter shares these dictionaries with its source.
     for(const [values,saved] of [[m.contacts,contacts],[m.contactNodes,nodes]])if(values){
       for(const k of Object.keys(values))delete values[k];
       if(saved)Object.assign(values,saved);
     }
     if(!contacts)m.contacts=undefined;
   }
   if(staged){staged.rollback();yield {kind:'local-physical-trial',promise:staged.finish(false)};}
   return {accepted:false,reason:'Wardrobe writeback superseded',energyChangeJ:0,normalImpulseNs:0};
 }
 if(staged){
   // At this point the actual owner has accepted both participants.
   // Missing subordinate acknowledgement cannot replay this effect.
   if(!(yield {kind:'local-physical-trial',promise:staged.finish(true)}))report.numericalCustody='owner-accepted; device acknowledgement unavailable';
 }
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
