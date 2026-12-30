// Stable binary packet for the actual shell constitutive equations. No
// code from a caller, no float32 geometry, no per-sweep host transfer.
import {constraints,boundarySeamAdjacency} from './textile_physics.js';
export const MAGIC=0x32534654,HEADER_BYTES=72,REPLY_BYTES=64;
const append=(chunks,bytes)=>{chunks.push(bytes);return new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);};
const doubles=values=>new Uint8Array((values instanceof Float64Array?values:Float64Array.from(values)).buffer,values instanceof Float64Array?values.byteOffset:0,values.length*8);
function vectors(points){
 const data=new Float64Array(points.length*3);
 for(let i=0;i<points.length;i++)points[i].toArray(data,i*3);
 return new Uint8Array(data.buffer);
}
function indices(rows,width){
 const data=new Uint32Array(rows.length*width);
 for(let i=0;i<rows.length;i++){
   if(rows[i].length!==width)throw Error('Unexpected physical primitive width');
   data.set(rows[i],i*width);
 }
 return new Uint8Array(data.buffer);
}
const words=values=>new Uint8Array(Uint32Array.from(values).buffer);
function concat(chunks){const b=new Uint8Array(chunks.reduce((n,x)=>n+x.length,0));let i=0;for(const x of chunks){b.set(x,i);i+=x.length;}return b;}
export function command(op,{n=0,f=0,h=0,materials=0,incidents=0,passes=0,dt=0,previousDt=dt,gravity=0,drag=0,hingeViscosity=0}={}){
 const b=new Uint8Array(HEADER_BYTES),v=new DataView(b.buffer);
 [MAGIC,op,n,f,h,materials,incidents,passes].forEach((x,i)=>v.setUint32(4*i,x,true));
 [dt,previousDt,gravity,drag,hingeViscosity].forEach((x,i)=>v.setFloat64(32+8*i,x,true));
 return b;
}
export function encodeVariationalShell(m,previousDt){
 const shell=constraints(m);
 if(!shell.simultaneous&&(shell.projected||shell.coupled))throw Error('Unsupported projected shell family');
 const n=m.p.length, f=shell.tris.length,h=shell.bends.length,materials=[],lookup=new Map();
 const ids=shell.tris.map(t=>{if(!lookup.has(t.response)){lookup.set(t.response,materials.length);materials.push(t.response);}return lookup.get(t.response);});
 const incident=Array.from({length:n},()=>[]);
 shell.tris.forEach((t,i)=>t.face.forEach((k,j)=>incident[k].push([0,i,j,0])));
 shell.bends.forEach((t,i)=>(t.nodes??[t.a,t.b,t.c,t.d]).forEach((k,j)=>incident[k].push([1,i,j,0])));
 const offsets=[0];for(const rows of incident)offsets.push(offsets.at(-1)+rows.length);
 const chunks=[command(1,{n,f,h,materials:materials.length,incidents:offsets.at(-1),previousDt,passes:+!shell.simultaneous}),vectors(m.p),vectors(m.prev),doubles(shell.inv),doubles(shell.tris.flatMap(t=>t.q))];
 for(const [i,t] of shell.tris.entries()){
   const v=append(chunks,new Uint8Array(72));[...t.face,ids[i]].forEach((x,k)=>v.setUint32(4*k,x,true));[...t.u,...t.v,t.A].forEach((x,k)=>v.setFloat64(16+8*k,x,true));
 }
 for(const t of shell.bends){
   const v=append(chunks,new Uint8Array(32));(t.nodes??[t.a,t.b,t.c,t.d]).forEach((k,j)=>v.setUint32(4*j,k,true));v.setFloat64(16,t.k,true);v.setFloat64(24,t.rest,true);
 }
 for(const r of materials)chunks.push(doubles([...r.membrane.flat(),...r.compression,...r.hardening,...(r.tensileSoftening??[]).concat([0,0,0]).slice(0,3),r.relaxationFraction,r.relaxationTime||1,r.viscosity]));
 chunks.push(words(offsets),words(incident.flat(2)));
 return concat(chunks);
}
export function stepCommand(m,dt,passes=6,gravity=9.81){const s=constraints(m);return command(2,{dt,passes,gravity,drag:s.r.drag,hingeViscosity:s.r.viscosity});}
export function readDeviceReply(bytes,offset=0,{state=true,payload=null}={}){
 const b=new DataView(bytes.buffer,bytes.byteOffset+offset);
 if(b.getUint32(0,true)!==MAGIC)throw Error('Device receipt identity changed');
 const [status,device,n,f,accepted,tries]=Array.from({length:6},(_,i)=>b.getUint32(4*(i+1),true));
 const [energy,tension,wallMs,deviceMs]=Array.from({length:4},(_,i)=>b.getFloat64(32+i*8,true));
 const result={status,device,n,f,accepted,tries,energy,tension,wallMs,deviceMs,...(device===1?{metalDescents:b.getUint32(28,true)&0x7fffffff,metalFullCandidate:!!(b.getUint32(28,true)&0x80000000)}:{})};
 let end=offset+REPLY_BYTES;
 if(state){
   // A native response owns a new backing buffer. Its immutable views
   // stay live through pending/accepted checkpoint lifetime.
   const take=count=>{
     const source=payload??bytes,at=payload?end-offset-REPLY_BYTES:end;
     if(at+count*8>source.byteLength)throw Error('Truncated device state');
     end+=count*8;
     if(payload&&!((source.byteOffset+at)%8))return new Float64Array(source.buffer,source.byteOffset+at,count);
     const a=new Float64Array(count),v=new DataView(source.buffer,source.byteOffset+at,count*8);
     for(let i=0;i<count;i++)a[i]=v.getFloat64(i*8,true);
     return a;
   };
   result.p=take(n*3);result.prev=take(n*3);result.history=take(f*3);
 }
 if(status||![energy,tension,wallMs,deviceMs].every(Number.isFinite)||state&&[result.p,result.prev,result.history].some(a=>!a.every(Number.isFinite)))throw Error('Device numerical failure');
 return {result,end};
}
export function devicePacket(parts){return concat(parts);}

