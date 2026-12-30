// Actual posed body mesh used as a kinematic contact surface for the
// existing continuous shell contact kernel.  Spatial admission clips only
// the exact swept broad-phase bounds; no material sample is hidden.
import {Box3,Vector3} from 'three';
import {resolveMaterial} from './textile_presets.js';
import {importContactOrder,kinematicTriangleQuery,kinematicSurfaceContacts,exportContactOrder,contactOrderIdentity} from './textile_contact.js';
const unit=.0024,V=(...x)=>new Vector3(...x);
export const posedSkinUnitM=unit;

export function posedBodySurface(sim,meshes,material,prior=null,previousSurface=null){
 const bounds=new Box3();
 for(const m of meshes)for(let i=0;i<m.p.length;i++){bounds.expandByPoint(m.p[i]);bounds.expandByPoint(m.prev[i]);}
 bounds.expandByScalar(material.thickness);
 const points=[],old=[],faces=[],B=sim.fabric.B,global=new Map(),skinTopology=[];let source;
 let off=0;
 for(const [it,n] of sim.fabric.base){
   const ix=it.o.geometry.index?.array;
   if(ix&&it.o.visible&&!/^(Arms|Surface)_solid/.test(it.id))skinTopology.push({it,ix,off,n});
   off+=n;
 }
 if(!meshes.length&&previousSurface?.skinTopology&&previousSurface.material===material&&skinTopology.length===previousSurface.skinTopology.length&&skinTopology.every((r,i)=>{const q=previousSurface.skinTopology[i];return r.it===q.it&&r.ix===q.ix&&r.off===q.off&&r.n===q.n;})){
   // The exact skin triangles and global vertex addresses are unchanged;
   // only the current and previous posed positions differ. Refit the
   // existing acceleration hierarchy instead of sorting 190k faces anew.
   // The accepted prior is immutable until numerical acceptance. Reuse
   // only the other source buffer (also on rejected proposals), retaining
   // exact authored address order and both Float64 endpoints.
   const buffers=previousSurface.sourceBuffers??=[];
   source=buffers.find(row=>row!==prior);
   if(!source){source=new Map();buffers.push(source);}
   for(const [key,k] of previousSurface.global){
     let q=source.get(key);
     if(!q){q=V();source.set(key,q);}
     q.set(B[key*12]*unit,B[key*12+1]*unit,B[key*12+2]*unit);
     previousSurface.prev[k].copy(prior?.get(key)??q);
     previousSurface.p[k].copy(q);
   }
   previousSurface.source=source;previousSurface.sweepRevision={};return previousSurface;
 }
 source=new Map();let offset=0;
 for(const [it,n] of sim.fabric.base){
   // Match the actual authored external skin surfaces used by the
   // native body, not duplicated internal render-only representations.
   const geo=it.o.geometry,ix=geo.index?.array;
   if(!ix||!it.o.visible||/^(Arms|Surface)_solid/.test(it.id)){offset+=n;continue;}
   const get=i=>{
     const key=offset+i;
     if(!source.has(key))source.set(key,V(B[key*12]*unit,B[key*12+1]*unit,B[key*12+2]*unit));
     return source.get(key);
   };
   const include=i=>{
     const key=offset+i;if(global.has(key))return global.get(key);
     const k=points.length,position=get(i);global.set(key,k);points.push(position.clone());
     old.push(prior?.get(key)?.clone()??position.clone());return k;
   };
   for(let j=0;j<ix.length;j+=3){
     const f=[ix[j],ix[j+1],ix[j+2]],q=f.map(get),prev=f.map(i=>prior?.get(offset+i)??get(i));
     const x=Math.min(...q.map(v=>v.x),...prev.map(v=>v.x)),X=Math.max(...q.map(v=>v.x),...prev.map(v=>v.x));
     const y=Math.min(...q.map(v=>v.y),...prev.map(v=>v.y)),Y=Math.max(...q.map(v=>v.y),...prev.map(v=>v.y));
     const z=Math.min(...q.map(v=>v.z),...prev.map(v=>v.z)),Z=Math.max(...q.map(v=>v.z),...prev.map(v=>v.z));
     if(meshes.length&&(X<bounds.min.x||x>bounds.max.x||Y<bounds.min.y||y>bounds.max.y||Z<bounds.min.z||z>bounds.max.z))continue;
     faces.push(f.map(include));
   }
   offset+=n;
 }
 return {id:'resident-surface',kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{},p:points,prev:old,faces,material,source,global,skinTopology:meshes.length?null:skinTopology};
}

