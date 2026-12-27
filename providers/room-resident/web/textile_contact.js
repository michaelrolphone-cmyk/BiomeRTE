// Continuous contact between linearly moving convex features. Distances,
// velocities * dt, impulse and mass use m, m, N s and kg respectively.
import {Triangle, Vector3} from 'three';
import {edgesOf} from './textile_mesh.js';
import {resolveMaterial} from './textile_presets.js';
const V=()=>new Vector3(), clamp=x=>Math.max(0,Math.min(1,x));
const cache=new WeakMap(),tol=1e-8;

function primitive(owner,ids){
 return {owner,ids,index:0,order:0,left:null,right:null,next:null,x0:0,x1:0,y0:0,y1:0,z0:0,z1:0};
}
function topology(m,inv,edges){
 let o=cache.get(m);
 if(!o||o.faces!==m.faces||o.material!==m.material){
   const material=resolveMaterial(m.material);
   o={m,faces:m.faces,material:m.material,mu:material.response,r:material.thickness*.5};
   o.tris=m.faces.map(f=>primitive(o,f));
   o.fullSurface=m.faces.length>0&&new Set(m.faces.flat()).size===m.p.length&&!m.edges;
   o.points=m.p.map((_,i)=>primitive(o,[i]));
   o.edges=Array.from((edges||edgesOf(m.faces)).values(),({a,b})=>primitive(o,[a,b]));
   o.tris.forEach((f,i)=>f.index=i);
   o.edges.forEach((e,i)=>e.index=i);
   cache.set(m,o);
 }
 o.inv=inv;return o;
}
// Compute each vertex sweep once. Faces and edges use the exact union
// of the incident vertex sweeps, including both endpoints and thickness.
function refitPoints(o){
 const {m,r,points}=o;
 for(let i=0;i<points.length;i++){
   const t=points[i],a=m.prev[i],b=m.p[i];
   t.x0=Math.min(a.x,b.x)-r;t.x1=Math.max(a.x,b.x)+r;
   t.y0=Math.min(a.y,b.y)-r;t.y1=Math.max(a.y,b.y)+r;
   t.z0=Math.min(a.z,b.z)-r;t.z1=Math.max(a.z,b.z)+r;
 }
}
function refitFaces(o){
 for(const t of o.tris){
   const f=t.ids,a=o.points[f[0]],b=o.points[f[1]],c=o.points[f[2]];
   t.x0=Math.min(a.x0,b.x0,c.x0);t.x1=Math.max(a.x1,b.x1,c.x1);
   t.y0=Math.min(a.y0,b.y0,c.y0);t.y1=Math.max(a.y1,b.y1,c.y1);
   t.z0=Math.min(a.z0,b.z0,c.z0);t.z1=Math.max(a.z1,b.z1,c.z1);
 }
}
function refitEdges(o){
 for(const e of o.edges){
   const a=o.points[e.ids[0]],b=o.points[e.ids[1]];
   e.x0=Math.min(a.x0,b.x0);e.x1=Math.max(a.x1,b.x1);
   e.y0=Math.min(a.y0,b.y0);e.y1=Math.max(a.y1,b.y1);
   e.z0=Math.min(a.z0,b.z0);e.z1=Math.max(a.z1,b.z1);
 }
}

