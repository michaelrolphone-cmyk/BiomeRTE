// Static material feasibility at actual intersecting triangles. This is
// used when constructing a newly visible article with no accepted prior
// exterior surface. It must not infer a continuous contact side by
// sweeping from an already penetrated source. Ordinary motion still uses CCD.
import {Box3,Triangle,Vector3} from 'three';
import {kinematicTriangleQuery} from './textile_contact.js';
const V=()=>new Vector3();
const edge=(a,b)=>V().subVectors(a,b);
// Adaptive determinant sign of the exact IEEE-754 coordinates. The
// expensive integer fallback is used only when the floating error bound
// cannot certify an orientation (e.g. adjacent coplanar material faces).
const orientationBits=new DataView(new ArrayBuffer(8));
function exactDouble(value){
 orientationBits.setFloat64(0,value,false);const bits=orientationBits.getBigUint64(0,false),exponent=Number((bits>>52n)&2047n),fraction=bits&((1n<<52n)-1n);
 return {n:(bits>>63n?-1n:1n)*(exponent?fraction+(1n<<52n):fraction),e:exponent?exponent-1075:-1074};
}
export function orient3dSign(a,b,c,d){
 const x=edge(a,d),y=edge(b,d),z=edge(c,d),det=x.dot(V().crossVectors(y,z));
 const permanent=Math.abs(x.x)*(Math.abs(y.y*z.z)+Math.abs(y.z*z.y))+Math.abs(x.y)*(Math.abs(y.x*z.z)+Math.abs(y.z*z.x))+Math.abs(x.z)*(Math.abs(y.x*z.y)+Math.abs(y.y*z.x));
 if(Math.abs(det)>16*Number.EPSILON*permanent)return Math.sign(det);
 const values=[a,b,c,d].flatMap(p=>p.toArray()).map(exactDouble),e=Math.min(...values.filter(v=>v.n!==0n).map(v=>v.e));
 if(!Number.isFinite(e))return 0;
 const v=values.map(x=>x.n===0n?0n:x.n<<BigInt(x.e-e)),X=v.slice(0,3).map((u,i)=>u-v[9+i]),Y=v.slice(3,6).map((u,i)=>u-v[9+i]),Z=v.slice(6,9).map((u,i)=>u-v[9+i]);
 const q=X[0]*(Y[1]*Z[2]-Y[2]*Z[1])-X[1]*(Y[0]*Z[2]-Y[2]*Z[0])+X[2]*(Y[0]*Z[1]-Y[1]*Z[0]);
 return q>0n?1:q<0n?-1:0;
}
function segmentTriangle(a,b,[x,y,z]){
 const sa=orient3dSign(x,y,z,a),sb=orient3dSign(x,y,z,b);if(!sa||!sb||sa===sb)return null;
 const e=edge(y,x),f=edge(z,x),d=edge(b,a),p=V().crossVectors(d,f),det=e.dot(p);
 if(Math.abs(det)<=Number.EPSILON*Math.sqrt(e.lengthSq()*p.lengthSq()))return null;
 const q=edge(a,x),u=q.dot(p)/det;
 if(u<-1e-10||u>1+1e-10)return null;
 const r=V().crossVectors(q,e),v=d.dot(r)/det;
 if(v<-1e-10||u+v>1+1e-10)return null;
 const t=f.dot(r)/det;
 return t>1e-8&&t<1-1e-8?{t,bary:[1-u-v,u,v]}:null;
}
export function properTriangleCrossing(p,q){for(const [a,b] of [[p,q],[q,p]])for(let i=0;i<3;i++){const h=segmentTriangle(a[i],a[(i+1)%3],b);if(h&&h.bary.every(w=>w>1e-8))return true;}return false;}
// Exact centerline/triangle clearance: endpoint-to-face, segment-to-edge
// and proper segment/face intersection. An exterior corridor is evidence
// that a point can traverse to a known exterior location through no skin
// surface; it is not inferred from open authored surface winding alone.
function segmentDistance2(p,q,a,b){
 const u=edge(q,p),v=edge(b,a),w=edge(p,a),A=u.lengthSq(),B=u.dot(v),C=v.lengthSq(),D=u.dot(w),E=v.dot(w);
 const clamp=x=>Math.max(0,Math.min(1,x)),values=[];
 const at=(s,t)=>w.clone().addScaledVector(u,s).addScaledVector(v,-t).lengthSq();
 if(A>0&&C>0){const det=A*C-B*B;if(det>Number.EPSILON*A*C){const s=(B*E-C*D)/det,t=(A*E-B*D)/det;if(s>=0&&s<=1&&t>=0&&t<=1)values.push(at(s,t));}}
 values.push(at(0,C?clamp(E/C):0),at(1,C?clamp((E+B)/C):0),at(A?clamp(-D/A):0,0),at(A?clamp((B-D)/A):0,1));return Math.min(...values);
}
export function materialPathClearance(body,p,end,clearance,query=kinematicTriangleQuery(body)){
 const range=new Box3().setFromPoints([p,end]).expandByScalar(clearance),tri=new Triangle(),q=V();
 let distance2=Infinity,count=0;
 query(range,ids=>{
   count++;const f=ids.map(i=>body.p[i]);if(segmentTriangle(p,end,f)){distance2=0;return;}
   tri.set(...f);distance2=Math.min(distance2,p.distanceToSquared(tri.closestPointToPoint(p,q)),end.distanceToSquared(tri.closestPointToPoint(end,q)));
   for(let j=0;j<3;j++)distance2=Math.min(distance2,segmentDistance2(p,end,f[j],f[(j+1)%3]));
 });
 return {clear:clearance===0?distance2>0:distance2>=clearance*clearance,distanceM:Math.sqrt(distance2),count};
}
export function exteriorCorridor(body,p,end,clearance,query=kinematicTriangleQuery(body)){
 if(new Box3().setFromPoints(body.p).containsPoint(end))return {clear:false,distanceM:0};
 return materialPathClearance(body,p,end,clearance,query);
 }