// A kinematic body has an exterior side independent of the relative
// mesh identifiers. Actual incident posed triangles determine its
// normal, corrected for authored mirrored/open sections by the same
// enrolled occupancy orientation used for static contact.
export function bindExteriorContact(body,orient,inside){
 body.insideContactPoint=inside;
 if(!body.contactIncident){
   body.contactIncident=body.p.map(()=>[]);
   for(const f of body.faces)for(const i of f)body.contactIncident[i].push(f);
 }
 let revision=body.sweepRevision;const cache=new Map(),sample=(i,t)=>body.prev[i].clone().lerp(body.p[i],t);
 body.exteriorContactNormal=(ids,t)=>{
   if(revision!==body.sweepRevision){cache.clear();revision=body.sweepRevision;}
   const faces=ids.length===3?[ids]:body.contactIncident[ids[0]].filter(f=>ids.every(i=>f.includes(i)));
   const sum=V();
   for(const face of faces){
     const address=face.join(',');
     let normal=t===0?cache.get(address):null;
     if(!normal){
       const p=face.map(i=>sample(i,t)),cross=V().subVectors(p[1],p[0]).cross(V().subVectors(p[2],p[0]));
       if(!cross.lengthSq())continue;
       normal=orient(p,cross.normalize());
       if(t===0)cache.set(address,normal.clone());
     }
     // At an actual shared edge/vertex, incident outward faces each
     // contribute. Never choose a side by object name or index order.
     sum.add(normal);
   }
   if(sum.lengthSq())return sum.normalize();
   return null;
 };
 return body;
}

// Investigate actual overlapping body interfaces by exact ray intersections
// with the posed skin union. The first nonincident boundary along each
// direction can distinguish entry from exit; do not use garment names.
export function bodyUnionRayAudit(body,ids,t,orient){
 const p=ids.map(i=>body.prev[i].clone().lerp(body.p[i],t)),center=p.reduce((q,v)=>q.add(v),V()).divideScalar(p.length);
 const n=p.length===3?p[1].clone().sub(p[0]).cross(p[2].clone().sub(p[0])).normalize():body.exteriorContactNormal?.(ids,t);
 if(!n?.lengthSq())return null;
 const query=kinematicTriangleQuery(body),bounds=new Box3().setFromPoints(body.p),span=bounds.getSize(V()).length()+center.distanceTo(bounds.getCenter(V()));
 function search(dir){
   let nearest=null;
   const end=center.clone().addScaledVector(dir,span),range=new Box3().setFromPoints([center,end]).expandByScalar(1e-10);
   query(range,face=>{
     if(ids.every(i=>face.includes(i)))return;
     const pts=face.map(i=>body.prev[i].clone().lerp(body.p[i],t)),e=pts[1].clone().sub(pts[0]),f=pts[2].clone().sub(pts[0]),cross=V().crossVectors(dir,f),det=e.dot(cross);
     if(Math.abs(det)<=Number.EPSILON*Math.sqrt(e.lengthSq()*cross.lengthSq()))return;
     const q=center.clone().sub(pts[0]),u=q.dot(cross)/det;
     if(u<-1e-10||u>1+1e-10)return;
     const z=V().crossVectors(q,e),v=dir.dot(z)/det;if(v<-1e-10||u+v>1+1e-10)return;
     const distance=f.dot(z)/det;if(!(distance>1e-8&&distance<span)||nearest&&distance>=nearest.distanceM)return;
     const normal=orient(pts,e.cross(f).normalize());
     nearest={distanceM:distance,dot:normal.dot(dir),face:face.slice()};
   });
   return nearest;
 }
 return [search(n),search(n.clone().negate())];
}

