// Static material feasibility at actual intersecting triangles. This is
// used when constructing a newly visible article with no accepted prior
// exterior surface. It must not infer a continuous contact side by
// sweeping from an already penetrated source. Ordinary motion still uses CCD.
import {Box3,Triangle,Vector3} from 'three';
import {kinematicTriangleQuery} from './textile_contact.js';
const V=()=>new Vector3();
const edge=(a,b)=>V().subVectors(a,b);
function segmentTriangle(a,b,[x,y,z]){
 const e=edge(y,x),f=edge(z,x),d=edge(b,a),p=V().crossVectors(d,f),det=e.dot(p);
 if(Math.abs(det)<=Number.EPSILON*Math.sqrt(e.lengthSq()*p.lengthSq()))return null;
 const q=edge(a,x),u=q.dot(p)/det;
 if(u<-1e-10||u>1+1e-10)return null;
 const r=V().crossVectors(q,e),v=d.dot(r)/det;
 if(v<-1e-10||u+v>1+1e-10)return null;
 const t=f.dot(r)/det;
 return t>1e-8&&t<1-1e-8?{t,bary:[1-u-v,u,v]}:null;
}
function box(p){return new Box3().setFromPoints(p);}
export function staticMaterialContactRows(surfaces,body,clearance,orient){
 const query=kinematicTriangleQuery(body),rows=[];let intersections=0;
 for(const surface of surfaces)for(const face of surface.faces){
   const p=face.map(i=>surface.p[i]),b=box(p);
   query(b,ids=>{
       const bodyPoints=ids.map(i=>body.p[i]);if(!box(bodyPoints).intersectsBox(b))return;
       const edgeHits=[],faceHits=[];
       for(let i=0;i<3;i++){
         const j=(i+1)%3,hit=segmentTriangle(p[i],p[j],bodyPoints);
         if(hit)edgeHits.push({i,j,hit});
         const reverse=segmentTriangle(bodyPoints[i],bodyPoints[j],p);
         if(reverse)faceHits.push(reverse);
       }
       if(!edgeHits.length&&!faceHits.length)return;
       const bodyNormal=V().crossVectors(edge(bodyPoints[1],bodyPoints[0]),edge(bodyPoints[2],bodyPoints[0])).normalize();
       const normal=orient?orient(bodyPoints,bodyNormal):bodyNormal;
       if(!normal?.lengthSq())return;
       const candidates=[];
       for(const {i,j,hit} of edgeHits){
         const d0=edge(p[i],bodyPoints[0]).dot(normal),d1=edge(p[j],bodyPoints[0]).dot(normal),inside=d0<d1?i:j,dist=Math.max(0,-Math.min(d0,d1));
         const depth=Math.min(dist,clearance),t=hit.t+(inside===i?-1:1)*(depth/(Math.abs(d0-d1)||1));
         const w=[0,0,0];w[i]=1-t;w[j]=t;
         candidates.push({w,depth:clearance+depth});
       }
       for(const hit of faceHits)candidates.push({w:hit.bary,depth:clearance});
       intersections++;
       for(const {w,depth} of candidates){
         const gradient=new Map();
         for(let i=0;i<3;i++)if(w[i])for(const [k,v] of surface.gradient(surface.used[face[i]],normal)){
           if(!gradient.has(k))gradient.set(k,V());gradient.get(k).addScaledVector(v,w[i]);
         }
         if(gradient.size)rows.push({gradient,depth,bodyNormalTravel:0,sources:surface.it?face.filter((_,i)=>w[i]).map(i=>({it:surface.it,i:surface.used[i]})):[]});
       }
   });
 }
 return {intersections,rows};
}

// A physical coarse panel is a real control metric, with exact direct
// nodal Jacobian. Initial material construction uses actual intersecting
// coarse triangles with the same material-thickness contact law.
export function coarseMaterialSurfaces(meshes){
 let offset=0;return meshes.map(m=>{const first=offset;offset+=m.p.length;return {id:m.id,p:m.p,faces:m.faces,used:m.p.map((_,i)=>i),gradient:(i,n)=>new Map([[first+i,n.clone()]])};});
}

// A completely embedded material point may have no triangle crossing.
// For samples flagged by the enrolled broad-phase occupancy, verify the
// signed distance to the nearest actual posed triangle before applying
// any correction. Raster clearance alone does not establish penetration.
// The nearest point's normal is interpreted with actual surface winding
// and the same orientation probe as the continuous contact.
export function signedMaterialContactRows(surfaces,body,clearance,orient,occupancy){
 const query=kinematicTriangleQuery(body),triangle=new Triangle(),near=V(),normal=V(),margin=new Box3(),rows=[];
 const bounds=new Box3().setFromPoints(body.p),extent=bounds.getSize(V()).length(),center=bounds.getCenter(V());
 let checked=0,inside=0,maxInsideM=0,uncertain=0;
 for(const surface of surfaces)for(let i=0;i<surface.p.length;i++){
   const q=surface.p[i],candidate=occupancy(q);
   if(!(candidate>0))continue;
   checked++;
   let best=Infinity,signed=0,axis=null,r=Math.max(clearance,candidate*2);
   // Expand until the nearest feature is proven nearer than every
   // excluded point. The geometry's own extent bounds this search.
   const span=extent+q.distanceTo(center);
   while(r<=span*2){
     margin.min.copy(q).addScalar(-r);margin.max.copy(q).addScalar(r);
     query(margin,ids=>{
       const p=ids.map(i=>body.p[i]);triangle.set(...p);triangle.closestPointToPoint(q,near);
       const dist=q.distanceToSquared(near);if(dist>=best)return;
       triangle.getNormal(normal);if(!normal.lengthSq())return;
       const n=orient?orient(p,normal.clone()):normal.clone();
       best=dist;signed=q.clone().sub(near).dot(n);axis=n;
     });
     if(best<=r*r)break;
     r*=2;
   }
   if(!axis){uncertain++;continue;}
   if(signed>=0)continue;
   inside++;maxInsideM=Math.max(maxInsideM,-signed);
   const gradient=surface.gradient(surface.used[i],axis);
   if(gradient.size)rows.push({gradient,depth:clearance-signed,bodyNormalTravel:0,sources:surface.it?[{it:surface.it,i:surface.used[i]}]:[]});
 }
 return {rows,inside,checked,maxInsideM,uncertain};
}
