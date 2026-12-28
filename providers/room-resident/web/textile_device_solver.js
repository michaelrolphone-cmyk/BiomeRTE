// Stable binary packet for the actual shell constitutive equations. No
// code from a caller, no float32 geometry, no per-sweep host transfer.
import {constraints} from './textile_physics.js';
export const MAGIC=0x32534654,HEADER_BYTES=72,REPLY_BYTES=64;
const append=(chunks,bytes)=>{chunks.push(bytes);return new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);};
const doubles=values=>new Uint8Array(Float64Array.from(values).buffer);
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
 if(!shell.simultaneous)throw Error('Native variational qualification requires actual variational constitutive path');
 const n=m.p.length, f=shell.tris.length,h=shell.bends.length,materials=[],lookup=new Map();
 const ids=shell.tris.map(t=>{if(!lookup.has(t.response)){lookup.set(t.response,materials.length);materials.push(t.response);}return lookup.get(t.response);});
 const incident=Array.from({length:n},()=>[]);
 shell.tris.forEach((t,i)=>t.face.forEach((k,j)=>incident[k].push([0,i,j,0])));
 shell.bends.forEach((t,i)=>t.nodes.forEach((k,j)=>incident[k].push([1,i,j,0])));
 const offsets=[0];for(const rows of incident)offsets.push(offsets.at(-1)+rows.length);
 const chunks=[command(1,{n,f,h,materials:materials.length,incidents:offsets.at(-1),previousDt}),doubles(m.p.flatMap(v=>v.toArray())),doubles(m.prev.flatMap(v=>v.toArray())),doubles(shell.inv),doubles(shell.tris.flatMap(t=>t.q))];
 for(const [i,t] of shell.tris.entries()){
   const v=append(chunks,new Uint8Array(72));[...t.face,ids[i]].forEach((x,k)=>v.setUint32(4*k,x,true));[...t.u,...t.v,t.A].forEach((x,k)=>v.setFloat64(16+8*k,x,true));
 }
 for(const t of shell.bends){
   const v=append(chunks,new Uint8Array(32));t.nodes.forEach((k,j)=>v.setUint32(4*j,k,true));v.setFloat64(16,t.k,true);v.setFloat64(24,t.rest,true);
 }
 for(const r of materials)chunks.push(doubles([...r.membrane.flat(),...r.compression,...r.hardening,...(r.tensileSoftening??[]).concat([0,0,0]).slice(0,3),r.relaxationFraction,r.relaxationTime||1,r.viscosity]));
 chunks.push(words(offsets),words(incident.flat(2)));
 return concat(chunks);
}
export function stepCommand(m,dt,passes=6,gravity=9.81){const s=constraints(m);return command(2,{dt,passes,gravity,drag:s.r.drag,hingeViscosity:s.r.viscosity});}
export function readDeviceReply(bytes,offset=0,{state=true}={}){
 const b=new DataView(bytes.buffer,bytes.byteOffset+offset);
 if(b.getUint32(0,true)!==MAGIC)throw Error('Device receipt identity changed');
 const [status,device,n,f,accepted,tries]=Array.from({length:6},(_,i)=>b.getUint32(4*(i+1),true));
 const [energy,tension,wallMs,deviceMs]=Array.from({length:4},(_,i)=>b.getFloat64(32+i*8,true));
 const result={status,device,n,f,accepted,tries,energy,tension,wallMs,deviceMs};
 let end=offset+REPLY_BYTES;
 if(state){
   const take=count=>{const a=new Float64Array(count),v=new DataView(bytes.buffer,bytes.byteOffset+end,count*8);for(let i=0;i<count;i++)a[i]=v.getFloat64(i*8,true);end+=count*8;return a;};
   result.p=take(n*3);result.prev=take(n*3);result.history=take(f*3);
 }
 if(status||![energy,tension,wallMs,deviceMs].every(Number.isFinite)||state&&[result.p,result.prev,result.history].some(a=>!a.every(Number.isFinite)))throw Error('Device numerical failure');
 return {result,end};
}
export function devicePacket(parts){return concat(parts);}
