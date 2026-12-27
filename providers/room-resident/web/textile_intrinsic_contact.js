// Material path evidence, independent of the posed 3D distance. A local
// neighborhood connected through actual material or a true sewn boundary
// is not a distinct fabric layer. Shortest edge-walk is a conservative
// upper bound on intrinsic surface distance; no proximity-only exclusions.
import {Vector3} from 'three';
const V=()=>new Vector3();
export function intrinsicContactGraph(meshes,seams){
 const adj=[],offsets=new Map(),byId=new Map(meshes.map(m=>[m.id,m]));
 function node(){adj.push(new Map());return adj.length-1;}
 function link(a,b,d){if(!Number.isFinite(d)||d<0)throw RangeError('Invalid intrinsic material distance');const x=adj[a].get(b);if(x==null||d<x){adj[a].set(b,d);adj[b].set(a,d);}}
 for(const m of meshes){offsets.set(m,adj.length);for(const p of m.referenceP)node();}
 for(const m of meshes){const k=offsets.get(m);for(const f of m.faces)for(let j=0;j<3;j++){const a=f[j],b=f[(j+1)%3];link(k+a,k+b,m.referenceP[a].distanceTo(m.referenceP[b]));}}
 function address(m,ids,weights){
   const sum=weights.reduce((s,v)=>s+Math.abs(v),0);if(!(sum>0))return null;
   const p=ids.reduce((v,i,j)=>v.addScaledVector(m.referenceP[i],Math.abs(weights[j])/sum),V());
   return ids.map(i=>[offsets.get(m)+i,p.distanceTo(m.referenceP[i])]);
 }
 function sewnPoint(point){
   const m=byId.get(point.id),b=point.binding;if(!m||!b)return null;
   const used=b.f.map((i,j)=>[i,b.w[j]]).filter(([,w])=>w>0);
   if(used.length===1)return offsets.get(m)+used[0][0];
   const links=address(m,used.map(x=>x[0]),used.map(x=>x[1])),i=node();for(const [j,d] of links)link(i,j,d);return i;
 }
 for(const seam of seams)if(seam.boundaryJoin&&seam.slack===0){const a=sewnPoint(seam.a),b=sewnPoint(seam.b);if(a!=null&&b!=null)link(a,b,0);}
 function distance(a,idsA,weightsA,b,idsB,weightsB,bound){
   if(!offsets.has(a)||!offsets.has(b))return Infinity;
   const s=address(a,idsA,weightsA),t=new Map(address(b,idsB,weightsB));if(!s||!t.size)return Infinity;
   const pending=s.filter(([,d])=>d<=bound),best=new Map(pending);let answer=Infinity;
   while(pending.length){pending.sort((a,b)=>b[1]-a[1]);const [i,d]=pending.pop();if(d!==best.get(i)||d>bound||d>=answer)continue;
     if(t.has(i))answer=Math.min(answer,d+t.get(i));
     for(const [j,w] of adj[i]){const q=d+w;if(q<=bound&&q<answer&&q<(best.get(j)??Infinity)){best.set(j,q);pending.push([j,q]);}}
   }
   return answer<=bound?answer:Infinity;
 }
 return {distance,witness(h,bound){return distance(h.a,h.aIds,h.weights.slice(0,h.aIds.length),h.b,h.bIds,h.weights.slice(h.aIds.length),bound);}};
}
export function intrinsicContactAudit(meshes,seams,witnesses){
 const graph=intrinsicContactGraph(meshes,seams),groups={};let local=0,nonlocal=0;
 for(const h of witnesses){if(!(h.depth>0))continue;
   const bound=(h.a.material.thickness+h.b.material.thickness)*.5,d=graph.witness(h,bound),k=[h.a.id,h.b.id].sort().join('/'),row=groups[k]??={local:0,nonlocal:0,maxDepthM:0,minIntrinsicM:Infinity};
   row.maxDepthM=Math.max(row.maxDepthM,h.depth);row.minIntrinsicM=Math.min(row.minIntrinsicM,d);
   if(Number.isFinite(d)){row.local++;local++;}else {row.nonlocal++;nonlocal++;}
 }
 return {local,nonlocal,groups};
}
