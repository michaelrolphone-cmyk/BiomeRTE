// Actual posed body mesh used as a kinematic contact surface for the
// existing continuous shell contact kernel.  Spatial admission clips only
// the exact swept broad-phase bounds; no material sample is hidden.
import {Box3,Vector3} from 'three';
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
