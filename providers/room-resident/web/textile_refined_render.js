// Real material attributes at a conforming source refinement. Source
// identities and native arrays remain untouched; unreferenced display
// slots can be reused, or only the live display buffers can expand.
import {BufferAttribute} from 'three';
export function installRefinedRenderAttributes(geometry,rows,count){
 if(!rows?.length)return ()=>{};
 const original=new Map(),seen=new Set(),expanded=new Map();
 for(const [name,attribute] of Object.entries(geometry.attributes)){
   if(seen.has(attribute))continue;seen.add(attribute);
   if(attribute.count<count){
     const data=new attribute.array.constructor(count*attribute.itemSize);data.set(attribute.array);
     const copy=new BufferAttribute(data,attribute.itemSize,attribute.normalized);copy.setUsage(attribute.usage);
     for(const [alias,a] of Object.entries(geometry.attributes))if(a===attribute){geometry.setAttribute(alias,copy);expanded.set(alias,attribute);}
   }
 }
 seen.clear();
 for(const [name,a] of Object.entries(geometry.attributes)){
   if(seen.has(a)||name==='position'||name==='normal'||name==='skinIndex'||name==='skinWeight')continue;seen.add(a);
   const restore=[];
   for(const {i,edge:[u,v],t=.5} of rows)for(let j=0;j<a.itemSize;j++){
     const k=i*a.itemSize+j;restore.push([k,a.array[k]]);a.array[k]=a.array[u*a.itemSize+j]*(1-t)+a.array[v*a.itemSize+j]*t;
   }
   original.set(a,restore);a.needsUpdate=true;
 }
 // Respect the native vertex influence representation when the
 // authored display is skinned; preserve all available actual weights.
 const joints=geometry.attributes.skinIndex,weights=geometry.attributes.skinWeight;
 if(joints&&weights){
   const savedJ=[],savedW=[];
   for(const {i,edge,t=.5} of rows){
     const values=new Map();
     for(const [j,w] of [[edge[0],1-t],[edge[1],t]])for(let k=0;k<weights.itemSize;k++){
       const bone=joints.array[j*joints.itemSize+k],weight=weights.array[j*weights.itemSize+k]*w;values.set(bone,(values.get(bone)??0)+weight);
     }
     const retained=[...values].sort((a,b)=>b[1]-a[1]).slice(0,weights.itemSize),sum=retained.reduce((s,v)=>s+v[1],0);
     for(let k=0;k<weights.itemSize;k++){const j=i*joints.itemSize+k,w=i*weights.itemSize+k;savedJ.push([j,joints.array[j]]);savedW.push([w,weights.array[w]]);joints.array[j]=retained[k]?.[0]??0;weights.array[w]=sum?(retained[k]?.[1]??0)/sum:0;}
   }
   original.set(joints,savedJ);original.set(weights,savedW);joints.needsUpdate=weights.needsUpdate=true;
 }
 return ()=>{
   for(const [a,rows] of original){for(const [i,v] of rows)a.array[i]=v;a.needsUpdate=true;}
   for(const [name,a] of expanded)geometry.setAttribute(name,a);
 };
}
