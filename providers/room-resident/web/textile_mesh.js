// Triangles carry reference coordinates in metres. A seam or a held point is
// located in those coordinates, so it can be rebound after a local subdivision.
import * as T from 'three';
export const V=(...a)=>new T.Vector3(...a);
export const edge=(a,b)=>a<b?a+':'+b:b+':'+a;
const eps=1e-8, cross=(a,b,c)=>(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
// On a shaped article the print chart is for addressing and texturing.
// Integrate area in the authored reference surface, never in a posed mesh.
const ab=V(),ac=V();
export function area(m,f){
 if(m.faceCharts)return Math.abs(cross(...m.faceCharts.get(f).uv))/2;
 if(!m.referenceP)return Math.abs(cross(...f.map(i=>m.uv[i])))/2;
 const p=m.referenceP,a=p[f[0]];
 return .5*ab.subVectors(p[f[1]],a).cross(ac.subVectors(p[f[2]],a)).length();
}
export const mass=m=>m.faceCharts?m.faces.reduce((sum,f)=>sum+area(m,f)*m.faceCharts.get(f).material.density,0):m.faces.reduce((sum,f)=>sum+area(m,f),0)*m.material.density;
export function weights(m,f,q){
 const [a,b,c]=m.faceCharts?.get(f)?.uv??f.map(i=>m.uv[i]),d=cross(a,b,c);
 if(Math.abs(d)<1e-15)return null;
 const w=[cross(q,b,c)/d,cross(a,q,c)/d,cross(a,b,q)/d];
 return Math.min(...w)>=-eps?w:null;
}
export function blend(m,f,w,key='p'){
 const v=V();f.forEach((i,j)=>v.addScaledVector(m[key][i],w[j]));return v;
}
export function locate(m,q,near){
 let best,dist=Infinity;
 for(const f of m.faces){
   const w=weights(m,f,q);if(!w)continue;
   const p=blend(m,f,w),d=near?p.distanceToSquared(near):0;
   if(d<dist){best={m,f,w,p};dist=d;if(!near)break;}
 }
 return best;
}
export function edgesOf(faces){
 const edges=new Map();
 for(const f of faces)for(let i=0;i<3;i++){
   const a=f[i],b=f[(i+1)%3],id=edge(a,b);
   if(!edges.has(id))edges.set(id,{a,b,faces:[],opposite:[]});
   const e=edges.get(id);e.faces.push(f);e.opposite.push(f[(i+2)%3]);
 }
 return edges;
}
export function panel({id,width,length,material,center,form='panel',angle=0,pitch=.055}){
 const nx=Math.max(2,Math.ceil(width/pitch)),ny=Math.max(2,Math.ceil(length/pitch));
 const uv=[],p=[],faces=[];
 for(let j=0;j<=ny;j++)for(let i=0;i<=nx;i++){
   const x=i*width/nx,z=j*length/ny,k=p.length;uv.push([x,z]);
   const v=V(x-width/2,0,z-length/2);
   if(form==='roll'){
     const r=.04,theta=z/r,R=r+theta*(material.thickness+.002)/(2*Math.PI);
     v.set(x-width/2,R*Math.cos(theta)+R,R*Math.sin(theta));
   }
   if(angle)v.applyAxisAngle(V(0,1,0),angle);
   p.push(v.add(V(...center)));
   if(i&&j)faces.push([k-nx-2,k-1,k],[k-nx-2,k,k-nx-1]);
 }
 return {id,root:id,parent:null,material,width,length,form,uv,p,prev:p.map(v=>v.clone()),faces,revision:0};
}
export const pack=m=>({...m,p:m.p.map(v=>v.toArray()),prev:m.prev.map(v=>v.toArray()),
 ...(m.referenceP&&{referenceP:m.referenceP.map(v=>v.toArray())})});
export const unpack=m=>({...m,p:m.p.map(a=>V(...a)),prev:m.prev.map(a=>V(...a)),
 ...(m.referenceP&&{referenceP:m.referenceP.map(a=>V(...a))})});

// Clip the intersection of a deformed triangle and the blade plane against
// both the closing interval along the blades and their finite throat depth.
function intersect(p,f,start,axis,normal,up,length,depth){
 const rel=f.map(i=>p[i].clone().sub(start)),d=rel.map(v=>v.dot(normal));
 if(d.every(x=>Math.abs(x)<eps))return;
 const ends=[];
 for(let i=0;i<3;i++){
   const j=(i+1)%3;
   if(Math.abs(d[i])<eps)ends.push(rel[i]);
   else if(Math.abs(d[j])>=eps&&d[i]*d[j]<0)ends.push(rel[i].clone().lerp(rel[j],d[i]/(d[i]-d[j])));
 }
 if(ends.length!==2)return;
 let lo=0,hi=1;
 for(const [dir,min,max] of [[axis,0,length],[up,-depth,depth]]){
   const a=ends[0].dot(dir),b=ends[1].dot(dir)-a;
   if(Math.abs(b)<eps){if(a<min-eps||a>max+eps)return;continue;}
   const s=(min-a)/b,t=(max-a)/b;
   lo=Math.max(lo,Math.min(s,t));hi=Math.min(hi,Math.max(s,t));
 }
 if(hi-lo<eps)return;
 const tri=new T.Triangle(...f.map(i=>p[i]));
 const segment=[lo,hi].map(t=>tri.getBarycoord(ends[0].clone().lerp(ends[1],t).add(start),V())?.toArray());
 if(segment.every(Boolean))return segment;
}

// Improve conditioning on the *same source triangle* only. A new
// endpoint near a previous crack tip can lie almost on the first
// diagonal chosen by incremental subdivision. Flip an unconstrained
// diagonal only if both new faces keep their winding and the worst
// longest-edge / altitude ratio strictly decreases. No movement,
// simplification or transfer across a history or velocity boundary.
function condition(m,faces,breaks){
 if(faces.length<2)return;
 const longestSquared=f=>{
   let longest=0;
   for(let j=0;j<3;j++){
     const a=m.uv[f[j]],b=m.uv[f[(j+1)%3]];
     longest=Math.max(longest,(a[0]-b[0])**2+(a[1]-b[1])**2);
   }
   return longest;
 };
 // Revisit diagonals only when the split actually left a triangle
 // narrower than the material resolution of the blade. Preserve normal
 // tessellation and all pre-existing edges.
 if(!faces.some(f=>2*area(m,f)<m.material.thickness*Math.sqrt(longestSquared(f))))return;
 const quality=f=>longestSquared(f)/(2*area(m,f));
 for(;;){
   let changed=false;
   for(const [key,e] of edgesOf(faces)){
     if(e.faces.length!==2||breaks.has(key))continue;
     const {a,b,opposite:[c,d],faces:[f,g]}=e;
     const u=[c,d,b],v=[d,c,a];
     const winding=t=>cross(...t.map(i=>m.uv[i]));
     const sign=Math.sign(winding(f));
     if(winding(u)*sign<=2e-14||winding(v)*sign<=2e-14)continue;
     if(Math.max(quality(u),quality(v))>=Math.max(quality(f),quality(g)))continue;
     faces[faces.indexOf(f)]=u;
     faces[faces.indexOf(g)]=v;
     changed=true;break;
   }
   if(!changed)return;
 }
}

// Split only edges and faces pierced by the stroke. Interior endpoints form
// crack tips. An extra midpoint opens even a slit wholly inside one face.
export function cut(mesh,start,end,up,depth,newId){
 const axis=end.clone().sub(start),length=axis.length();if(length<eps)return [mesh];
 axis.normalize();const normal=V().crossVectors(axis,up).normalize();
 if(!normal.lengthSq())return [mesh];
 up=V().crossVectors(normal,axis);
 const m={...mesh,p:mesh.p.slice(),prev:mesh.prev.slice(),uv:mesh.uv.slice()};
 if(mesh.referenceP)m.referenceP=mesh.referenceP.slice();
 const origins=[],faces=[],breaks=new Set(),splits=new Map(),pieces=new Map();
 const edges=edgesOf(mesh.faces);
 // Adjacent blade samples see slightly different deformed positions.
 // Resolving both independently next to a previous crack tip can create
 // nanometre slivers with singular gradients. Localize the blade in the
 // material chart to one thickness, without moving existing particles.
 const resolution=mesh.material.thickness;
 function localize(f,w){
   const uv=f.map(i=>mesh.uv[i]),q=[0,1].map(j=>w.reduce((a,v,i)=>a+v*uv[i][j],0));
   const dist=uv.map(p=>Math.hypot(q[0]-p[0],q[1]-p[1]));
   const min=Math.min(...dist);
   if(min<resolution)return w.map((_,i)=>+(i===dist.indexOf(min)));
   // A hit on a shared edge must use that edge on both adjacent faces.
   if(Math.min(...w)<eps)return w;
   let result=w,best=resolution;
   for(let i=0;i<3;i++){
     const a=uv[i],b=uv[(i+1)%3],x=b[0]-a[0],y=b[1]-a[1];
     const u=((q[0]-a[0])*x+(q[1]-a[1])*y)/(x*x+y*y);
     if(!(u>0&&u<1))continue;
     const d=Math.hypot(q[0]-a[0]-u*x,q[1]-a[1]-u*y);
     if(d<best){
       best=d;result=[0,0,0];result[i]=1-u;result[(i+1)%3]=u;
     }
   }
   return result;
 }
 function insert(f,w){
   const corner=w.findIndex(k=>k>1-eps);if(corner>=0)return f[corner];
   const on=w.findIndex(k=>Math.abs(k)<eps);
   const key=on<0?null:edge(f[(on+1)%3],f[(on+2)%3]);
   const q=[0,1].map(c=>f.reduce((s,i,j)=>s+w[j]*mesh.uv[i][c],0));
   if(key){
     if(!splits.has(key))splits.set(key,[]);
     for(const i of splits.get(key))if(Math.hypot(q[0]-m.uv[i][0],q[1]-m.uv[i][1])<Math.max(eps,resolution))return i;
   }
   const id=m.p.length;
   m.p.push(blend(mesh,f,w));m.prev.push(blend(mesh,f,w,'prev'));m.uv.push(q);
   if(m.referenceP)m.referenceP.push(blend(mesh,f,w,'referenceP'));
   if(key)splits.get(key).push(id);
   return id;
 }
 for(const f of mesh.faces){
   const hit=intersect(mesh.p,f,start,axis,normal,up,length,depth)?.map(w=>localize(f,w));if(!hit)continue;
   const [a,b]=hit.map(w=>insert(f,w));if(a===b)continue;
   const side=hit[0].findIndex((w,i)=>Math.abs(w)<eps&&Math.abs(hit[1][i])<eps);
   if(side>=0&&edges.get(edge(f[(side+1)%3],f[(side+2)%3])).faces.length===1)continue;
   const ids=[a,b];
   if(hit.every(w=>Math.min(...w)>eps))ids.splice(1,0,insert(f,hit[0].map((w,i)=>(w+hit[1][i])/2)));
   pieces.set(f,ids);
   for(let i=1;i<ids.length;i++)breaks.add(edge(ids[i-1],ids[i]));
 }
 if(!breaks.size)return [mesh];
 // Insert a point into all containing triangles, including the opposite
 // side of a split edge. Endpoint order creates the constrained edge.
 for(const [source,f] of mesh.faces.entries()){
   let sub=[f];
   const ids=new Set(pieces.get(f));
   for(let j=0;j<3;j++)for(const k of splits.get(edge(f[j],f[(j+1)%3]))||[])ids.add(k);
   for(const k of ids){
     if(f.includes(k))continue;
     const next=[];
     for(const t of sub){
       const w=weights(m,t,m.uv[k]);
       if(!w||t.includes(k)){next.push(t);continue;}
       for(let i=0;i<3;i++){
         const tr=[t[i],t[(i+1)%3],k];
         if(area(m,tr)>1e-14)next.push(tr);
       }
     }
     sub=next;
   }
   condition(m,sub,breaks);
   faces.push(...sub);
   for(const t of sub)origins.push(source);
 }
 const adj=edgesOf(faces);
 if([...breaks].some(key=>!adj.has(key)))throw Error('Unresolved blade intersection');
 // Connected components of each one-ring split its vertices even when
 // the two lips remain connected around the far tip of a partial cut.
 const parent=new Map(),component=new Map();
 function root(map,x){let k=x;while(map.has(k))k=map.get(k);return k;}
 function join(map,x,y){x=root(map,x);y=root(map,y);if(x!==y)map.set(Math.max(x,y),Math.min(x,y));}
 const index=new Map(faces.map((f,i)=>[f,i]));
 for(const [key,e] of adj){
   if(e.faces.length!==2||breaks.has(key))continue;
   const [a,b]=e.faces.map(f=>index.get(f));join(component,a,b);
   for(const i of [e.a,e.b])join(parent,3*a+faces[a].indexOf(i),3*b+faces[b].indexOf(i));
 }
 const groups=new Map();
 faces.forEach((f,i)=>{
   const id=root(component,i);
   if(!groups.has(id))groups.set(id,{p:[],prev:[],uv:[],faces:[],indices:new Map(),size:0});
   const g=groups.get(id);
   g.faces.push(f.map((k,j)=>{
     const fan=root(parent,3*i+j);
     if(!g.indices.has(fan)){
       g.indices.set(fan,g.p.length);g.uv.push(m.uv[k].slice());
       g.p.push(m.p[k].clone());g.prev.push(m.prev[k].clone());
       if(m.referenceP)(g.referenceP??=[]).push(m.referenceP[k].clone());
     }
     return g.indices.get(fan);
   }));
   for(const field of ['relaxedStrain','inactiveStrain'])if(mesh[field]){
     const j=origins[i]*3;
     (g[field]??=[]).push(...mesh[field].slice(j,j+3));
   }
   g.size+=area(m,f);
 });
 const result=[...groups.values()].sort((a,b)=>b.size-a.size).map(({indices,size,...g},i)=>({
   ...mesh,...g,id:i?newId():mesh.id,parent:i?mesh.id:mesh.parent,revision:mesh.revision+1,form:'panel'
 }));
 if(Math.abs(result.reduce((s,p)=>s+mass(p),0)-mass(mesh))>1e-9)throw Error('Cut would change reference mass');
 return result;
}
