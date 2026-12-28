// Exact reduction of matched sewn boundary degrees of freedom for
// initial construction only. This is a shared material manifold,
// not a body pin or a change to the subsequent elastic dynamics.
import {Vector3} from 'three';
export function assemblyManifold(shells,links,metric,rows){
 const offsets=new Map(),nodes=[];for(const s of shells){offsets.set(s.m,nodes.length);nodes.push(...s.m.p);}
 const parent=Int32Array.from(nodes,(_,i)=>i),root=i=>{while(parent[i]!==i){parent[i]=parent[parent[i]];i=parent[i];}return i;};
 function single(p){
   if(!p||!offsets.has(p.m))return null;
   const items=p.f.map((i,j)=>[i,p.w[j]]).filter(([,w])=>w!==0);
   if(items.length!==1||items[0][1]!==1)return null;
   const i=items[0][0];
   if(p.samples?.some(row=>row.detail.some(x=>x!==0)||row.f.some((j,k)=>row.weights[k]!==0&&j!==i)))return null;
   return offsets.get(p.m)+i;
 }
 let joins=0;
 for(const {a,b,h} of links)if(h.boundaryJoin&&h.slack===0){
   const i=single(a),j=single(b);if(i==null||j==null||!nodes[i].equals(nodes[j]))continue;
   const u=root(i),v=root(j);if(u!==v){parent[v]=u;joins++;}
 }
 if(!joins)return {metric,rows,expand:x=>x,joins};
 const compact=new Map(),map=nodes.map((_,i)=>{const u=root(i);if(!compact.has(u))compact.set(u,compact.size);return compact.get(u);});
 const index=i=>3*map[Math.floor(i/3)]+i%3,n=3*compact.size,mass=new Float64Array(n),gradient=new Float64Array(n),diag=new Float64Array(n),terms=[];
 for(let i=0;i<metric.mass.length;i++){const j=index(i);mass[j]+=metric.mass[i];gradient[j]+=metric.gradient[i];}
 for(let i=0;i<n;i++){diag[i]=mass[i];if(!Number.isFinite(mass[i]))gradient[i]=0;}
 // Exact congruence transform P^T K P. Combine all coefficients
 // sharing a reduced coordinate, including opposite seam gradients.
 for(const term of metric.terms){
   const coeff=new Map();for(let j=0;j<term.idx.length;j++){
     const i=index(term.idx[j]);if(!Number.isFinite(mass[i]))continue;
     const g=coeff.get(i)??Array(term.G[j].length).fill(0);for(let k=0;k<g.length;k++)g[k]+=term.G[j][k];coeff.set(i,g);
   }
   const idx=[...coeff.keys()],G=idx.map(i=>coeff.get(i));
   for(const [j,i] of idx.entries())for(let u=0;u<G[j].length;u++)for(let v=0;v<G[j].length;v++)diag[i]+=G[j][u]*term.tangent[u][v]*G[j][v];
   if(idx.length)terms.push({...term,idx,G});
 }
 const reducedRows=rows.map(row=>{
   const gradient=new Map();for(const [i,v] of row.gradient){const k=map[i];if(!gradient.has(k))gradient.set(k,new Vector3());gradient.get(k).add(v);}
   return {...row,gradient,originalRow:row};
 });
 return {metric:{mass,diag,gradient,terms},rows:reducedRows,joins,map,expand:x=>Float64Array.from({length:nodes.length*3},(_,i)=>x[index(i)])};
}