export function exteriorPathWitness(body,p,clearance,axis=null,query=kinematicTriangleQuery(body),bounds=new Box3().setFromPoints(body.p)){
 const directions=[new Vector3(0,-1,0)];if(axis?.lengthSq())directions.push(axis,axis.clone().negate());
 const span=bounds.getSize(V()).length()+p.distanceTo(bounds.getCenter(V()))+clearance;
 for(const d of directions){const end=p.clone().addScaledVector(d,span);if(exteriorCorridor(body,p,end,clearance,query).clear)return true;}
 return false;
}
// A cloth point may have no straight exterior ray in a concavity.
// Follow actual connected material edges, verifying every centerline
// segment against the complete fixed skin surface, until an independent
// exterior route is found. This is proof of exterior connectivity, not
// a garment-identity or occupancy approximation.
export function materialExteriorPath(body,surface,index,clearance,orient,query=kinematicTriangleQuery(body),bounds=new Box3().setFromPoints(body.p)){
 if(!surface.faces?.length)return false;
 let adjacent=surface.exteriorAdjacency;
 if(!adjacent||adjacent.faces!==surface.faces){
   const rows=surface.p.map(()=>new Set());for(const f of surface.faces)for(let k=0;k<3;k++){rows[f[k]].add(f[(k+1)%3]);rows[f[(k+1)%3]].add(f[k]);}
   adjacent=surface.exteriorAdjacency={faces:surface.faces,rows};
 }
 const pending=[[index,0]],seen=new Map([[index,0]]);
 while(pending.length){
   pending.sort((a,b)=>b[1]-a[1]);const [i,d]=pending.pop();if(d!==seen.get(i))continue;
   const p=surface.p[i];
   if(i!==index){
     const nearest=signedContactPoint(body,p,orient,clearance,1,query,bounds);
     if(exteriorPathWitness(body,p,0,nearest.axis,query,bounds))return true;
   }
   for(const j of adjacent.rows[i]){
     const q=surface.p[j],length=p.distanceTo(q),next=d+length;
     if(next>=(seen.get(j)??Infinity)||!materialPathClearance(body,p,q,0,query).clear)continue;
     seen.set(j,next);pending.push([j,next]);
   }
 }
 return false;
}
function box(p){return new Box3().setFromPoints(p);}
export function staticMaterialContactRows(surfaces,body,clearance,orient,{collectFaces=false}={}){
 const query=kinematicTriangleQuery(body),rows=[],crossingFaces=[];let intersections=0;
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
       intersections++;if(collectFaces)crossingFaces.push({surface:surface.id,face:face.slice(),body:ids.slice()});
       for(const [candidate,{w,depth}] of candidates.entries()){
         const gradient=new Map();
         for(let i=0;i<3;i++)if(w[i])for(const [k,v] of surface.gradient(surface.used[face[i]],normal)){
           if(!gradient.has(k))gradient.set(k,V());gradient.get(k).addScaledVector(v,w[i]);
         }
         if(gradient.size)rows.push({gradient,depth,bodyNormalTravel:0,key:"static:"+surface.id+":"+face.join(",")+"/"+ids.join(",")+":"+candidate,sources:surface.it?face.filter((_,i)=>w[i]).map(i=>({it:surface.it,i:surface.used[i]})):[]});
       }
   });
 }
 return {intersections,rows,crossingFaces};
}