// Four witnesses for both types. All scratch belongs to the current
// synchronous query. Positive weights are on A, negative weights on B.
const now=[V(),V(),V(),V()],travel=[V(),V(),V(),V()],p=[],old=[],inv=[],w=[];
const tri=new Triangle(now[1],now[2],now[3]),bary=V(),q=V(),n=V(),u=V(),v=V(),d=V();
function closestEdge(){
 u.subVectors(now[1],now[0]);v.subVectors(now[3],now[2]);d.subVectors(now[0],now[2]);
 const a=u.lengthSq(),b=u.dot(v),c=v.lengthSq(),du=u.dot(d),dv=v.dot(d),det=a*c-b*b;
 let s=0,t=0;
 if(c<1e-24)s=a>1e-24?clamp(-du/a):0;
 else {
   if(det>1e-14*a*c)s=clamp((b*dv-c*du)/det);
   t=(b*s+dv)/c;
   if(t<0){t=0;s=a>1e-24?clamp(-du/a):0;}
   else if(t>1){t=1;s=a>1e-24?clamp((b-du)/a):0;}
 }
 w[0]=1-s;w[1]=s;w[2]=t-1;w[3]=-t;
 n.copy(d).addScaledVector(u,s).addScaledVector(v,-t);
}
function closestFace(){
 const point=now[0];
 tri.closestPointToPoint(point,q);
 if(tri.getBarycoord(q,bary)&&Number.isFinite(bary.x+bary.y+bary.z)){
   n.subVectors(point,q);
   w[0]=1;w[1]=-bary.x;w[2]=-bary.y;w[3]=-bary.z;
   return;
 }
 // A triangle may collapse to a segment during its sweep.
 let best=Infinity;
 for(let i=1;i<=3;i++){
   const j=i%3+1;u.subVectors(now[j],now[i]);d.subVectors(point,now[i]);
   const s=clamp(d.dot(u)/(u.lengthSq()||1));d.addScaledVector(u,-s);
   if(d.lengthSq()<best){
     best=d.lengthSq();n.copy(d);
     w[0]=1;w[1]=w[2]=w[3]=0;w[i]=s-1;w[j]=-s;
   }
 }
}
function materialSeparationSquared(a,b){
 if(!a.owner.m.uv||!b.owner.m.uv)return Infinity;
 let x=0,y=0;
 for(let i=0;i<4;i++){
   const f=i<a.ids.length?a:b,k=i<a.ids.length?i:i-a.ids.length;
   const uv=f.owner.m.uv[f.ids[k]];
   x+=w[i]*uv[0];y+=w[i]*uv[1];
 }
 return x*x+y*y;
}
function sweep(A,B,trial){
 const split=A.ids.length,aa=A.owner,bb=B.owner,skin=aa.r+bb.r;
 for(let i=0;i<4;i++){
   const owner=i<split?aa:bb,k=i<split?A.ids[i]:B.ids[i-split];
   p[i]=owner.m.p[k];old[i]=owner.m.prev[k];inv[i]=owner.inv[k];
   travel[i].subVectors(p[i],old[i]);
 }
 // During a single trial all sweeps share the exact same previous
 // geometry. Cache only an initial witness. Updated displacements,
 // friction, mass and gap corrections are always recomputed below.
 let witness;
 if(trial){
   witness=A.witnesses?.get(B);
   if(witness?.trial===trial){
     n.copy(witness.n);
     for(let i=0;i<4;i++)w[i]=witness.w[i];
     return 0;
   }
 }
 let t=0;
 for(let iter=0;;iter++){
   for(let i=0;i<4;i++)now[i].copy(old[i]).addScaledVector(travel[i],t);
   if(split===1)closestFace();else closestEdge();
   const gap=n.length();
   if(gap>1e-12)n.multiplyScalar(1/gap);
   else {
     // A new slit has two coincident lips and no established side yet.
     // Never tear them apart with an arbitrary normal on the first step.
     if((aa===bb||aa.m.root&&aa.m.root===bb.m.root)&&materialSeparationSquared(A,B)<=tol*tol)return;
     if(split===1)tri.getNormal(n);else n.crossVectors(u,v).normalize();
     if(!n.lengthSq())return;
     const sign=n.y||n.x||n.z;
     const positive=aa===bb?A.ids[0]>B.ids[0]:aa.m.id>bb.m.id;
     if(positive!==(sign>0))n.negate();
   }
   if(gap<=skin+tol){
     if(trial&&t===0){
       if(!witness){
         witness={trial,n:V(),w:[0,0,0,0]};
         (A.witnesses??=new WeakMap()).set(B,witness);
       }
       witness.trial=trial;witness.n.copy(n);
       for(let i=0;i<4;i++)witness.w[i]=w[i];
     }
     return t;
   }
   // No convex combination of endpoint velocities can close the current
   // separating plane faster than this. It is safe to advance by clearance
   // divided by that speed, even when the closest feature changes.
   let va=Infinity,vb=-Infinity;
   for(let i=0;i<split;i++)va=Math.min(va,n.dot(travel[i]));
   for(let i=split;i<4;i++)vb=Math.max(vb,n.dot(travel[i]));
   const rate=vb-va;
   if(rate<=0||gap-skin>(1-t)*rate)return;
   if(iter>=47)return -1; // conservative plane only, no verified impact
   t+=(gap-skin)/rate;
 }
}