// Exact physical tree topology, not a GPU-produced approximate candidate
// list. Leaf order is the original persistent CPU contact order; all
// bounds are recomputed from current device-owned endpoints each sweep.
export function encodeSewnContactTree(m,order,workspacePairs=0){
 if(!order?.topology?.faces?.length||!order?.topology?.edges?.length)throw Error('Material contact requires exact source topology');
 const deferred=(order.triangles?0:16)|(order.edges?0:32);
 const initial={...order,triangles:order.triangles??order.topology.faces.map((_,i)=>i),edges:order.edges??order.topology.edges.map((_,i)=>i)};
 const {edges,edgeOrder,tri,tree}=packedTrees(initial),s=constraints(m);
 const extended=!m.faceCharts||!!m.referenceP,flags=+!!m.faceCharts+2*+!!m.referenceP+4*+!!m.uv+8*+(m.revision===0&&!!m.form);
 const rows=[command(extended?281:6,{n:edges.length,f:tri.length/8,h:tree.length/8,materials:workspacePairs,incidents:(extended?flags:0)|deferred,passes:m.revision>0?1:0,dt:s.mat.thickness*.5,gravity:s.r.staticFriction,drag:s.r.kineticFriction}),indices(edges,2),words(edgeOrder),new Uint8Array(tri.buffer),new Uint8Array(tree.buffer)];
 if(extended){if(m.referenceP)rows.push(vectors(m.referenceP));if(m.uv)rows.push(doubles(m.uv.flat()));}
 return concat(rows);
}
function packedTrees(order){
 const edges=order.topology.edges,edgeOrder=new Uint32Array(edges.length);
 order.edges.forEach((id,i)=>edgeOrder[id]=i);
 function nodes(ids,permutation){
   // Write the identical median preorder in one allocation. Internal
   // nodes and unused vertex slots are zero-filled by the typed array.
   const out=new Uint32Array(8*(2*permutation.length-1));
   let next=0;
   function build(start,end,depth){
     const k=8*next++;
     if(end-start===1){
       const row=ids[permutation[start]];
       out.set(row,k);out[k+3]=row.length;out[k+7]=1;
     }else{
       const mid=(start+end)>>1;build(start,mid,depth+1);build(mid,end,depth+1);
     }
     out[k+4]=next;out[k+5]=end-1;out[k+6]=depth;
   }
   build(0,permutation.length,0);return out;
 }
 const tri=nodes(order.topology.faces,order.triangles),tree=nodes(edges,order.edges);
 return {edges,edgeOrder,tri,tree};
}