// Generalized oriented winding number of the complete, actual posed skin.
// Unlike an occupancy raster this is evaluated from the authored surface.
export function posedSkinWinding(body,q,t=1){
 const a=V(),b=V(),c=V(),cross=V();let sum=0;
 for(const face of body.faces){
   const read=(v,i)=>v.copy(body.prev[i]).lerp(body.p[i],t).sub(q);
   read(a,face[0]);read(b,face[1]);read(c,face[2]);
   const A=a.length(),B=b.length(),C=c.length();
   if(!A||!B||!C)continue;
   const numerator=a.dot(cross.crossVectors(b,c));
   const denominator=A*B*C+a.dot(b)*C+b.dot(c)*A+c.dot(a)*B;
   sum+=2*Math.atan2(numerator,denominator);
 }
 return sum/(4*Math.PI);
}

// Declarative equivalent of the native moving surface callback. Only
// callbacks constructed here have an exact device representation.
const deviceProjectors=new WeakMap(),signedSkin=new WeakSet(),preparedOrders=new WeakMap();
// Moving poses and interpolated retry intervals share the authored faces.
// A mutable face array alone cannot prove closure. Keep both the exact
// addresses and the face objects used by the incident-normal lists.
const closedSurfaces=new WeakMap(),incidentSurfaces=new WeakMap();
function closedSurface(faces,vertices){
 const old=closedSurfaces.get(faces);
 if(old&&old.vertices===vertices&&old.rows.length===faces.length){
   let i=0;
   for(;i<faces.length;i++){
     const f=faces[i],k=3*i;
     if(f!==old.rows[i]||f.length!==3||f[0]!==old.ids[k]||f[1]!==old.ids[k+1]||f[2]!==old.ids[k+2])break;
   }
   if(i===faces.length)return old;
 }
 const ids=new Uint32Array(3*faces.length);
 const edges=new Map();
 for(let i=0;i<faces.length;i++){
   const face=faces[i];
   if(face.length!==3)throw Error('Invalid signed skin face');
   for(let j=0;j<3;j++){
     const a=face[j],b=face[(j+1)%3];
     if(!Number.isInteger(a)||a<0||a>=vertices)throw Error('Invalid signed skin vertex');
     ids[3*i+j]=a;
     const key=a<b?a+','+b:b+','+a;
     const row=edges.get(key)??[0,0];row[a<b?0:1]++;edges.set(key,row);
   }
 }
 for(const [a,b] of edges.values())if(a!==1||b!==1)throw Error('Signed skin is not a consistently oriented closed surface');
 const proof={vertices,ids,rows:faces.slice()};
 closedSurfaces.set(faces,proof);
 return proof;
}
export function bindOrientedClosedSkin(body){
 // Closure is topological. Outward orientation depends on the current
 // geometry and must be measured even when all addresses still match.
 const proof=closedSurface(body.faces,body.p.length),cross=V();
 const volume=body.faces.reduce((v,[a,b,c])=>v+body.p[a].dot(cross.crossVectors(body.p[b],body.p[c])),0);
 if(!(volume>0))throw Error('Signed skin has no measured outward orientation');
 if(incidentSurfaces.get(body.contactIncident)!==proof)body.contactIncident=null;
 bindExteriorContact(body,(_,n)=>n,(q,t)=>posedSkinWinding(body,q,t)>.5);
 incidentSurfaces.set(body.contactIncident,proof);
 signedSkin.add(body);return body;
}
// A complete colocated packet already carries the immutable primitive
// order. Verify it before native packing without building a second,
// unused object BVH. A CPU projection still needs the actual CPU tree.
const stagedSkinOrders=new WeakMap();
export function stageKinematicOrder(body,order){
 const {faces,p}=body,top=order?.topology;
 if(!body.fixedSweptGeometry||!body.kinematicSurface||order?.version!==1||
    !Array.isArray(top?.faces)||top.faces.length!==faces.length||!Array.isArray(top.edges))
   throw TypeError('Invalid kinematic topology');
 resolveMaterial(body.material);
 const seen=new Set(),stride=p.length,small=Number.isSafeInteger(stride*stride);
 for(let i=0;i<faces.length;i++){
   const face=faces[i],check=top.faces[i];
   if(!Array.isArray(check)||check.length!==3||face.length!==3)throw TypeError('Invalid kinematic face');
   for(let j=0;j<3;j++){
     const a=face[j],b=face[(j+1)%3];
     if(check[j]!==a||!Number.isInteger(a)||a<0||a>=stride)throw TypeError('Kinematic face mismatch');
     // Same first-directed occurrence of each undirected edge as edgesOf.
     const lo=Math.min(a,b),hi=Math.max(a,b),key=small?lo*stride+hi:lo+':'+hi;
     if(seen.has(key))continue;
     const row=top.edges[seen.size];
     if(!Array.isArray(row)||row.length!==2||row[0]!==a||row[1]!==b)throw TypeError('Kinematic edge mismatch');
     seen.add(key);
   }
 }
 if(seen.size!==top.edges.length)throw TypeError('Unexpected kinematic edge');
 for(const [values,n] of [[order.triangles,faces.length],[order.edges,seen.size]]){
   if(!Array.isArray(values)||!n||values.length!==n)throw TypeError('Missing kinematic order');
   const used=new Uint8Array(n);
   for(const id of values){
     if(!Number.isSafeInteger(id)||id<0||id>=n||used[id])throw TypeError('Invalid kinematic order');
     used[id]=1;
   }
 }
 const entry={order,identity:Symbol(),imported:false};
 stagedSkinOrders.set(body,entry);
 return entry.identity;
}
function ensureContactTree(body){
 const staged=stagedSkinOrders.get(body);
 if(staged&&!staged.imported){
   importContactOrder(body,{inv:body.zeroInv??=body.p.map(()=>0)},staged.order);
   staged.imported=true;
 }
}