// Extremely thin cut triangles or a fine grid can have unconnected
// features less than one thickness apart in an undeformed chart. Adjacent
// material is not a second layer. Require local mesh connectivity on cuts
// so a shared UV does not suppress contact across the two lips of a slit.
function samePatch(a,b){
 const {m,r,neighbors}=a.owner;
 if(!m.uv||m.referenceP)return false;
 if(materialSeparationSquared(a,b)>4*r*r)return false;
 if(m.revision===0&&m.form)return true;
 if(neighbors)for(const i of a.ids)for(const j of b.ids)if(neighbors[i].has(j))return true;
 return false;
}
// Rest separation of the primitives, including the possibility that the
// nearest barycentric witnesses have changed since the previous sweep.
const savedNormal=V(),savedWeights=[0,0,0,0];
function referenceClearance(A,B){
 const split=A.ids.length;
 savedNormal.copy(n);
 for(let i=0;i<4;i++){
   const f=i<split?A:B;
   now[i].copy(f.owner.m.referenceP[f.ids[i<split?i:i-split]]);
   savedWeights[i]=w[i];
 }
 if(split===1)closestFace();else closestEdge();
 // Evaluate the same dot product as the live contact. Using length()
 // here makes identical rest and live states disagree by roundoff.
 q.set(0,0,0);
 for(let i=0;i<4;i++)q.addScaledVector(now[i],w[i]);
 const distance=Math.max(0,q.dot(n.normalize()));
 n.copy(savedNormal);
 for(let i=0;i<4;i++)w[i]=savedWeights[i];
 return distance;
}
function contact(A,B,report,touch){
 const toi=sweep(A,B,report.trial);if(toi===undefined)return;
 const a=A.owner,b=B.owner;
 if(a===b&&samePatch(A,B))return;
 if(toi<0)report.uncertain++;
 const sameRoot=a===b||a.m.root&&a.m.root===b.m.root;
 const clearance=sameRoot&&a.m.referenceP&&b.m.referenceP?referenceClearance(A,B):Infinity;
 let effective=0;
 d.set(0,0,0);q.set(0,0,0);
 for(let i=0;i<4;i++){
   effective+=w[i]*w[i]*inv[i];d.addScaledVector(p[i],w[i]);q.addScaledVector(travel[i],w[i]);
 }
 // A slit initially has zero clearance. Applying full thickness
 // immediately would wedge the lips apart and add energy. In a common
 // material chart let the gap grow naturally and prevent reclosing
 // through the previously achieved separation. Once open the usual
 // full barrier applies, including when the two pieces meet again.
 let target=a.r+b.r;
 // A material edge shorter than nominal thickness cannot be stretched
 // to that thickness by self-contact. Locally connected features retain
 // their geometric clearance. Separate preloaded folds reopen like slits.
 let preloaded=clearance<target;
 if(preloaded&&clearance>tol&&a===b&&a.neighbors&&A.ids.some(i=>B.ids.some(j=>a.neighbors[i].has(j)))){
   target=clearance;preloaded=false;
 }
 if(preloaded||a.m.root&&a.m.root===b.m.root&&materialSeparationSquared(A,B)<=target*target){
   target=Math.min(target,Math.max(0,n.dot(d)-n.dot(q)));
 }
 const depth=target-n.dot(d);
 if(depth<=0||!effective)return;
 // Coulomb cone on the *relative* step displacement, so a translating
 // support can carry fabric. Equal/opposite reactions conserve momentum.
 q.addScaledVector(n,-n.dot(q));
 const slide=q.length(),ms=Math.sqrt(a.mu.staticFriction*b.mu.staticFriction);
 const mk=Math.sqrt(a.mu.kineticFriction*b.mu.kineticFriction);
 d.copy(n).multiplyScalar(depth).addScaledVector(q,slide<=ms*depth?-1:-mk*depth/slide);
 for(let i=0;i<4;i++){
   if(!inv[i]||!w[i])continue;
   p[i].addScaledVector(d,inv[i]*w[i]/effective);
   if(toi>=0&&a!==b){
     const first=i<A.ids.length,mesh=first?a.m:b.m;
     if(mesh.contactNodes){
       const other=first?b.m:a.m;
       (mesh.contactNodes[other.id]??=new Set()).add(first?A.ids[i]:B.ids[i-A.ids.length]);
     }
   }
   if(touch&&toi>=0){
     if(i<A.ids.length)touch(A.ids[i],b.m.id);
     else touch(B.ids[i-A.ids.length],a.m.id);
   }
 }
 if(toi<0)return;
 if(!touch&&a!==b){
   if(a.m.contacts)a.m.contacts[b.m.id]=true;
   if(b.m.contacts)b.m.contacts[a.m.id]=true;
 }
 if(A.ids.length===1)report.vertexFace++;else report.edgeEdge++;
 report.maxCorrectionM=Math.max(report.maxCorrectionM,depth);
 report.normalImpulseNs+=depth/(effective*report.dt);
}
const diagnostics=dt=>({dt,vertexFace:0,edgeEdge:0,uncertain:0,maxCorrectionM:0,normalImpulseNs:0});
// Build once per topology, then refit the bounds from unrestricted swept
// coordinates. A fold can affect traversal cost but not cull real pairs.
const axes=[(a,b)=>a.x0+a.x1-b.x0-b.x1,(a,b)=>a.y0+a.y1-b.y0-b.y1,(a,b)=>a.z0+a.z1-b.z0-b.z1];
function build(items,start=0,end=items.length){
 if(start===end)return;
 if(end===start+1){
   const leaf=items[start];leaf.order=start;return leaf;
 }
 const node={owner:null,ids:null,order:end-1,left:null,right:null,next:null,x0:0,x1:0,y0:0,y1:0,z0:0,z1:0};
 let x=Infinity,y=Infinity,z=Infinity,X=-Infinity,Y=-Infinity,Z=-Infinity;
 for(let i=start;i<end;i++){
   const a=items[i];
   x=Math.min(x,a.x0);X=Math.max(X,a.x1);y=Math.min(y,a.y0);Y=Math.max(Y,a.y1);
   z=Math.min(z,a.z0);Z=Math.max(Z,a.z1);
 }
 const axis=X-x>=Y-y&&X-x>=Z-z?0:Y-y>=Z-z?1:2;
 const sorted=items.slice(start,end).sort(axes[axis]);
 for(let i=start;i<end;i++)items[i]=sorted[i-start];
 const mid=(start+end)>>1;
 node.left=build(items,start,mid);node.right=build(items,mid,end);return node;
}
function update(node){
 if(!node||!node.left)return;
 const a=node.left,b=node.right;update(a);update(b);
 node.x0=Math.min(a.x0,b.x0);node.x1=Math.max(a.x1,b.x1);
 node.y0=Math.min(a.y0,b.y0);node.y1=Math.max(a.y1,b.y1);
 node.z0=Math.min(a.z0,b.z0);node.z1=Math.max(a.z1,b.z1);
}
// Skip entire non-overlapping subtrees without allocating stacks per query.
function threaded(node,next=null){
 if(!node)return;
 node.next=next;
 if(node.left){threaded(node.left,node.right);threaded(node.right,next);}
 return node;
}
function scan(a,b,minOrder,report){
 const i=a.ids[0],j=a.ids[1],{x0,x1,y0,y1,z0,z1}=a;
 while(b){
   if(b.order>minOrder&&b.x0<=x1&&x0<=b.x1&&b.y0<=y1&&y0<=b.y1&&b.z0<=z1&&z0<=b.z1){
     if(b.left){b=b.left;continue;}
     const f=b.ids;
     if(a.owner!==b.owner||i!==f[0]&&i!==f[1]&&i!==f[2]&&(j===undefined||j!==f[0]&&j!==f[1]))contact(a,b,report);
   }
   b=b.next;
 }
}
function refitSurface(o){
 refitPoints(o);refitFaces(o);refitEdges(o);
 // Preserve original index order for the constraint sweep. Spatial sorting
 // must not change the order in which capsule reactions are applied.
 o.triTree??=threaded(build(o.tris.slice()));o.edgeTree??=threaded(build(o.edges.slice()));
 update(o.triTree);update(o.edgeTree);
}
export function softContacts(meshes,constraints,dt,profile,trial,partition){
 const owners=[],report=diagnostics(dt);report.trial=trial;
 for(const m of meshes){
   const {inv,edges,neighbors}=constraints(m),o=topology(m,inv,edges);
   o.neighbors=neighbors;
   refitSurface(o);owners.push(o);
 }
 for(let i=0;i<owners.length;i++){
   const a=owners[i];
   for(let j=0;j<owners.length;j++){
     const b=owners[j];
     // Do not solve internal pairs twice when coupling two clocks.
     if(partition&&partition.has(a.m)===partition.has(b.m))continue;
     if(profile)profile.orderedPairs++;
     // Reject only when all primitive bounds are covered by the root.
     // Probe-only meshes can have isolated vertices or standalone edges.
     if(i!==j&&a.fullSurface&&b.fullSurface){
       const x=a.triTree,y=b.triTree;
       if(x.x0>y.x1||x.x1<y.x0||x.y0>y.y1||x.y1<y.y0||x.z0>y.z1||x.z1<y.z0)continue;
     }
     if(profile)profile.candidatePairs++;
     for(const point of a.points)scan(point,b.triTree,-1,report);
     if(i<=j)for(const edge of a.edges)scan(edge,b.edgeTree,i===j?edge.order:-1,report);
   }
 }
 return report;
}