function encodeRigidScene(shapes){
 const nodes=[],roots=[],planes=[],cells=[],occupancies=[];
 function push(row){
   const i=nodes.length;nodes.push(null);
   const type=row.type==='disk'?1:row.type==='surface'?2:row.type==='compound'?3:row.type==='occupancy'?4:0;
   let start=0,count=0;
   if(type===1){start=planes.length;count=row.planes.length;planes.push(...row.planes);}
   else if(type===2){start=cells.length;count=row.cells.length;cells.push(...row.cells);}
   else if(type===3){start=i+1;count=row.components.length;for(const shape of row.components)push(shape);}
   else if(type===4){start=occupancies.length;occupancies.push(row);}
   const b=row.bounds??row.row.slice(6,12),view=new DataView(new ArrayBuffer(432));
   [type,start,count,nodes.length].forEach((v,k)=>view.setUint32(k*4,v,true));
   b.forEach((v,k)=>view.setFloat64(16+k*8,v,true));
   if(type===0)row.row.forEach((v,k)=>view.setFloat64(64+k*8,v,true));
   if(type===3){row.matrix.forEach((v,k)=>view.setFloat64(176+k*8,v,true));row.inverse.forEach((v,k)=>view.setFloat64(304+k*8,v,true));}
   nodes[i]=new Uint8Array(view.buffer);return i;
 }
 for(const shape of shapes)roots.push(push(shape));
 const grids=[];
 for(const {grid,geometryID,mode} of occupancies){
   const {nx,ny,nz,unit,scale,ox,oy,oz,arms,field}=grid;
   if(!geometryID||![0,1].includes(mode)||field.length!==nx*ny*nz)throw Error("Invalid posed occupancy descriptor");
   grids.push(words([geometryID,mode,nx,ny,nz,arms.length]),doubles([unit,scale,ox,oy,oz]));
   if(!mode)grids.push(field,doubles(arms.flat()));
 }
 return concat([words([nodes.length,roots.length,planes.length,cells.length,occupancies.length]),words(roots),...nodes,doubles(planes.flat()),doubles(cells.flat()),...grids]);
}
// An interval has two independent decisions. Armijo selects each internal
// descent step. Only the caller's work and endpoint transaction can adopt it.
export function intervalCommand(m,links,dt,passes,gravity,layered,boxes=[],capsules=[],skin=null,offsets=null,track=false){
 const s=constraints(m);
 const continuous=!layered&&!links.length&&m.p.every((p,i)=>
   Math.abs(p.y-.5*m.material.thickness)<=Number.EPSILON&&
   Math.abs(m.prev[i].y-.5*m.material.thickness)<=Number.EPSILON);
 const samples=[];
 const incidents=links.reduce((n,{a,b})=>n+(a.samples?.length??0)+(b?.samples?.length??0),0);
 const rigid=boxes.some(b=>b.type&&b.type!=='box');
 const rows=[command(rigid?284:skin?264:capsules.length?261:incidents?260:boxes.length?259:257,{n:links.length,incidents,materials:boxes.length,f:+continuous+2*+track,h:+!!layered,passes,dt,
   gravity,drag:s.r.drag,hingeViscosity:s.r.viscosity})];
 for(const {a,b,h} of links){
   const v=append(rows,new Uint8Array(160));
   for(const [side,point] of [a,b].entries()){
     if(!point)continue;
     const offset=offsets?offsets.get(point.m):point.m===m?0:undefined;
     if(offset===undefined)throw Error('Attachment outside the coupled material chart');
     if(point.samples){
       // Tag 5 selects an ordered range in the sampled material table.
       // f,w remain the CPU address used to resolve the physical grip.
       v.setUint32(32+side*4,5,true);
       v.setUint32(16*side,samples.length,true);
       for(const row of point.samples){
         const sample=append(samples,new Uint8Array(80));
         row.f.forEach((id,k)=>sample.setUint32(k*4,id+offset,true));
         for(const [k,x] of [...row.weights,...row.detail,row.weight].entries())
           sample.setFloat64(24+8*k,x,true);
       }
       v.setUint32(16*side+4,samples.length,true);
       continue;
     }
     if(!point.f.length||point.f.length>4||
        new Set(point.f).size!==point.f.length)throw Error('Requires detailed attachment');
     v.setUint32(32+side*4,point.f.length,true);
     point.f.forEach((id,j)=>{
       const k=side*4+j;v.setUint32(4*k,id+offset,true);v.setFloat64(40+8*k,point.w[j],true);
     });
   }
   if(!b)h.goal.toArray().forEach((x,j)=>v.setFloat64(104+j*8,x,true));
   v.setFloat64(128,h.stiffnessNPerM??(b?850:3000),true);
   v.setFloat64(136,h.slack??0,true);v.setFloat64(144,h.capacityN??Infinity,true);
 }
 for(const sample of samples)rows.push(sample);
 if(rigid)rows.push(words([+(capsules.length>0||!!skin),+!!skin]),encodeRigidScene(boxes));
 else for(const b of boxes){
   if(b.row.length!==14||!b.row.every(Number.isFinite))throw Error('Invalid box descriptor');
   rows.push(doubles(b.row));
 }
 if(capsules.length||skin){
   const groups=new Map();for(const c of capsules)if(!groups.has(c.id))groups.set(c.id,groups.size);
   rows.push(words([capsules.length,groups.size]));
   for(const c of capsules){
     if(c.row.length!==19||!c.row.every(Number.isFinite))throw Error('Invalid capsule descriptor');
     rows.push(doubles(c.row),words([groups.get(c.id),+(c.id>m.id)]));
   }
 }
 if(skin){
   const {body,order,signed,positive,every,mode=0,geometryID}=skin;
   const edges=order.topology.edges.length,tri=2*order.triangles.length-1,edgeNodes=2*edges-1;
   rows.push(words([body.p.length,body.faces.length,edges,tri,edgeNodes,+signed,+positive,+every,mode,geometryID]));
   if(mode===0||mode===1)rows.push(vectors(body.p),vectors(body.prev));
   if(mode===0){
     const {edges,tri,tree}=packedTrees(order);
     rows.push(indices(body.faces,3),indices(edges,2),new Uint8Array(tri.buffer),new Uint8Array(tree.buffer));
   }
 }
 return concat(rows);
}

