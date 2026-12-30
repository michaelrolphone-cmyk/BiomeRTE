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
   o={m,faces:m.faces,material:m.material,mu:material.response,r:m.kinematicSurface?0:material.thickness*.5};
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
function refitPoints(o,compare=false,trianglesOnly=false){
 let same=compare&&(trianglesOnly?o.triangleStreamReady:o.streamReady);
 // Any partial refit (capsules, import, cover lists) invalidates this
 // certificate. Only a complete streamed refit can publish it again.
 o.streamReady=false;o.triangleStreamReady=false;
 const {m,r,points}=o;
 for(let i=0;i<points.length;i++){
   const t=points[i],a=m.prev[i],b=m.p[i];
   const x0=Math.min(a.x,b.x)-r,x1=Math.max(a.x,b.x)+r,
         y0=Math.min(a.y,b.y)-r,y1=Math.max(a.y,b.y)+r,
         z0=Math.min(a.z,b.z)-r,z1=Math.max(a.z,b.z)+r;
   if(same&&Object.is(x0,t.x0)&&Object.is(x1,t.x1)&&Object.is(y0,t.y0)&&
      Object.is(y1,t.y1)&&Object.is(z0,t.z0)&&Object.is(z1,t.z1))continue;
   same=false;
   t.x0=x0;t.x1=x1;t.y0=y0;t.y1=y1;t.z0=z0;t.z1=z1;
 }
 return same;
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
function closestEdge(p0,p1,p2,p3){
 // Keep the frame in scalars. Only a coincident pair needs the two
 // edge vectors again to construct a fallback normal.
 const ux=p1.x-p0.x,uy=p1.y-p0.y,uz=p1.z-p0.z;
 const vx=p3.x-p2.x,vy=p3.y-p2.y,vz=p3.z-p2.z;
 const dx=p0.x-p2.x,dy=p0.y-p2.y,dz=p0.z-p2.z;
 const a=ux*ux+uy*uy+uz*uz,b=ux*vx+uy*vy+uz*vz,c=vx*vx+vy*vy+vz*vz;
 const du=ux*dx+uy*dy+uz*dz,dv=vx*dx+vy*dy+vz*dz,det=a*c-b*b;
 let s=0,t=0;
 if(c<1e-24)s=a>1e-24?clamp(-du/a):0;
 else {
   if(det>1e-14*a*c)s=clamp((b*dv-c*du)/det);
   t=(b*s+dv)/c;
   if(t<0){t=0;s=a>1e-24?clamp(-du/a):0;}
   else if(t>1){t=1;s=a>1e-24?clamp((b-du)/a):0;}
 }
 w[0]=1-s;w[1]=s;w[2]=t-1;w[3]=-t;
 n.set(dx+ux*s+vx*(-t),dy+uy*s+vy*(-t),dz+uz*s+vz*(-t));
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
 if(!a.owner.m.uv||!b.owner.m.uv||a.owner.m.materialChart!==b.owner.m.materialChart)return Infinity;
 let x=0,y=0;
 for(let i=0;i<4;i++){
   const f=i<a.ids.length?a:b,k=i<a.ids.length?i:i-a.ids.length;
   const uv=f.owner.m.uv[f.ids[k]];
   x+=w[i]*uv[0];y+=w[i]*uv[1];
 }
 return x*x+y*y;
}
function loadVertex(i,owner,k){
 p[i]=owner.m.p[k];old[i]=owner.m.prev[k];inv[i]=owner.inv[k];
 travel[i].subVectors(p[i],old[i]);
}
function sweep(A,B,trial,witness){
 const split=A.ids.length,aa=A.owner,bb=B.owner,skin=aa.r+bb.r;
 // Streamed searches have no stable pair slot. Retain only witnesses
 // already touching at t=0, using weak identity keys across refits.
 if(!witness&&trial){
   const hit=A.touching?.get(B);
   if(hit?.trial===trial)witness=hit;
 }
 if(witness&&witness.trial===trial&&witness.skip)return;

 // Most overlapping edge boxes separate at the initial CCD plane.
 // For uncached queries, use the old positions directly at t=0 and
 // defer staging four full witnesses until the gap can actually close.
 // Initial touch and all degeneracies still take the complete path.
 let t=0,iter=0;
 if(!witness&&!trial&&split===2){
   const a=aa.m,b=bb.m,i=A.ids[0],j=A.ids[1],k=B.ids[0],l=B.ids[1];
   const pa=a.prev[i],pb=a.prev[j],pc=b.prev[k],pd=b.prev[l];
   closestEdge(pa,pb,pc,pd);
   const gap=n.length();
   if(gap>skin+tol){
     n.multiplyScalar(1/gap);
     const x=projected(a,i,n),y=projected(a,j,n);
     const z=projected(b,k,n),h=projected(b,l,n);
     if(Number.isFinite(x+y+z+h)){
       const rate=Math.max(z,h)-Math.min(x,y);
       if(rate<=0||gap-skin>rate)return;
       t=(gap-skin)/rate;iter=1;
     }
   }
 }
 // Exactly four vertices, either 1+3 or 2+2.
 loadVertex(0,aa,A.ids[0]);
 if(split===1){
   loadVertex(1,bb,B.ids[0]);loadVertex(2,bb,B.ids[1]);loadVertex(3,bb,B.ids[2]);
 }else{
   loadVertex(1,aa,A.ids[1]);loadVertex(2,bb,B.ids[0]);loadVertex(3,bb,B.ids[1]);
 }
 // Only t=0 is invariant during a trial. Even if the initial separating
 // plane is unchanged, a later projection may close the gap. Re-evaluate
 // the closing rate and continue CCD against the new displacement.

 if(witness&&witness.trial===trial){
   n.copy(witness.n);
   if(witness.gap<=skin+tol){
     for(let i=0;i<4;i++)w[i]=witness.w[i];
     return 0;
   }
   const rate=closingRate(split);
   if(rate<=0||witness.gap-skin>rate)return;
   t=(witness.gap-skin)/rate;
   iter=1;
 }else if(witness){
   witness.trial=trial;
   witness.n??=V();witness.w??=[0,0,0,0];
   // The coincident slit / zero-normal exits below have no witness.
   witness.skip=true;
 }
 for(;;iter++){
   for(let i=0;i<4;i++)now[i].copy(old[i]).addScaledVector(travel[i],t);
   if(split===1)closestFace();else closestEdge(now[0],now[1],now[2],now[3]);
   const gap=n.length();
   if(gap>1e-12)n.multiplyScalar(1/gap);
   else {
     // A new slit has two coincident lips and no established side yet.
     // Never tear them apart with an arbitrary normal on the first step.
     if(!aa.m.faceCharts&&!bb.m.faceCharts&&(aa===bb||aa.m.root&&aa.m.root===bb.m.root)&&materialSeparationSquared(A,B)<=tol*tol)return;
     if(split===1)tri.getNormal(n);else n.crossVectors(u.subVectors(now[1],now[0]),v.subVectors(now[3],now[2])).normalize();
     const body=aa.m.kinematicSurface?aa:bb.m.kinematicSurface?bb:null;
     if(body?.m.exteriorContactNormal){
       const outward=body.m.exteriorContactNormal(body===aa?A.ids:B.ids,t,n);
       if(!outward)return;
       n.copy(outward).multiplyScalar(body===aa?-1:1);
     }else{
       if(!n.lengthSq())return;
       const sign=n.y||n.x||n.z;
       const positive=aa===bb?A.ids[0]>B.ids[0]:aa.m.id>bb.m.id;
       if(positive!==(sign>0))n.negate();
     }
   }
   if(gap<=skin+tol){
     const body=aa.m.kinematicSurface?aa:bb.m.kinematicSurface?bb:null;
     if(body?.m.exteriorContactNormal){
       const outward=body.m.exteriorContactNormal(body===aa?A.ids:B.ids,t,n);
       if(outward&&n.dot(outward)*(body===aa?-1:1)<0){
         // A finite closest-feature vector is a valid exterior contact
         // direction on a concave edge, even when it points opposite an
         // averaged incident normal. Reverse it only with actual signed
         // body-interior evidence, not the average normal alone.
         const cloth=V();
         for(let i=0;i<4;i++)if((i<split?aa:bb)!==body)cloth.addScaledVector(now[i],Math.abs(w[i]));
         if(!body.m.insideContactPoint||body.m.insideContactPoint(cloth,t))n.copy(outward).multiplyScalar(body===aa?-1:1);
       }
     }
   }
   if(!witness&&trial&&iter===0&&gap<=skin+tol){
     witness=A.touching?.get(B);
     if(!witness){
       witness={n:V(),w:[0,0,0,0]};
       (A.touching??=new WeakMap()).set(B,witness);
     }
     witness.trial=trial;
   }
   if(witness&&iter===0){
     witness.skip=false;witness.gap=gap;witness.n.copy(n);
     if(gap<=skin+tol)for(let i=0;i<4;i++)witness.w[i]=w[i];
   }
   if(gap<=skin+tol)return t;
   const rate=closingRate(split);
   if(rate<=0||gap-skin>(1-t)*rate)return;
   if(iter>=47)return -1; // conservative plane only, no verified impact
   t+=(gap-skin)/rate;
 }
}
// Maximum speed of approach along the current separating normal.
function closingRate(split){
 const a=n.dot(travel[0]),b=n.dot(travel[1]),c=n.dot(travel[2]),d=n.dot(travel[3]);
 return split===1?Math.max(b,c,d)-a:Math.max(c,d)-Math.min(a,b);
}

// Extremely thin cut triangles or a fine grid can have unconnected
// features less than one thickness apart in an undeformed chart. Adjacent
// material is not a second layer. Require local mesh connectivity on cuts
// so a shared UV does not suppress contact across the two lips of a slit.
function samePatch(a,b){
 const {m,r,neighbors}=a.owner;
 // Different panels can use the same local UV range. Only actual
 // shared vertices in a sewn chart are topological neighbours.
 if(!m.uv||m.referenceP||m.faceCharts)return false;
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
 if(split===1)closestFace();else closestEdge(now[0],now[1],now[2],now[3]);
 // Evaluate the same dot product as the live contact. Using length()
 // here makes identical rest and live states disagree by roundoff.
 q.set(0,0,0);
 for(let i=0;i<4;i++)q.addScaledVector(now[i],w[i]);
 const distance=Math.max(0,q.dot(n.normalize()));
 n.copy(savedNormal);
 for(let i=0;i<4;i++)w[i]=savedWeights[i];
 return distance;
}
// A sewn *boundary* makes two material surfaces topological neighbors,
// like triangles sharing a physical vertex. A needle joining interior
// layers is not such a boundary; those layers still collide normally.
function sewnNeighbor(A,B,trial){
 const byOther=trial?.seamAdjacency?.get(A.owner.m),rows=byOther?.get(B.owner.m);
 if(!rows)return false;
 return rows.some(([a,b])=>a.every(i=>A.ids.includes(i))&&b.every(i=>B.ids.includes(i)));
}
function contact(A,B,report,touch,witness){
 // A reject-only local construction query may restrict expensive CCD
 // to the actual changed material primitives. It never certifies a
 // complete state; the caller must run the full query for acceptance.
 const changed=report.trial?.rejectOnlyChanged;
 if(changed&&!A.ids.some(i=>changed.get(A.owner.m)?.has(i))&&!B.ids.some(i=>changed.get(B.owner.m)?.has(i)))return;
 if(sewnNeighbor(A,B,report.trial))return;
 const toi=sweep(A,B,report.trial,witness);if(toi===undefined)return;
 const a=A.owner,b=B.owner;
 if(report.trial?.intrinsicContact&&Number.isFinite(report.trial.intrinsicContact.distance(a.m,A.ids,w.slice(0,A.ids.length),b.m,B.ids,w.slice(A.ids.length),a.r+b.r))){
   // A proven continuous material neighborhood is not a separate
   // layer. The independent proper crossing audit and real bending
   // response still apply; this changes no nonlocal contact clearance.
   report.intrinsicLocal=(report.intrinsicLocal??0)+1;return;
 }
 if(a===b&&samePatch(A,B)){
   if(witness&&toi===0&&witness.gap<=a.r+b.r+tol)witness.skip=true;
   return;
 }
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
 // A signed, previously exterior material point may already be
 // compressed into part of its nominal thickness on the body. Preserve
 // that measured separation instead of injecting the missing clearance
 // again on every sweep of the same physical interval. A negative prior
 // signed distance is never admitted by this rule; it requires actual
 // placement/penetration correction.
 const body=a.m.kinematicSurface?a:b.m.kinematicSurface?b:null;
 if(toi===0&&body?.m.exteriorContactNormal){
   const initial=n.dot(d)-n.dot(q);
   if(initial>=0&&initial<target)target=initial;
 }
 // A material edge shorter than nominal thickness cannot be stretched
 // to that thickness by self-contact. Locally connected features retain
 // their geometric clearance. Separate preloaded folds reopen like slits.
 let preloaded=clearance<target;
 if(preloaded&&clearance>tol&&a===b&&a.neighbors&&A.ids.some(i=>B.ids.some(j=>a.neighbors[i].has(j)))){
   target=clearance;preloaded=false;
 }
 if(preloaded||!a.m.faceCharts&&!b.m.faceCharts&&a.m.root&&a.m.root===b.m.root&&materialSeparationSquared(A,B)<=target*target){
   target=Math.min(target,Math.max(0,n.dot(d)-n.dot(q)));
 }
 const depth=target-n.dot(d);
 if(depth<=0&&!(report.collectOnly&&report.collectActive&&toi>=0))return;
 if(report.collectOnly){
   if(toi>=0){
     const bodyTravel=V();
     for(let i=0;i<4;i++)if((i<A.ids.length?a:b).m.kinematicSurface)bodyTravel.addScaledVector(travel[i],w[i]);
     report.witnesses.push({a:a.m,b:b.m,aIds:A.ids.slice(),bIds:B.ids.slice(),weights:w.slice(),normal:n.clone(),depth,toi,bodyTravel,initialSeparation:n.dot(d)-n.dot(q),target});
   }
   return;
 }
 if(!effective)return;
 // Coulomb cone on the *relative* step displacement, so a translating
 // support can carry fabric. Equal/opposite reactions conserve momentum.
 q.addScaledVector(n,-n.dot(q));
 const slide=q.length(),ms=Math.sqrt(a.mu.staticFriction*b.mu.staticFriction);
 const mk=Math.sqrt(a.mu.kineticFriction*b.mu.kineticFriction);
 d.copy(n).multiplyScalar(depth).addScaledVector(q,slide<=ms*depth?-1:-mk*depth/slide);
 let kinematicWork=0;
 for(let i=0;i<4;i++)if((i<A.ids.length?a:b).m.kinematicSurface)kinematicWork-=w[i]*d.dot(travel[i])/(effective*report.dt*report.dt);
 if(kinematicWork)report.signedWorkJ=(report.signedWorkJ??0)+kinematicWork;
 if(!a.m.capsuleAxis&&!b.m.capsuleAxis)report.workBoundJ+=Math.max(0,kinematicWork);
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
 if(report.velocityContacts&&a!==b&&b.m.kinematicSurface&&A.ids.length===1&&inv[0]>0){
   const bodyTravel=V();for(let i=1;i<4;i++)bodyTravel.addScaledVector(travel[i],-w[i]);
   const rows=report.velocityContacts.get(a.m)??new Map(),id=A.ids[0],list=rows.get(id)??[];
   list.push({normal:n.clone(),bodyTravel,impulseNs:depth/(effective*report.dt),
     staticFriction:ms,kineticFriction:mk});
   rows.set(id,list);report.velocityContacts.set(a.m,rows);
 }
 if(!touch&&a!==b){
   if(a.m.contacts)a.m.contacts[b.m.id]=true;
   if(b.m.contacts)b.m.contacts[a.m.id]=true;
 }
 if(A.ids.length===1)report.vertexFace++;else report.edgeEdge++;
 report.maxCorrectionM=Math.max(report.maxCorrectionM,depth);
 report.normalImpulseNs+=depth/(effective*report.dt);
}
const diagnostics=dt=>({dt,vertexFace:0,edgeEdge:0,uncertain:0,maxCorrectionM:0,normalImpulseNs:0,workBoundJ:0});
// Build once per topology, then refit the bounds from unrestricted swept
// coordinates. A fold can affect traversal cost but not cull real pairs.
const axes=[(a,b)=>a.x0+a.x1-b.x0-b.x1,(a,b)=>a.y0+a.y1-b.y0-b.y1,(a,b)=>a.z0+a.z1-b.z0-b.z1];
// Body sweep topology is rebuilt each temporal subinterval. Compare
// each rounded centre key as a key rather than an asymmetric chain of
// subtractions (which can disagree even on reversed ties). CPU and GPU
// can then construct the same stable order locally. Preserve the
// original persistent material hierarchy's ordering convention.
const skinAxes=[(a,b)=>(a.x0+a.x1)-(b.x0+b.x1),(a,b)=>(a.y0+a.y1)-(b.y0+b.y1),(a,b)=>(a.z0+a.z1)-(b.z0+b.z1)];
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
 const sorted=items.slice(start,end).sort((items[start].owner.m.kinematicSurface?skinAxes:axes)[axis]);
 for(let i=start;i<end;i++)items[i]=sorted[i-start];
 const mid=(start+end)>>1;
 node.left=build(items,start,mid);node.right=build(items,mid,end);return node;
}
// Transport only the persistent leaf order. Bounds, covers, witnesses,
// per-trial identities and pair lists are derived from the next actual
// geometry. Never carry a speculative trial across process ownership.
function treeOrder(root){
 if(!root)return null;
 const order=[];
 function visit(n){
   if(n.left){visit(n.left);visit(n.right);}
   else {
     if(n.order!==order.length)throw Error('Invalid stored contact traversal');
     order.push(n.index);
   }
 }
 visit(root);return order;
}
// A checkpoint can replace the ordered trees without changing any
// positions. Compare a local token, never serialize or clone a live tree.
export function contactOrderIdentity(mesh){
 const o=cache.get(mesh);
 if(o?.faces!==mesh.faces||o?.material!==mesh.material||!o?.triTree||!o.edgeTree)return null;
 return o.orderIdentity??=Symbol();
}
// A checked candidate has the very same immutable leaf permutation as
// the currently installed accepted owner. Keep only its tree topology;
// force the next physical query to regenerate every geometry-dependent
// cover/candidate list and witness. No contact outcome is reused.
export function retainContactOrder(mesh,identity){
 const o=cache.get(mesh);
 if(!identity||mesh.kinematicSurface||contactOrderIdentity(mesh)!==identity||!o)return false;
 o.generation=null;o.lists=new WeakMap();
 // This runs before the new positions are applied. Every query reads
 // the current sweep before using the hierarchy, so defer that refit.
 o.streamReady=false;o.triangleStreamReady=false;
 return true;
}
export function exportContactOrder(mesh){
 const o=cache.get(mesh);
 if(!o||o.faces!==mesh.faces||o.material!==mesh.material)return null;
 if(o.tris.length!==mesh.faces.length||o.points.length!==mesh.p.length)
   throw Error('Contact topology changed without a new owner');
 return {version:1,triangles:treeOrder(o.triTree),edges:treeOrder(o.edgeTree),
   topology:{faces:o.tris.map(t=>t.ids.slice()),edges:o.edges.map(e=>e.ids.slice())}};
}
// A new device chart supplies the exact first-contact primitive bounds,
// computed after the real numerical prediction/descent. Only the original
// V8 tree comparator/order is CPU metadata; never pre-sort rest geometry.
export function deferredContactTopology(mesh,constraints){
 const {inv,edges,neighbors}=typeof constraints==='function'?constraints(mesh):constraints;
 const o=topology(mesh,inv,edges);o.neighbors=neighbors;
 return exportContactOrder(mesh);
}
export function initializeDeferredContactOrder(mesh,constraints,triangleBounds,edgeBounds){
 const {inv,edges,neighbors}=typeof constraints==='function'?constraints(mesh):constraints;
 const o=topology(mesh,inv,edges);o.neighbors=neighbors;
 const complete=(items,existing,rows)=>{
   if(rows===null){if(!existing)throw Error('Missing existing contact order');return treeOrder(existing);}
   if(existing||rows.length!==6*items.length)throw Error('Deferred contact order identity changed');
   const staged=items.map((t,i)=>{
     const k=6*i,values=rows.slice(k,k+6);
     if(!values.every(Number.isFinite)||values.slice(0,3).some((v,j)=>v>values[j+3]))throw Error('Invalid first-contact primitive bounds');
     const [x0,y0,z0,x1,y1,z1]=values;
     return {...t,left:null,right:null,next:null,x0,y0,z0,x1,y1,z1};
   });
   return treeOrder(threaded(build(staged)));
 };
 // Publish only the validated persistent permutation, never a tentative
 // numerical bound or partially installed order from a failed request.
 const order={version:1,triangles:complete(o.tris,o.triTree,triangleBounds),edges:complete(o.edges,o.edgeTree,edgeBounds),
              topology:{faces:o.tris.map(t=>t.ids.slice()),edges:o.edges.map(e=>e.ids.slice())}};
 importContactOrder(mesh,constraints,order);
 return exportContactOrder(mesh);
}
function sameIds(a,b){
 return Array.isArray(a)&&a.length===b.length&&a.every((ids,i)=>
   Array.isArray(ids)&&ids.length===b[i].length&&ids.every((id,j)=>id===b[i][j]));
}
function validOrder(order,items){
 if(order===null)return true;
 if(!Array.isArray(order)||order.length!==items.length||!order.length)return false;
 const seen=new Set(order);
 return seen.size===items.length&&order.every(i=>Number.isSafeInteger(i)&&i>=0&&i<items.length);
}
// The original tree always splits exactly at the median. A permutation
// of all leaves is therefore enough to reconstruct its exact topology,
// min-order skips, packed preorder and subsequent contact application order.
function buildOrdered(items,start=0,end=items.length){
 if(start===end)return;
 if(end===start+1){const leaf=items[start];leaf.order=start;return leaf;}
 const node={owner:null,ids:null,order:end-1,left:null,right:null,next:null,x0:0,x1:0,y0:0,y1:0,z0:0,z1:0};
 const mid=(start+end)>>1;
 node.left=buildOrdered(items,start,mid);node.right=buildOrdered(items,mid,end);
 return node;
}
export function importContactOrder(mesh,constraints,order){
 if(order===null){cache.delete(mesh);return;}
 const {inv,edges,neighbors}=typeof constraints==='function'?constraints(mesh):constraints;
 const faces=mesh.faces,edgeIds=Array.from((edges||edgesOf(faces)).values(),({a,b})=>[a,b]);
 if(!order||order.version!==1||!order.topology||
    !sameIds(order.topology.faces,faces)||!sameIds(order.topology.edges,edgeIds)||
    !validOrder(order.triangles,faces)||!validOrder(order.edges,edgeIds))
   throw TypeError('Contact order does not match exact mesh topology');
 // Validate before changing the cache. New owner identity invalidates
 // every external pair-list reference to the old generation as well.
 cache.delete(mesh);
 const o=topology(mesh,inv,edges);o.neighbors=neighbors;
 if(order.triangles!==null){
   o.triTree=threaded(buildOrdered(order.triangles.map(i=>o.tris[i])));
   refitPoints(o);refitFaces(o);update(o.triTree);
 }
 if(order.edges!==null){
   o.edgeTree=threaded(buildOrdered(order.edges.map(i=>o.edges[i])));
   if(!o.triTree)refitPoints(o);
   refitEdges(o);update(o.edgeTree);
 }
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
// Cache a conservative list of potential pairs, never the decision to
// apply a contact. Each tree leaf covers a larger box than its current
// sweep. A single escaped bound refits that owner's entire tree. The
// generation tokens invalidate both directions of every affected list.
function covers(a,b){
 return a.x0<=b.x0&&a.x1>=b.x1&&a.y0<=b.y0&&a.y1>=b.y1&&a.z0<=b.z0&&a.z1>=b.z1;
}
function overlaps(a,b){
 return a.x0<=b.x1&&b.x0<=a.x1&&a.y0<=b.y1&&b.y0<=a.y1&&a.z0<=b.z1&&b.z0<=a.z1;
}
function expand(items,margin){
 for(const a of items){
   const b=a.cover??={};
   b.x0=a.x0-margin;b.x1=a.x1+margin;
   b.y0=a.y0-margin;b.y1=a.y1+margin;
   b.z0=a.z0-margin;b.z1=a.z1+margin;
 }
}
// Pack the threaded preorder once. A leaf skips exactly one record and
// an internal node skips its entire subtree. Preserve the original leaf
// objects so contacts still read live geometry and apply in traversal order.
function packedTree(root,size){
 const nodes=[],data=new Float64Array((2*size-1)*8);
 function visit(node){
   const i=nodes.length*8;
   nodes.push(node);
   if(node.left){visit(node.left);visit(node.right);}
   data[i+6]=node.order;data[i+7]=nodes.length*8;
 }
 visit(root);
 return {nodes,data};
}
function refreshPacked(tree){
 const {nodes,data}=tree;
 for(let i=0,j=0;i<nodes.length;i++,j+=8){
   const n=nodes[i];
   data[j]=n.x0;data[j+1]=n.x1;data[j+2]=n.y0;
   data[j+3]=n.y1;data[j+4]=n.z0;data[j+5]=n.z1;
 }
}
function updateStreaming(o,edges){
 update(o.triTree);
 if(edges)update(o.edgeTree);
 // Avoid packing tiny panels. Fixed body geometry reaches this path only
 // on a sweep revision, never once per application of the constraints.
 if(o.tris.length>=128)refreshPacked(o.triPack??=packedTree(o.triTree,o.tris.length));
 if(edges&&o.edges.length>=128)refreshPacked(o.edgePack??=packedTree(o.edgeTree,o.edges.length));
}
// Only vertex-only contact and explicit triangle queries consume nothing
// but the fixed skin point/triangle hierarchy. Preserve the exact initial
// edge permutation without refreshing unused bounds in that mode. Full
// contact also queries body edge pairs and therefore has an independent
// complete-sweep certificate; it must refresh both trees on admission.
function prepareKinematicTriangles(body,o){
 if(!body.fixedSweptGeometry||!body.kinematicSurface){
   refitSurface(o,true);o.prepared=body.sweepRevision;o.fullPrepared=body.sweepRevision;return;
 }
 if(o.triTree&&o.prepared===body.sweepRevision)return;
 if(!o.triTree||!o.edgeTree){
   // The first genuine geometry owns the original full leaf order.
   refitSurface(o,true);o.fullPrepared=body.sweepRevision;
 }else if(refitPoints(o,true,true)){
   o.triangleStreamReady=true;
 }else{
   refitFaces(o);
   updateStreaming(o,false);
   o.triangleStreamReady=true;
 }
 o.prepared=body.sweepRevision;
}
function prepareKinematicFull(body,o){
 if(!body.fixedSweptGeometry||!o.triTree||!o.edgeTree||o.fullPrepared!==body.sweepRevision){
   refitSurface(o,true);o.fullPrepared=body.sweepRevision;o.prepared=body.sweepRevision;
 }
}
function refitSurface(o,stream,isolated=false){
 // The swept bounds are the entire input to this hierarchy. A changed
 // direction of travel inside an identical box still runs fresh CCD.
 if(refitPoints(o,stream)){o.streamReady=true;o.triangleStreamReady=true;return;}
 refitFaces(o);refitEdges(o);
 if(!stream&&o.generation&&o.points.every(p=>covers(p.cover,p)))return;
 // Sorted copies preserve the original order used by capsule contact.
 o.triTree??=threaded(build(o.tris.slice()));o.edgeTree??=threaded(build(o.edges.slice()));
 if(stream){
   updateStreaming(o,true);o.streamReady=true;o.triangleStreamReady=true;
   return;
 }
 // Padding affects only search reuse. Exact swept bounds decide admission.
 // A moving isolated sheet often escapes its cover on just one node.
 // Give it more reuse between projections. Dense layers retain tighter
 // covers and every list still has the same exact overflow traversal.
 const pad=isolated?Math.min(.008,o.r*4):Math.min(.002,o.r*2);
 expand(o.points,pad);expand(o.edges,pad);expand(o.tris,pad);
 refitCover(o.triTree);refitCover(o.edgeTree);o.generation={};
}
// Capsule projections use the same tree in native order with freshly
// refitted exact bounds. Keep that state independent of the search cover.
function refitCover(node){
 if(!node||!node.left)return;
 refitCover(node.left);refitCover(node.right);
 const a=node.left.cover,b=node.right.cover,c=node.cover??={};
 c.x0=Math.min(a.x0,b.x0);c.x1=Math.max(a.x1,b.x1);
 c.y0=Math.min(a.y0,b.y0);c.y1=Math.max(a.y1,b.y1);
 c.z0=Math.min(a.z0,b.z0);c.z1=Math.max(a.z1,b.z1);
}
function scan(a,b,minOrder,list,report){
 const i=a.ids[0],j=a.ids[1],box=list?a.cover:a;
 while(b){
   if(b.order>minOrder&&overlaps(box,list?b.cover:b)){
     if(b.left){b=b.left;continue;}
     const f=b.ids;
     if(a.owner!==b.owner||i!==f[0]&&i!==f[1]&&i!==f[2]&&(j===undefined||j!==f[0]&&j!==f[1])){
       if(list){
         if(list.count>=list.budget)return false;
         const index=list.count++;
         let slot=list.pairs[index];
         if(!slot)slot=list.pairs[index]={a,b,trial:null,n:null,w:null,gap:0,skip:false};
         slot.a=a;slot.b=b;slot.trial=null;
       }else contact(a,b,report);
     }
   }
   b=b.next;
 }
 return true;
}
function scanPacked(a,tree,minOrder,report){
 const {nodes,data}=tree,{x0,x1,y0,y1,z0,z1}=a,i=a.ids[0],j=a.ids[1];
 for(let p=0;p<data.length;){
   const next=data[p+7];
   if(data[p+6]>minOrder&&x0<=data[p+1]&&data[p]<=x1&&y0<=data[p+3]&&data[p+2]<=y1&&z0<=data[p+5]&&data[p+4]<=z1){
     if(next!==p+8){p+=8;continue;}
     const b=nodes[p/8],f=b.ids;
     if(a.owner!==b.owner||i!==f[0]&&i!==f[1]&&i!==f[2]&&(j===undefined||j!==f[0]&&j!==f[1]))contact(a,b,report);
   }
   p=next;
 }
}
// Installed only in an attested worker. A browser or a failed accelerator
// takes the original CPU traversal, without changing the solver clock.
let candidateDevice=null;
export function setContactCandidates(device){candidateDevice=device;}
function collect(a,b,edges,list,report){
 const batch=candidateDevice?.scan(a,b,edges,!!list);
 if(batch){
   for(let k=0;k<batch.hits.length;k++){
     const q=k<a.points.length?a.points[k]:a.edges[k-a.points.length];
     const i=q.ids[0],j=q.ids[1];
     for(const index of batch.hits[k]){
       const n=batch.nodes[index].node,f=n.ids;
       if(q.owner===n.owner&&(i===f[0]||i===f[1]||i===f[2]||j!==undefined&&(j===f[0]||j===f[1])))continue;
       if(!list){contact(q,n,report);continue;}
       if(list.count>=list.budget)return false;
       const pos=list.count++;
       const slot=list.pairs[pos]??={n:null,w:null,gap:0,skip:false};
       slot.a=q;slot.b=n;slot.trial=null;
     }
   }
   return true;
 }
 if(!list&&b.triPack){
   for(const p of a.points)scanPacked(p,b.triPack,-1,report);
 }else for(const p of a.points)if(!scan(p,b.triTree,-1,list,report))return false;
 if(edges){
   if(!list&&b.edgePack){
     for(const e of a.edges)scanPacked(e,b.edgePack,a===b?e.order:-1,report);
   }else for(const e of a.edges)if(!scan(e,b.edgeTree,a===b?e.order:-1,list,report))return false;
 }
 return true;
}
// A retained slot contains the initial plane, never an endpoint verdict.
// Evaluate the very same four displacement dots as closingRate directly
// against the live coordinates. Most planes remain separating. Those
// queries need no staging of point, inverse mass or velocity scratch.
// A potentially closing gap still enters full CCD in Gauss-Seidel order.
function projected(m,i,n){
 const p=m.p[i],q=m.prev[i];
 return n.x*(p.x-q.x)+n.y*(p.y-q.y)+n.z*(p.z-q.z);
}
function staysApart(slot,skin){
 const {a,b,n,gap}=slot;
 if(slot.skip)return true;
 if(!(gap>skin+tol))return false;
 const x=a.owner.m,y=b.owner.m,f=a.ids,g=b.ids;
 const rate=f.length===1?
   Math.max(projected(y,g[0],n),projected(y,g[1],n),projected(y,g[2],n))-projected(x,f[0],n):
   Math.max(projected(y,g[0],n),projected(y,g[1],n))-Math.min(projected(x,f[0],n),projected(x,f[1],n));
 return rate<=0||gap-skin>rate;
}
function pairs(a,b,edges,report){
 let list=a.lists?.get(b);
 if(!list){
   // Bound memory per mesh pair even in a dense fold. Fall back to
   // streaming the same tree traversal when the linear buffer fills.
   list={pairs:[],count:0,budget:16*(a.points.length+a.edges.length)};
   (a.lists??=new WeakMap()).set(b,list);
 }
 if(list.from!==a.generation||list.to!==b.generation||list.edges!==edges){
   list.from=a.generation;list.to=b.generation;list.edges=edges;list.count=0;
   list.stream=!collect(a,b,edges,list,report);
 }
 if(list.stream){
   updateStreaming(b,edges);
   return collect(a,b,edges,null,report);
 }
 const data=list.pairs,trial=report.trial,skin=a.r+b.r;
 for(let i=0;i<list.count;i++){
   const slot=data[i];
   if(!overlaps(slot.a,slot.b))continue;
   if(trial&&slot.trial===trial&&staysApart(slot,skin))continue;
   contact(slot.a,slot.b,report,undefined,trial?slot:null);
 }
}
export function softContacts(meshes,constraints,dt,profile,trial,partition,collectOnly=false,collectActive=false){
 const owners=[],report=diagnostics(dt);if(collectActive||(collectOnly&&trial?.collectActive===true))report.collectActive=true;report.trial=trial;report.collectOnly=collectOnly;report.witnesses=[];
 // A high-resolution moving surface can invalidate tens of thousands
 // of slots per projection. Stream exact BVH queries for this coupled
 // solve instead. The threshold changes storage only, never pair count.
 // An isolated unseamed drape benefits from coherent lists, except for
 // small standalone panels which cost less to traverse directly.
 const refitStart=profile&&performance.now();
 const stream=(!!trial&&meshes.some(m=>m.faces.length>=1024))||
   (!trial&&!partition&&meshes.length===1&&meshes[0].faces.length<128);
 for(const m of meshes){
   const {inv,edges,neighbors}=constraints(m),o=topology(m,inv,edges);
   o.neighbors=neighbors;
   refitSurface(o,stream,!trial&&!partition&&meshes.length===1);
   owners.push(o);
 }
 if(profile)profile.refitMs=(profile.refitMs??0)+performance.now()-refitStart;
 for(let i=0;i<owners.length;i++){
   const a=owners[i];
   for(let j=0;j<owners.length;j++){
     const b=owners[j];
     // Do not solve internal pairs twice when coupling two clocks.
     if(partition&&partition.has(a.m)===partition.has(b.m))continue;
     if(profile)profile.orderedPairs++;
     if(i!==j&&a.fullSurface&&b.fullSurface){
       const x=a.triTree,y=b.triTree;
       if(!overlaps(stream?x:x.cover,stream?y:y.cover))continue;
     }
     if(profile)profile.candidatePairs++;
     if(stream)collect(a,b,i<=j,null,report);
     else pairs(a,b,i<=j,report);
   }
 }
 return report;
}

// The existing continuous vertex-face and edge-edge contact algorithm
// also serves an actual kinematic body triangle surface. No body vertex
// is moved by the cloth reaction, and no unrelated body self-pairs are
// evaluated. Both directions of vertex-face contact are required to catch
// a body edge or small feature entering an otherwise clear cloth face.
// Exact existing contact narrow phase, scoped to the actual original
// material points/edges of witnessed intersecting faces. A local fitted
// repair does not rebuild/solve unrelated body or garment pairs.
export function localMaterialContacts(meshes,constraints,dt,sites,trial){
 const report=diagnostics(dt);report.trial=trial;report.witnesses=[];
 const owners=[];
 for(const m of meshes)if(sites.get(m)?.size){
   const s=constraints(m),o=topology(m,s.inv,s.edges);o.neighbors=s.neighbors;
   refitSurface(o,true);owners.push(o);
 }
 for(const a of owners){
   const ids=sites.get(a.m),edges=a.edges.filter(e=>e.ids.some(i=>ids.has(i)));
   for(const b of owners){
     for(const i of ids){
       const p=a.points[i];if(!p)throw RangeError('Missing local material point');
       if(b.triPack)scanPacked(p,b.triPack,-1,report);else scan(p,b.triTree,-1,null,report);
     }
     for(const e of edges){
       if(b.edgePack)scanPacked(e,b.edgePack,a===b?e.order:-1,report);else scan(e,b.edgeTree,a===b?e.order:-1,null,report);
     }
   }
 }
 return report;
}

export function kinematicSurfaceContacts(meshes,constraints,body,dt,{collectOnly=false,collectActive=false,vertexOnly=false,verticesByMesh,velocityContacts}={}){
 const report=diagnostics(dt);report.collectOnly=collectOnly;report.collectActive=collectActive;report.witnesses=[];if(vertexOnly&&velocityContacts)report.velocityContacts=velocityContacts;
 if(!body.faces.length||!meshes.length)return report;
 const inv=body.zeroInv??=body.p.map(()=>0),b=topology(body,inv);
 if(vertexOnly)prepareKinematicTriangles(body,b);else prepareKinematicFull(body,b);
 for(const m of meshes){
   const s=constraints(m),a=topology(m,s.inv,s.edges);a.neighbors=s.neighbors;
   b.mu=a.mu; // identical calibrated cloth/body Coulomb convention as existing rigid contact
   if(vertexOnly){
     // The actual garment vertex is the material contact site. No
     // straight coarse chord or body→fabric edge proxy is introduced.
     refitPoints(a);
     const selected=verticesByMesh?.get(m);
     if(selected){
       for(const i of selected){const point=a.points[i];if(!point)throw RangeError('Missing fitted contact vertex');
         if(b.triPack)scanPacked(point,b.triPack,-1,report);else scan(point,b.triTree,-1,null,report);
       }
     }else collect(a,b,false,null,report);
   }else{
     refitSurface(a,true);
     collect(a,b,true,null,report);
     collect(b,a,false,null,report);
   }
 }
 return report;
}

// Exact same swept body hierarchy serves the initial static face
// feasibility query. Current triangle intersection tests reject every
// broad-phase false positive; a pose change refits the actual endpoints.
export function kinematicTriangleQuery(body){
 body.prev??=body.p;
 const inv=body.zeroInv??=body.p.map(()=>0),b=topology(body,inv);
 prepareKinematicTriangles(body,b);
 return (bounds,visit)=>{
   const q={x0:bounds.min.x,x1:bounds.max.x,y0:bounds.min.y,y1:bounds.max.y,z0:bounds.min.z,z1:bounds.max.z};
   for(let node=b.triTree;node;){
     if(!overlaps(node,q)){node=node.next;continue;}
     if(node.left){node=node.left;continue;}
     visit(node.ids);node=node.next;
   }
 };
}

function againstCapsule(item,bounds){
 return item.x0<=bounds.max.x&&item.x1>=bounds.min.x&&item.y0<=bounds.max.y&&
    item.y1>=bounds.min.y&&item.z0<=bounds.max.z&&item.z1>=bounds.min.z;
}
// Traverse the swept tree for large meshes. Returning candidates in
// native order preserves Gauss-Seidel updates (also for coincident edges).
// Refit faces before the first capsule and edges after its face corrections,
// exactly as for the dense traversal. No exact capsule bound survives a solver sweep.
function candidates(o,kind,bounds,dense){
 const items=o[kind],list=o.candidates??=[];
 list.length=0;
 if(dense||items.length<128){
   for(const item of items)if(againstCapsule(item,bounds))list.push(item);
 }else{
   let node=kind==='tris'?o.triTree:o.edgeTree;
   // A large body capsule can cover every item. In that case the
   // native array already has exactly the required ordering.
   if(bounds.min.x<=node.x0&&bounds.max.x>=node.x1&&bounds.min.y<=node.y0&&bounds.max.y>=node.y1&&
      bounds.min.z<=node.z0&&bounds.max.z>=node.z1)return items;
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
// Reject a capsule endpoint only when the *current* swept triangle
// lies entirely beyond its swept sphere. Projections earlier in this
// pass can have moved a corner even after the broad-phase refit.
function touchesEndpoint(m,f,p,q,r){
 const a=m.p[f[0]],b=m.p[f[1]],c=m.p[f[2]],u=m.prev[f[0]],v=m.prev[f[1]],w=m.prev[f[2]];
 return Math.min(p.x,q.x)-r<=Math.max(a.x,b.x,c.x,u.x,v.x,w.x)&&Math.max(p.x,q.x)+r>=Math.min(a.x,b.x,c.x,u.x,v.x,w.x)&&
   Math.min(p.y,q.y)-r<=Math.max(a.y,b.y,c.y,u.y,v.y,w.y)&&Math.max(p.y,q.y)+r>=Math.min(a.y,b.y,c.y,u.y,v.y,w.y)&&
   Math.min(p.z,q.z)-r<=Math.max(a.z,b.z,c.z,u.z,v.z,w.z)&&Math.max(p.z,q.z)+r>=Math.min(a.z,b.z,c.z,u.z,v.z,w.z);
}
// A capsule's closest pair with a triangle is either an endpoint vs
// triangle or its axis vs a boundary edge before penetration. A sphere
// needs just one endpoint. Endpoint mass is infinite (kinematic rig).
const bodies=new WeakMap();
function capsulePrimitives(shape){
 let primitives=bodies.get(shape);
 if(!primitives){
   const body={m:{p:[null,null],prev:[null,null],id:shape.id},inv:[0,0]};
   primitives={body,point:primitive(body,[0]),end:primitive(body,[1]),edge:primitive(body,[0,1])};
   bodies.set(shape,primitives);
 }
 return primitives;
}
// For repeated capsule queries, keep each point's six outside tests.
// A swept primitive misses the capsule box iff all its points lie
// outside the same separating slab. Unchanged masks reproduce exactly
// the previous candidate list, independently of the actual positions.
function capsuleLists(o,index,bounds){
 const lists=o.capsuleLists??=[];
 const list=lists[index]??={mask:new Uint8Array(o.points.length),tris:[],edges:[]};
 const {min,max}=bounds,{mask,tris,edges}=list;
 let changed=!list.ready;
 for(let i=0;i<o.points.length;i++){
   const p=o.points[i];
   const bits=!(p.x0<=max.x)|(!(p.x1>=min.x)<<1)|(!(p.y0<=max.y)<<2)|
              (!(p.y1>=min.y)<<3)|(!(p.z0<=max.z)<<4)|(!(p.z1>=min.z)<<5);
   if(bits!==mask[i]){mask[i]=bits;changed=true;}
 }
 if(changed){
   tris.length=edges.length=0;
   for(const t of o.tris){
     const f=t.ids;
     if(!(mask[f[0]]&mask[f[1]]&mask[f[2]]))tris.push(t);
   }
   for(const t of o.edges)if(!(mask[t.ids[0]]&mask[t.ids[1]]))edges.push(t);
   list.ready=true;
 }
 return list;
}
export function projectCapsules(m,shapes,inv,dt,touch,collectOnly=false,collectActive=false){
 const report=diagnostics(dt);if(collectActive)report.collectActive=true;report.collectOnly=collectOnly;report.witnesses=[];
 report.workBoundJ=0;
 // With a single segment, refitting every internal node costs at
 // least one full tree walk before the first query. Test the same
 // swept leaves once, already in projection order. Still build the
 // tree on first use: that fixes subsequent self-contact ordering.
 const dense=shapes.length===1;
 let o,edgesReady=false,index=0,masked=false;
 for(const shape of shapes){
   if(!shape.segment)continue;
   if(!o){
     o=topology(m,inv);refitPoints(o);
     // Bound worst-case candidate storage by switching to the existing
     // threaded search for larger products. Never truncate a list.
     // NaN bounds need the original min/max propagation on failed trials.
     masked=!dense&&o.tris.length>=128&&shapes.length*(o.tris.length+o.edges.length+o.points.length)<=131072&&
       o.points.every(p=>p.x0<=p.x1&&p.y0<=p.y1&&p.z0<=p.z1);
     if(!masked||!o.triTree)refitFaces(o);
     if(o.tris.length>=128){
       o.triTree??=threaded(build(o.tris.slice()));
       if(!dense&&!masked)update(o.triTree);
     }
   }
   const {a,b,oldA,oldB,r}=shape.segment,previous=report.normalImpulseNs;
   const {body,point,end,edge}=capsulePrimitives(shape);
   body.m.p[0]=a;body.m.p[1]=b;body.m.prev[0]=oldA;body.m.prev[1]=oldB;
   body.m.id=shape.id;body.m.capsuleAxis=body.m.kinematicSurface=true;body.r=r;body.mu=o.mu;
   const sphere=a.equals(b)&&oldA.equals(oldB);
   const lists=masked?capsuleLists(o,index++,shape.bounds):null;
   for(const tri of lists?.tris??candidates(o,'tris',shape.bounds,dense)){
     if(sphere||touchesEndpoint(m,tri.ids,a,oldA,r+o.r+tol))contact(point,tri,report,touch);
     if(!sphere&&touchesEndpoint(m,tri.ids,b,oldB,r+o.r+tol))contact(end,tri,report,touch);
   }
   if(!sphere&&!edgesReady){
     if(!masked||!o.edgeTree)refitEdges(o);
     edgesReady=true;
     if(o.edges.length>=128){
       o.edgeTree??=threaded(build(o.edges.slice()));
       if(!dense&&!masked)update(o.edgeTree);
     }
   }
   if(!sphere)for(const e of lists?.edges??candidates(o,'edges',shape.bounds,dense))contact(edge,e,report,touch);
   // An axis point moves at most as fast as the faster endpoint.
   // Bound the magnitude of total impulse by the Coulomb cone.
   const speed=Math.max(a.distanceTo(oldA),b.distanceTo(oldB))/dt;
   report.workBoundJ+=(report.normalImpulseNs-previous)*Math.hypot(1,o.mu.staticFriction)*speed;
 }
 return report;
}