function againstCapsule(item,bounds){
 return item.x0<=bounds.max.x&&item.x1>=bounds.min.x&&item.y0<=bounds.max.y&&
    item.y1>=bounds.min.y&&item.z0<=bounds.max.z&&item.z1>=bounds.min.z;
}
// Traverse the swept tree for large meshes. Returning candidates in
// native order preserves Gauss-Seidel updates (also for coincident edges).
// Refit faces before the first capsule and edges after its face corrections,
// exactly as for the dense traversal. No bound survives a solver sweep.
function candidates(o,kind,bounds){
 const items=o[kind],list=o.candidates??=[];
 list.length=0;
 if(items.length<128){
   for(const item of items)if(againstCapsule(item,bounds))list.push(item);
 }else{
   let node=kind==='tris'?o.triTree:o.edgeTree;
   while(node){
     if(againstCapsule(node,bounds)){
       if(node.left){node=node.left;continue;}
       list.push(node);
     }
     node=node.next;
   }
   list.sort((a,b)=>a.index-b.index);
 }
 return list;
}
// A capsule's closest pair with a triangle is either an endpoint vs
// triangle or its axis vs a boundary edge before penetration. A sphere
// needs just one endpoint. Endpoint mass is infinite (kinematic rig).
export function projectCapsules(m,shapes,inv,dt,touch){
 const report=diagnostics(dt);
 report.workBoundJ=0;
 let o,edgesReady=false;
 for(const shape of shapes){
   if(!shape.segment)continue;
   if(!o){
     o=topology(m,inv);refitPoints(o);refitFaces(o);
     if(o.tris.length>=128){o.triTree??=threaded(build(o.tris.slice()));update(o.triTree);}
   }
   const {a,b,oldA,oldB,r}=shape.segment,previous=report.normalImpulseNs;
   const body={m:{p:[a,b],prev:[oldA,oldB],id:shape.id},inv:[0,0],r,mu:o.mu};
   const point=primitive(body,[0]),end=primitive(body,[1]),edge=primitive(body,[0,1]);
   const sphere=a.equals(b)&&oldA.equals(oldB);
   for(const tri of candidates(o,'tris',shape.bounds)){
     contact(point,tri,report,touch);
     if(!sphere)contact(end,tri,report,touch);
   }
   if(!sphere&&!edgesReady){
     refitEdges(o);edgesReady=true;
     if(o.edges.length>=128){o.edgeTree??=threaded(build(o.edges.slice()));update(o.edgeTree);}
   }
   if(!sphere)for(const e of candidates(o,'edges',shape.bounds))contact(edge,e,report,touch);
   // An axis point moves at most as fast as the faster endpoint.
   // Bound the magnitude of total impulse by the Coulomb cone.
   const speed=Math.max(a.distanceTo(oldA),b.distanceTo(oldB))/dt;
   report.workBoundJ+=(report.normalImpulseNs-previous)*Math.hypot(1,o.mu.staticFriction)*speed;
 }
 return report;
}