// Numeric rewind/rebase inside an unchanged constitutive/contact chart.
export function encodeDeviceCheckpoint(m,previousDt){
 const shell=constraints(m);
 return concat([command(262,{n:m.p.length,f:shell.tris.length,previousDt}),
   vectors(m.p),vectors(m.prev),
   doubles(shell.tris.flatMap(t=>t.q))]);
}

export function coupledTopology(meshes,orders,dt){
 const rows=[command(270,{n:meshes.length})];
 for(const [i,m] of meshes.entries()){
   rows.push(encodeVariationalShell(m,m.stepSeconds??dt));
   rows.push(encodeSewnContactTree(m,orders[i],16*(m.p.length+orders[i].topology.edges.length)));
 }
 return concat(rows);
}
export function coupledCheckpoint(meshes,dt){
 return concat([command(272,{n:meshes.length}),...meshes.map(m=>encodeDeviceCheckpoint(m,m.stepSeconds??dt))]);
}
export function coupledInterval(meshes,links,dt,passes,gravity,colliders,skins,track=false){
 const rows=[command(271,{n:meshes.length,dt,passes})],offsets=new Map();
 let next=0;
 for(const [i,m] of meshes.entries()){
   offsets.set(m,next);next+=m.p.length;
   rows.push(intervalCommand(m,[],dt,passes,gravity,true,colliders[i].boxes,colliders[i].capsules,skins[i],null,track));
 }
 rows.push(intervalCommand(meshes[0],links,dt,passes,gravity,true,[],[],null,offsets));
 rows.push(coupledSeamPacket(meshes,links));return concat(rows);
}
export function coupledSeamPacket(meshes,links){
 const adjacency=boundarySeamAdjacency(links),columns=[],seams=[];
 for(const a of meshes)for(const b of meshes){
   const joins=adjacency.get(a)?.get(b)??[];
   columns.push(+(a.id>b.id),joins.length,+!!(a.root&&a.root===b.root)+2*+(a.materialChart===b.materialChart));
   for(const [x,y] of joins)seams.push(x[0],x[1]??0,y[0],y[1]??0,x.length,y.length);
 }
 return concat([words(columns),words(seams)]);
}

// invalidate(dense) replaces the shell whenever its material chart changes.
// Only the topology packet needs the per-face material index vector. The
// two warm modes retain the table and transmit just its checked length.
const fineMaterialCounts=new WeakMap();
export function fineHistoryPacket(index,fine,mode,token=0,base=0,keep=[]){
 if(!fine||!mode)return command(277,{n:index});
 const shell=constraints(fine.dense);
 let count=fineMaterialCounts.get(shell),materials,ids;
 if(mode===1||count===undefined){
   const lookup=new Map();materials=[];
   ids=shell.tris.map(t=>{if(!lookup.has(t.response)){lookup.set(t.response,materials.length);materials.push(t.response);}return lookup.get(t.response);});
   count=materials.length;fineMaterialCounts.set(shell,count);
 }
 const chunks=[command(277,{n:index,h:fine.dense.p.length,f:shell.tris.length,materials:count,incidents:fine.rows.length,passes:mode}),words([token,base,keep.length]),words(keep)];
 if(mode===1||mode===3)chunks.push(doubles(fine.initial));
 if(mode===1){
   for(const r of fine.rows){
     const v=append(chunks,new Uint8Array(64));[...r.f,r.dense].forEach((x,k)=>v.setUint32(4*k,x,true));
     [...r.weights,...r.detail].forEach((x,k)=>v.setFloat64(16+8*k,x,true));
   }
   for(const [i,t] of shell.tris.entries()){
     const v=append(chunks,new Uint8Array(72));[...t.face,ids[i]].forEach((x,k)=>v.setUint32(4*k,x,true));[...t.u,...t.v,t.A].forEach((x,k)=>v.setFloat64(16+8*k,x,true));
   }
   for(const r of materials)chunks.push(doubles([r.relaxationFraction,r.relaxationTime||1]),words([+!!r.tensileSoftening,0]));
 }
 return concat(chunks);
}
