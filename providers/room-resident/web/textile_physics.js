import * as T from 'three';
import {V,edgesOf,area,blend,locate} from './textile_mesh.js';
import {H} from './room_fabric.js';
const cache=new WeakMap();
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
export function constraints(m){
 if(cache.has(m))return cache.get(m);
 const mat=m.material,links=[],nodes=m.p.map(()=>0),neighbors=m.p.map(()=>new Set());
 const fit=m.fit||{},width=(fit.scale??1)*(fit.width??1),length=(fit.scale??1)*(fit.length??1);
 function link(a,b,bend=false){
   const u=(m.uv[a][0]-m.uv[b][0])*width,v=(m.uv[a][1]-m.uv[b][1])*length,d=Math.hypot(u,v);
   if(d<1e-8)return;
   const x=(u/d)**2,z=1-x;
   const k=bend?mat.bend:mat.warp*x*x+mat.weft*z*z+2*mat.shear*x*z;
   links.push([a,b,d,k,bend]);if(!bend){neighbors[a].add(b);neighbors[b].add(a);}
 }
 for(const f of m.faces){const mass=area(m,f)*mat.density/3;for(const i of f)nodes[i]+=mass;}
 const edges=edgesOf(m.faces);
 for(const {a,b,opposite} of edges.values()){
   link(a,b);
   if(opposite.length===2)link(...opposite,true);
 }
 const result={edges,links,neighbors,inv:nodes.map(n=>1/Math.max(1e-10,n))};cache.set(m,result);return result;
}
export function invalidate(m){cache.delete(m);}
function compliance({m,f,w}){
 const {inv}=constraints(m);return f.reduce((s,k,i)=>s+w[i]*w[i]*inv[k],0);
}
function displace({m,f,w},delta,k){
 const {inv}=constraints(m);f.forEach((j,i)=>m.p[j].addScaledVector(delta,k*w[i]*inv[j]));
}
function connect(a,b,goal,strength,slack=0){
 const d=(b?blend(b.m,b.f,b.w):goal.clone()).sub(blend(a.m,a.f,a.w));
 const len=d.length();if(len<=slack)return 0;
 const k=strength*(1-slack/len)/(compliance(a)+(b?compliance(b):0));
 displace(a,d,k);if(b)displace(b,d,-k);
 return len-slack;
}
export function binding(meshes,point){
 const m=meshes.find(m=>m.id===point.id);
 return m&&locate(m,point.uv,point.near&&V(...point.near));
}

