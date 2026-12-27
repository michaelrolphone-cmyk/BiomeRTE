// Exact affine material refinement. A selected edge is split on every
// incident triangle, never only on the intersecting face. Geometry
// placement at new material addresses belongs to the caller; reference
// points, UV, source barycentric lineage and attachments remain exact.
function edgeKey(a,b){return Math.min(a,b)+":"+Math.max(a,b);}
function delta(x,a,period){const d=x-a;return period?d-period*Math.round(d/period):d;}
export function refineMaterialChart({faces,uv,reference,positions,periodU=0},edges,place){
 if(reference.length!==positions.length||uv.length!==reference.length)throw RangeError('Inconsistent material arrays');
 const selected=new Map(),nextRef=reference.map(p=>p.clone()),nextPos=positions.map(p=>p.clone()),nextUV=uv.map(p=>p.slice()),current=faces.map((f,i)=>({f:f.slice(),parent:i,weights:[[1,0,0],[0,1,0],[0,0,1]]})),newSites=[];
 for(let [a,b,t=.5] of edges){
   if(a>b){[a,b]=[b,a];t=1-t;}
   if(!(t>0&&t<1))throw RangeError('Invalid material split fraction');
   const key=edgeKey(a,b),row=selected.get(key)??{a,b,ts:new Set()};row.ts.add(t);selected.set(key,row);
 }
 const interpolate=(a,b,t)=>a.map((v,i)=>v+(b[i]-v)*t);
 for(const [key,{a,b,ts}] of selected){
   let prev=a,prior=0;
   for(const t of [...ts].sort((a,b)=>a-b)){
   const local=(t-prior)/(1-prior);
   if(a===b||!reference[a]||!reference[b])throw RangeError('Invalid material edge');
   const incident=current.filter(row=>row.f.includes(prev)&&row.f.includes(b));
   if(!incident.length||incident.length>2)throw RangeError('Non-manifold or missing material edge '+key);
   const i=nextRef.length,ref=reference[a].clone().lerp(reference[b],t);
   const at=[uv[a][0]+delta(uv[b][0],uv[a][0],periodU)*t,uv[a][1]+(uv[b][1]-uv[a][1])*t];
   const posed=positions[a].clone().lerp(positions[b],t);
   const x=place?.({edge:[a,b],t,reference:ref.clone(),uv:at.slice(),position:posed.clone(),parents:incident.map(r=>r.parent)})??posed;
   if(!x.toArray().every(Number.isFinite))throw RangeError('Non-finite refined material placement');
   nextRef.push(ref);nextPos.push(x.clone());nextUV.push(at);newSites.push({i,edge:[a,b],t,parents:incident.map(r=>r.parent)});
   for(const row of incident){
     const j=row.f.findIndex((v,k)=>(v===prev&&row.f[(k+1)%3]===b)||(v===b&&row.f[(k+1)%3]===prev));
     if(j<0)throw RangeError('Invalid oriented material edge');
     const u=row.f[j],v=row.f[(j+1)%3],w=row.f[(j+2)%3],A=row.weights[j],B=row.weights[(j+1)%3],C=row.weights[(j+2)%3],M=interpolate(A,B,u===prev?local:1-local);
     const p=current.indexOf(row);current.splice(p,1,{f:[u,i,w],parent:row.parent,weights:[A,M,C]},{f:[i,v,w],parent:row.parent,weights:[M,B,C]});
   }
   prev=i;prior=t;
   }
 }
 const byParent=new Map();for(const row of current){const list=byParent.get(row.parent)??[];list.push(row);byParent.set(row.parent,list);}
 // A parent triangle's material point can now attach to its actual child
 // with affine weights, even after multiple adjacent edge subdivisions.
 function rebind(parent,w){
   if(w.length!==3||w.some(x=>!Number.isFinite(x))||Math.abs(w.reduce((a,b)=>a+b)-1)>32*Number.EPSILON)throw RangeError('Invalid material address');
   for(const row of byParent.get(parent)??[]){
     const [a,b,c]=row.weights,x=b[0]-a[0],y=b[1]-a[1],u=c[0]-a[0],v=c[1]-a[1],det=x*v-y*u;
     if(!det)continue;
     const X=w[0]-a[0],Y=w[1]-a[1],s=(X*v-Y*u)/det,t=(x*Y-y*X)/det,r=1-s-t,eps=32*Number.EPSILON*Math.max(1,Math.abs(r),Math.abs(s),Math.abs(t));
     if(Math.min(r,s,t)>=-eps)return {f:row.f.slice(),w:[r,s,t]};
   }
   throw RangeError('Unbound material address');
 }
 return {faces:current.map(r=>r.f),uv:nextUV,reference:nextRef,positions:nextPos,periodU,newSites,parents:current.map(r=>r.parent),rebind};
}