// A physical coarse panel is a real control metric, with exact direct
// nodal Jacobian. Initial material construction uses actual intersecting
// coarse triangles with the same material-thickness contact law.
export function coarseMaterialSurfaces(meshes){
 let offset=0;return meshes.map(m=>{const first=offset;offset+=m.p.length;return {id:m.id,p:m.p,reference:m.referenceP,material:m.material,faces:m.faces,used:m.p.map((_,i)=>i),gradient:(i,n)=>new Map([[first+i,n.clone()]])};});
}

// A completely embedded material point may have no triangle crossing.
// For samples flagged by the enrolled broad-phase occupancy, verify the
// signed distance to the nearest actual posed triangle before applying
// any correction. Raster clearance alone does not establish penetration.
// The nearest point's normal is interpreted with actual surface winding
// and the same orientation probe as the continuous contact.
export function signedContactPoint(body,q,orient,r,t=1,query=kinematicTriangleQuery(body),extent=null){
 const triangle=new Triangle(),near=V(),normal=V(),margin=new Box3();
 const bounds=extent??new Box3().setFromPoints(body.p),span=bounds.getSize(V()).length()+q.distanceTo(bounds.getCenter(V()));
 let best=Infinity,signed=0,axis=null,closest=null;
 for(;r<=span*2;r*=2){
   margin.min.copy(q).addScalar(-r);margin.max.copy(q).addScalar(r);
   query(margin,ids=>{
     const points=ids.map(i=>t===1?body.p[i]:body.prev[i].clone().lerp(body.p[i],t));
     triangle.set(...points);triangle.closestPointToPoint(q,near);
     const dist=q.distanceToSquared(near);if(dist>=best)return;
     triangle.getNormal(normal);if(!normal.lengthSq())return;
     const n=orient?orient(points,normal.clone()):normal.clone();
     best=dist;signed=q.clone().sub(near).dot(n);axis=n;closest=near.clone();
   });
   if(best<=r*r)break;
 }
 return {signed,axis,closest,distanceM:Math.sqrt(best)};
}
export function signedMaterialContactRows(surfaces,body,clearance,orient,occupancy,{verifyExterior=false,previousExterior=false}={}){
 const query=kinematicTriangleQuery(body),bounds=new Box3().setFromPoints(body.p),rows=[];
 let checked=0,inside=0,maxInsideM=0,uncertain=0,exteriorVerified=0,exteriorClearance=0,continuityVerified=0,materialPathVerified=0;const disputed=[];
 for(const surface of surfaces)for(let i=0;i<surface.p.length;i++){
   const q=surface.p[i],candidate=occupancy(q);if(!(candidate>0))continue;checked++;
   const {signed,axis,closest,distanceM}=signedContactPoint(body,q,orient,Math.max(clearance,candidate*2),1,query,bounds);
   if(!axis){uncertain++;continue;}
   if(signed>=0)continue;
   if(verifyExterior&&exteriorPathWitness(body,q,clearance,axis,query,bounds)){exteriorVerified++;continue;}
   // A physically clear centerline path may still be closer than the
   // material radius. This is an exterior unilateral thickness contact,
   // not penetration into an open/mirrored body surface. Keep the real
   // clearance force, oriented by the exact closest feature.
   let continuousOutside=false;
   if(previousExterior&&surface.prev?.[i]&&closest){
     const prior=surface.prev[i],old=signedContactPoint(body,prior,orient,Math.max(clearance,candidate*2),1,query,bounds);
     // The prior point must itself have an independently verified path
     // to exterior. Then a continuous centerline path through the fixed
     // actual body triangles cannot change its solid-side membership.
     continuousOutside=exteriorPathWitness(body,prior,0,old.axis,query,bounds)&&materialPathClearance(body,prior,q,0,query).clear;
     if(continuousOutside)continuityVerified++;
   }
   const directOutside=verifyExterior&&closest&&exteriorPathWitness(body,q,0,axis,query,bounds);
   let connectedOutside=false;
   if(verifyExterior&&closest&&!continuousOutside&&!directOutside&&materialExteriorPath(body,surface,i,clearance,orient,query,bounds)){connectedOutside=true;materialPathVerified++;}
   if(verifyExterior&&closest&&(continuousOutside||directOutside||connectedOutside)){
     exteriorVerified++;
     if(distanceM<clearance){
       const outward=q.clone().sub(closest).normalize();if(!outward.lengthSq()){uncertain++;continue;}
       const gradient=surface.gradient(surface.used[i],outward);exteriorClearance++;
       if(gradient.size)rows.push({gradient,depth:clearance-distanceM,bodyNormalTravel:0,key:"exterior-clearance:"+surface.id+":"+surface.used[i],sources:surface.it?[{it:surface.it,i:surface.used[i]}]:[]});
     }
     continue;
   }
   inside++;maxInsideM=Math.max(maxInsideM,-signed);if(verifyExterior)disputed.push({surface:surface.id,i:surface.used[i],signedM:signed,nearestM:distanceM,priorMotionM:surface.prev?.[i]?.distanceTo(q)??null});
   const gradient=surface.gradient(surface.used[i],axis);
   if(gradient.size)rows.push({gradient,depth:clearance-signed,bodyNormalTravel:0,key:"inside:"+surface.id+":"+surface.used[i],sources:surface.it?[{it:surface.it,i:surface.used[i]}]:[]});
 }
 return {rows,inside,checked,maxInsideM,uncertain,exteriorVerified,exteriorClearance,continuityVerified,materialPathVerified,disputed};
}