// Vertex/face contacts catch layered and folded cloth even with unlike
// tessellations. Keep the previous side of the triangle on a crossing.
function softContacts(meshes){
 const bins=new Map(),pitch=.07,key=(x,y,z)=>x*1048576+y*1024+z;
 const cell=x=>Math.floor(x/pitch);
 for(const m of meshes)for(const f of m.faces){
   const tri=new T.Triangle(...f.map(k=>m.p[k])),box=new T.Box3().setFromPoints([tri.a,tri.b,tri.c]).expandByScalar(m.material.thickness+.006);
   const lo=box.min,hi=box.max,rec={m,f,tri};
   for(let i=cell(lo.x);i<=cell(hi.x);i++)for(let j=cell(lo.y);j<=cell(hi.y);j++)for(let k=cell(lo.z);k<=cell(hi.z);k++){
     const h=key(i,j,k);if(!bins.has(h))bins.set(h,[]);bins.get(h).push(rec);
   }
 }
 const n=V(),q=V(),delta=V(),weights=V(),old=V();
 for(const m of meshes){
   const {neighbors,inv}=constraints(m);
   for(let i=0;i<m.p.length;i++){
     const p=m.p[i],prev=m.prev[i];
     for(const {m:b,f,tri} of bins.get(key(cell(p.x),cell(p.y),cell(p.z)))||[]){
       if(m===b&&f.some(k=>k===i||neighbors[i].has(k)))continue;
       const skin=.0006+.5*(m.material.thickness+b.material.thickness);
       tri.closestPointToPoint(p,q);tri.getNormal(n);
       const h=delta.subVectors(p,q).dot(n);
       if(delta.lengthSq()-h*h>skin*skin||Math.abs(h)>.025||!tri.getBarycoord(q,weights))continue;
       old.copy(b.prev[f[0]]).multiplyScalar(weights.x).addScaledVector(b.prev[f[1]],weights.y).addScaledVector(b.prev[f[2]],weights.z);
       const prior=old.sub(prev).dot(n),side=Math.sign(-prior)||Math.sign(h)||(m.id>b.id?1:-1);
       if(h*side>=skin)continue;
       const other={m:b,f,w:weights.toArray()},k=(skin*side-h)/(inv[i]+compliance(other));
       p.addScaledVector(n,k*inv[i]);displace(other,n,-k);
       m.contacts[b.id]=true;b.contacts[m.id]=true;
     }
   }
 }
}
export function stepCloth(meshes,shapes,seams,handles){
 const delta=V(),before=V(),norm=V(),nearby=new Map(),pinned=[],joins=[];
 for(const m of meshes){
   m.contacts={};m.tension=0;
   const swept=new T.Box3().setFromPoints(m.p);
   for(let i=0;i<m.p.length;i++){
     const p=m.p[i],old=m.prev[i];
     delta.subVectors(p,old).multiplyScalar(1-m.material.damping);
     old.copy(p);p.add(delta);p.y-=9.81*H*H;swept.expandByPoint(p);
   }
   for(const h of handles)if(h.id===m.id)swept.expandByPoint(h.goal);
   swept.expandByScalar(.10);
   nearby.set(m,shapes.filter(o=>!o.bounds||o.bounds.intersectsBox(swept)));
 }
 for(const h of handles){const a=binding(meshes,h);if(a)pinned.push([a,h]);}
 for(const seam of seams){
   const a=binding(meshes,seam.a),b=binding(meshes,seam.b);
   if(a&&b)joins.push([a,b,seam]);
 }
 for(let pass=0;pass<6;pass++){
   for(const m of meshes){
     const {links,inv}=constraints(m);
     for(const [a,b,rest,k,bend] of links){
       const A=m.p[a],B=m.p[b];delta.subVectors(B,A);const d=delta.length();
       if(d<1e-10)continue;
       if(!bend&&pass===5)m.tension=Math.max(m.tension,(d-rest)/rest);
       const t=k*(d-rest)/(d*(inv[a]+inv[b]));
       A.addScaledVector(delta,t*inv[a]);B.addScaledVector(delta,-t*inv[b]);
     }
   }
   for(const [a,h] of pinned)connect(a,null,h.goal,h.strength??.96);
   for(const [a,b,s] of joins)s.strain=connect(a,b,null,s.kind==='clip'?.96:.91,s.slack);
   if(pass===2||pass===5)softContacts(meshes);
   for(const m of meshes)for(let i=0;i<m.p.length;i++){
     const p=m.p[i],old=m.prev[i],mu=m.material.friction;
     for(const o of nearby.get(m)){
       if(o.bounds&&!o.bounds.containsPoint(p)&&!o.bounds.containsPoint(old)&&
        (Math.max(p.x,old.x)<o.bounds.min.x||Math.min(p.x,old.x)>o.bounds.max.x||
         Math.max(p.y,old.y)<o.bounds.min.y||Math.min(p.y,old.y)>o.bounds.max.y||
         Math.max(p.z,old.z)<o.bounds.min.z||Math.min(p.z,old.z)>o.bounds.max.z))continue;
       before.copy(p);if(!o.project(p,old))continue;
       m.contacts[o.id]=true;norm.subVectors(p,before);const h=norm.length();if(h<1e-9)continue;
       norm.multiplyScalar(1/h);delta.subVectors(p,old);delta.addScaledVector(norm,-delta.dot(norm));
       p.addScaledVector(delta,-clamp(mu*h/(delta.length()+1e-10),0,1));
     }
     const floor=m.material.thickness/2;
     if(p.y<floor){p.y=floor;m.contacts.floor=true;p.x+=(old.x-p.x)*mu;p.z+=(old.z-p.z)*mu;}
   }
 }
}