export function kinematicSurfaceProjector(skin,constraints){
 let last,revision;
 const start=skin.prev,end=skin.p;
 const stationary=start.every((p,i)=>p.equals(end[i]));
 function at(from,to){
   if(!last||last.from!==from||last.to!==to){
     const interpolate=t=>t===0?start:t===1?end:end.map((q,i)=>new Vector3().lerpVectors(start[i],q,t));
     revision=stationary||from===0&&to===1?skin:
       {...skin,p:interpolate(to),prev:interpolate(from),sweepRevision:{}};
     // Existing arbitrary callbacks retain their CPU semantics. A
     // declaratively signed body gets the exact subinterval winding.
     if(revision!==skin&&signedSkin.has(skin))bindOrientedClosedSkin(revision);
     last={from,to};
   }
   return revision;
 }
 const project=(meshes,dt,from,to)=>{
   const body=at(from,to);let workBoundJ=0;
   ensureContactTree(body);
   for(const m of meshes){
     const result=kinematicSurfaceContacts([m],constraints,body,dt);
     m.contactEstimate.forceN+=result.normalImpulseNs/dt;workBoundJ+=result.workBoundJ;
   }
   return workBoundJ;
 };
 deviceProjectors.set(project,at);return project;
}
export function deviceSurfaceFor(project,from,to,m,every){
 const at=deviceProjectors.get(project);if(!at)return null;
 const body=at(from,to);
 if(!body.faces.length||!body.kinematicSurface||
   (body.exteriorContactNormal||body.insideContactPoint)&&!signedSkin.has(body))return null;
 let entry=stagedSkinOrders.get(body);
 if(!entry){
   kinematicTriangleQuery(body);
   const identity=contactOrderIdentity(body);
   entry=preparedOrders.get(body);
   if(!entry||entry.identity!==identity){entry={identity,order:exportContactOrder(body)};preparedOrders.set(body,entry);}
 }
 const {order,identity}=entry;
 if(!identity||!order?.triangles||!order.edges)return null;
 return {body,order,identity,revision:body.sweepRevision,signed:signedSkin.has(body),positive:m.id>body.id,every};
}
