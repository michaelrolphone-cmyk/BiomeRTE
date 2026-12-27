// Actual posed body mesh used as a kinematic contact surface for the
// existing continuous shell contact kernel.  Spatial admission clips only
// the exact swept broad-phase bounds; no material sample is hidden.
import {Box3,Vector3} from 'three';
import {kinematicTriangleQuery} from './textile_contact.js';
const unit=.0024,V=(...x)=>new Vector3(...x);

export function posedBodySurface(sim,meshes,material,prior=null,previousSurface=null){
 const bounds=new Box3();
 for(const m of meshes)for(let i=0;i<m.p.length;i++){bounds.expandByPoint(m.p[i]);bounds.expandByPoint(m.prev[i]);}
 bounds.expandByScalar(material.thickness);
 const points=[],old=[],faces=[],B=sim.fabric.B,global=new Map(),source=new Map(),skinTopology=[];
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
   for(const [key,k] of previousSurface.global){
     const q=V(B[key*12]*unit,B[key*12+1]*unit,B[key*12+2]*unit);
     previousSurface.prev[k].copy(prior?.get(key)??q);
     previousSurface.p[k].copy(q);source.set(key,q);
   }
   previousSurface.source=source;previousSurface.sweepRevision={};return previousSurface;
 }
 let offset=0;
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