// Independent actual geometric triangle crossing audit. A positive
// thickness proximity is not by itself evidence that material crosses
// its own centre surface. Distinct sewn layers are tested as geometry;
// only actual shared endpoints are not counted as a crossing.
export function staticSelfIntersections(surfaces,{witnesses=false}={}){
 const queries=surfaces.map(s=>kinematicTriangleQuery(s)),indices=surfaces.map(s=>new Map(s.faces.map((f,i)=>[f,i])));
 const groups={},result={proper:0,boundary:0,coplanar:0,pairs:0,groups,rows:[],ambiguous:0,properPairs:[]};
 const cross2=(a,b,c)=>(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
 function coplanarOverlap(a,b){
   const n=edge(a[1],a[0]).cross(edge(a[2],a[0])),length=n.length();if(!length)return false;n.divideScalar(length);
   const span=Math.max(...a.flatMap(p=>b.map(q=>p.distanceTo(q))));
   if(b.some(q=>Math.abs(edge(q,a[0]).dot(n))>64*Number.EPSILON*span))return false;
   const axis=[Math.abs(n.x),Math.abs(n.y),Math.abs(n.z)].indexOf(Math.max(Math.abs(n.x),Math.abs(n.y),Math.abs(n.z)));
   const project=p=>[p.getComponent((axis+1)%3),p.getComponent((axis+2)%3)];
   let poly=a.map(project),clip=b.map(project),orientation=Math.sign(cross2(...clip));if(!orientation)return false;
   for(let i=0;i<3&&poly.length;i++){
     const x=clip[i],y=clip[(i+1)%3],next=[];
     for(let j=0;j<poly.length;j++){
       const p=poly[j],q=poly[(j+1)%poly.length],u=cross2(x,y,p)*orientation,v=cross2(x,y,q)*orientation;
       if(u>=0)next.push(p);
       if((u>=0)!==(v>=0)){const t=u/(u-v);next.push([p[0]+t*(q[0]-p[0]),p[1]+t*(q[1]-p[1])]);}
     }
     poly=next;
   }
   let area=0;for(let i=0;i<poly.length;i++)area+=cross2(poly[0],poly[i],poly[(i+1)%poly.length]);
   return Math.abs(area)>64*Number.EPSILON*span*span;
 }
 for(let i=0;i<surfaces.length;i++)for(let j=i;j<surfaces.length;j++){
   const a=surfaces[i],b=surfaces[j],query=queries[j],key=a.id+"/"+b.id,group={proper:0,boundary:0,coplanar:0,pairs:0};
   for(const [k,f] of a.faces.entries()){
     const p=f.map(v=>a.p[v]),range=box(p);
     query(range,g=>{
       if(i===j&&indices[j].get(g)<=k)return;
       const q=g.map(v=>b.p[v]);if(!range.intersectsBox(box(q)))return;
       let proper=false,boundary=false;
       for(const [u,v,x,y,F,G] of [[a,b,p,q,f,g],[b,a,q,p,g,f]])for(let t=0;t<3;t++){
         const j=(t+1)%3,hit=segmentTriangle(x[t],x[j],y);if(!hit)continue;
         if(!hit.bary.every(w=>w>1e-8)){boundary=true;continue;}
         proper=true;
         if(!witnesses)continue;
         if(!u.reference||!v.reference||!u.gradient||!v.gradient){result.ambiguous++;continue;}
         const ref=F.map(k=>u.reference[k]),other=G.map(k=>v.reference[k]),refNormal=edge(other[1],other[0]).cross(edge(other[2],other[0])).normalize();
         const rp=ref[t].clone().lerp(ref[j],hit.t),rq=other.reduce((p,v,k)=>p.addScaledVector(v,hit.bary[k]),V()),side=edge(rp,rq).dot(refNormal);
         const span=Math.max(...ref.flatMap(a=>other.map(b=>a.distanceTo(b))));
         if(!refNormal.lengthSq()||Math.abs(side)<=64*Number.EPSILON*span){result.ambiguous++;continue;}
         const normal=edge(y[1],y[0]).cross(edge(y[2],y[0])).normalize().multiplyScalar(Math.sign(side));
         if(!normal.lengthSq()){result.ambiguous++;continue;}
         const d0=edge(x[t],y[0]).dot(normal),d1=edge(x[j],y[0]).dot(normal),inside=d0<d1?t:j;
         const clearance=.5*(u.material.thickness+v.material.thickness),depth=Math.min(clearance,Math.max(0,-Math.min(d0,d1))),where=hit.t+(inside===t?-1:1)*depth/(Math.abs(d0-d1)||1);
         const weights=[0,0,0];weights[t]=1-where;weights[j]=where;
         const gradient=new Map();
         for(const [s,face,w,sign] of [[u,F,weights,1],[v,G,hit.bary,-1]])for(let k=0;k<3;k++)if(w[k])for(const [id,n] of s.gradient(s.used[face[k]],normal)){
           if(!gradient.has(id))gradient.set(id,V());gradient.get(id).addScaledVector(n,w[k]*sign);
         }
         if(gradient.size)result.rows.push({gradient,depth:clearance+depth,bodyNormalTravel:0,key:"self-cross:"+u.id+":"+F.join(",")+"/"+v.id+":"+G.join(",")+":"+t});
       }
       const overlap=!proper&&coplanarOverlap(p,q);
       if(proper||boundary||overlap){group.pairs++;if(proper){group.proper++;result.properPairs.push({a:a.id,b:b.id,f:f.slice(),g:g.slice()});}else if(overlap)group.coplanar++;else group.boundary++;}
     });
   }
   if(group.pairs){groups[key]=group;for(const k of ["proper","boundary","coplanar","pairs"])result[k]+=group[k];}
 }
 return result;
}
