// An execution checkpoint belongs to one completed renderer transaction.
// Neither an observer pose nor the legacy millimetre display packet can
// restart a solver. The coordinator authenticates the envelope and fences
// writes. The destination is dressed at the supplied boundary, still paused.
import * as T from 'three';
import {constraints} from './textile_physics.js';
import {exportContactOrder,importContactOrder} from './textile_contact.js';

const format='room-physical/1';
const arrays={Float32Array,Float64Array,Int32Array,Int16Array,Int8Array,
  Uint32Array,Uint16Array,Uint8Array,Uint8ClampedArray};
const math={Vector2:T.Vector2,Vector3:T.Vector3,Vector4:T.Vector4,
  Quaternion:T.Quaternion,Matrix3:T.Matrix3,Matrix4:T.Matrix4};
const requireState=(ok,what)=>{if(!ok)throw RangeError('Physical checkpoint mismatch: '+what);};
const fields=(source,keys)=>Object.fromEntries(keys.map(k=>[k,source[k]]));
const finite=x=>{requireState(Number.isFinite(x),'nonfinite value');return x;};
const bytesOf=a=>new Uint8Array(a.buffer,a.byteOffset,a.byteLength);
function littleEndian(bytes,width){
  if(width>1&&new Uint8Array(new Uint16Array([1]).buffer)[0]===0){
    const copy=bytes.slice();
    for(let i=0;i<copy.length;i+=width)copy.subarray(i,i+width).reverse();
    return copy;
  }
  return bytes;
}
// Keep signed zero and undefined. Do not invoke Object3D.toJSON, copy GPU
// resources, or silently drop a new nonportable contact representation.
function encode(x){
  if(x===undefined)return {$room:'undefined'};
  if(typeof x==='number')return Object.is(x,-0)?{$room:'-0'}:finite(x);
  if(x===null||typeof x==='string'||typeof x==='boolean')return x;
  if(ArrayBuffer.isView(x)){
    const type=x.constructor.name;
    requireState(Object.hasOwn(arrays,type),type);
    if(type.startsWith('Float'))requireState(x.every(Number.isFinite),'nonfinite '+type);
    const bytes=littleEndian(bytesOf(x),x.BYTES_PER_ELEMENT);
    let data='';
    for(let i=0;i<bytes.length;i+=8192)data+=String.fromCharCode(...bytes.subarray(i,i+8192));
    return {$room:type,length:x.length,data:btoa(data)};
  }
  if(Array.isArray(x)){
    if(x.length&&x[0]?.isVector3&&x.every(q=>q?.isVector3)){
      const a=new Float64Array(3*x.length);
      for(let i=0;i<x.length;i++)x[i].toArray(a,3*i);
      return {$room:'points',data:encode(a)};
    }
    return x.map(encode);
  }
  if(x instanceof Set)return {$room:'set',data:encode([...x])};
  if(x instanceof Map)return {$room:'map',data:[...x].map(([k,v])=>[encode(k),encode(v)])};
  if(x.isPlane)return {$room:'plane',normal:encode(x.normal),constant:encode(x.constant)};
  for(const type in math)if(x['is'+type])return {$room:type,data:encode(x.toArray())};
  const proto=Object.getPrototypeOf(x);
  requireState((proto===Object.prototype||proto===null)&&!Object.hasOwn(x,'$room'),'unbound '+x.constructor?.name);
  const row=Object.fromEntries(Object.entries(x).map(([k,v])=>[k,encode(v)]));
  return proto===null?{$room:'dict',data:row}:row;
}
function decode(x){
  if(typeof x==='number')return finite(x);
  if(!x||typeof x!=='object')return x;
  if(Array.isArray(x))return x.map(decode);
  const type=x.$room;
  if(type===undefined)return Object.fromEntries(Object.entries(x).map(([k,v])=>[k,decode(v)]));
  if(type==='undefined')return;
  if(type==='-0')return -0;
  if(type==='dict')return Object.assign(Object.create(null),decode(x.data));
  if(type==='set')return new Set(decode(x.data));
  if(type==='map')return new Map(decode(x.data));
  if(type==='plane')return new T.Plane(decode(x.normal),decode(x.constant));
  if(type==='points'){
    const a=decode(x.data);
    requireState(a instanceof Float64Array&&a.length%3===0,'XYZ');
    return Array.from({length:a.length/3},(_,i)=>new T.Vector3().fromArray(a,3*i));
  }
  if(Object.hasOwn(math,type)){
    const row=decode(x.data),obj=new math[type]();
    requireState(row.length===obj.toArray().length&&row.every(Number.isFinite),type);
    return obj.fromArray(row);
  }
  requireState(Object.hasOwn(arrays,type),'array type');
  const C=arrays[type],bytes=Uint8Array.from(atob(x.data),c=>c.charCodeAt(0));
  requireState(bytes.byteLength===x.length*C.BYTES_PER_ELEMENT,'array size');
  const row=new C(littleEndian(bytes,C.BYTES_PER_ELEMENT).buffer);
  if(type.startsWith('Float'))requireState(row.every(Number.isFinite),'nonfinite '+type);
  return row;
}

const dynamic=['p','prev','stepSeconds','refinement','refinementPhase','relaxedStrain',
  'contacts','contactNodes','contactEstimate','tension','rejection','requireClearance',
  'skinCorrection','anchored','fitAxes','worldStart'];
function topology(m){
  // faceCharts has identity-keyed faces. Keep the destination's real
  // references, checking their flat metrics in the same triangle order.
  const layers=new Map();
  const charts=m.faceCharts&&m.faces.map(f=>{
    const {material,panel,uv}=m.faceCharts.get(f);
    if(!layers.has(material))layers.set(material,layers.size);
    return [layers.get(material),panel,uv];
  });
  return {id:m.id,revision:m.revision,material:m.material,fit:m.fit,integration:m.integration,
    faces:m.faces,uv:m.uv,periodU:m.periodU,referenceP:m.referenceP,creases:m.creases,
    charts,layers:[...layers.keys()]};
}
function mesh(m){
  const s=constraints(m);
  return {topology:topology(m),values:fields(m,dynamic),order:exportContactOrder(m),
    inverse:s.inv,outer:s.checkpoints?.outer};
}
function same(a,b){
  if(Object.is(a,b))return true;
  if(!a||!b||typeof a!=='object'||typeof b!=='object')return false;
  if(Array.isArray(a)!==Array.isArray(b))return false;
  const keys=Object.keys(a);
  return keys.length===Object.keys(b).length&&keys.every(k=>Object.hasOwn(b,k)&&same(a[k],b[k]));
}
function installMesh(m,row){
  const {values:v,order,inverse,outer}=row,s=constraints(m),n=m.p.length;
  requireState(same(encode(topology(m)),encode(row.topology)),m.id+' material or topology');
  for(const key of ['p','prev','worldStart']){
    if(key==='worldStart'&&!v[key])continue;
    requireState(v[key].length===n&&v[key].every(q=>q?.isVector3),m.id+' '+key);
  }
  requireState(inverse.length===n&&inverse.every(w=>Number.isFinite(w)&&w>=0),m.id+' mass');
  requireState(!outer||outer.length===6*n+3*m.faces.length,m.id+' sweep');
  requireState(!v.relaxedStrain||v.relaxedStrain.length===3*m.faces.length&&v.relaxedStrain.every(Number.isFinite),m.id+' strain');
  requireState(v.stepSeconds===undefined||v.stepSeconds>0,m.id+' interval');
  for(const list of Object.values(v.contactNodes??{}))
    requireState(list instanceof Set&&[...list].every(i=>Number.isInteger(i)&&i>=0&&i<n),m.id+' contact');
  // Keep mesh, particle, and material owner identities. Link, surface and
  // native reconstruction callbacks close over these specific objects.
  for(let i=0;i<n;i++){m.p[i].copy(v.p[i]);m.prev[i].copy(v.prev[i]);}
  for(const key of dynamic.slice(2))if(v[key]===undefined)delete m[key];else m[key]=v[key];
  s.inv=inverse;
  if(v.relaxedStrain)for(let i=0;i<s.tris.length;i++)for(let j=0;j<3;j++)s.tris[i].q[j]=v.relaxedStrain[i*3+j];
  if(outer)(s.checkpoints??=[]).outer=outer;
  else if(s.checkpoints)delete s.checkpoints.outer;
  importContactOrder(m,constraints,order);
}

function identity(state){
  // World data, the action journal and secrets stay with the coordinator.
  // Lease epoch and physicalEpoch are deliberately separate. Bumping the
  // latter would tell both contact solvers that the owner moved the body.
  const keys=['roomRevision','physicalEpoch','portraitDigest','silk','outfit','outfitPatternVersion',
    'wardrobeFitScales','actionId','action','physicalElapsed','clock','progress','posture','x','z','yaw',
    'distance','objects','fabricHold','fabricOperation','textileOperation','grip','jointOffsets','nativeBodyPose'];
  return JSON.parse(JSON.stringify(fields(state,keys)));
}
function available(room,body){
  requireState(!room.writing&&!body.writing,'in-flight solve');
}
function read({room,body,state,wall=performance.now()/1000}){
  available(room,body);
  const quilt=room.quiltPhysics.checkpoint(mesh);
  const textiles=room.textiles.checkpoint(mesh);
  requireState(quilt.sheet?quilt.seq>=(state.quiltSurface?.seq??0):!state.silk,'quilt boundary');
  requireState(state.textiles?textiles.shop?.epoch===state.textiles.epoch&&textiles.shop.seq>=state.textiles.seq:
    !textiles.shop,'workshop boundary');
  return {wall,quilt,textiles,body:body.checkpoint({mesh,native})};
}
export async function capturePhysical(ctx){
  const data=read(ctx);
  return {format,identity:identity(ctx.state),payload:encode(data)};
}
function apply({room,body,state},data,wall){
  const shift=finite(wall-data.wall);
  body.restoreCheckpoint(data.body,state,{installMesh,installNative},shift);
  room.textiles.restoreCheckpoint(data.textiles,installMesh,shift);
  room.quiltPhysics.restoreCheckpoint(data.quilt,state,installMesh,shift);
}
// Read back actual solver bindings, including the sources of velocity and
// contact history. Exclude destination monotonic times and profile counters.
export function verificationFields({body,quilt,textiles}){
  const native=body.native?.native,articles=body.native?.garments?.textiles?.entries;
  return {pose:body.pose,tissue:native?.buffers,skin:native?.skin,nativeContact:native?.contact,
    posed:native?.posed,material:articles?.map(a=>[a.mesh,a.factors,a.support,a.world]),
    quilt:quilt.sheet?.mesh,grip:quilt.sheet?.grip,viewerGrip:quilt.sheet?.viewerGrip,
    clock:quilt.sheet?[quilt.materialClock.attemptedSteps,quilt.materialClock.acceptedSteps]:null,
    workshop:textiles.shop?.shells??null};
}
export async function restorePhysical(ctx,snapshot){
  available(ctx.room,ctx.body);
  requireState(snapshot?.format===format&&same(snapshot.identity,identity(ctx.state)),'world boundary');
  const data=decode(snapshot.payload);
  requireState(data.quilt.sheet?data.quilt.seq>=(ctx.state.quiltSurface?.seq??0):!ctx.state.silk,'stale quilt');
  const saved=ctx.state.textiles;
  requireState(saved?data.textiles.shop?.epoch===saved.epoch&&data.textiles.shop.seq>=saved.seq:
    !data.textiles.shop,'stale workshop');
  // The coordinator keeps the destination fenced during preparation. There
  // are no awaits during installation or rollback, even on a late bad row.
  const before=decode(encode(read(ctx)));
  const wall=ctx.wall??performance.now()/1000;
  try{
    apply(ctx,data,wall);
    const installed=verificationFields(encode(read(ctx)));
    for(const [key,value] of Object.entries(verificationFields(snapshot.payload)))
      requireState(same(installed[key],value),'readback '+key);
  }
  catch(error){apply(ctx,before,wall);throw error;}
  return {readback:true,sequence:data.quilt.sheet?data.quilt.seq:null,materialClock:data.quilt.sheet?{...data.quilt.materialClock}:null,
    workshop:data.textiles.shop?.seq??null};
}

// The enrolled Mechanics module owns the buffers. Transfer their values,
// never replace an array still held by a solver, renderer or skin binding.
function buffers(owner){
  return Object.fromEntries(Object.entries(owner??{}).filter(([k,v])=>
    ArrayBuffer.isView(v)&&!['links','sites'].includes(k)));
}
function copyBuffers(owner,values){
  for(const [k,value] of Object.entries(values)){
    const current=owner?.[k];
    requireState(ArrayBuffer.isView(current)&&current.constructor===value.constructor&&
      current.length===value.length,'native '+k);
    current.set(value);
  }
}
const contactFields=['clock','reaching','intent','pointer','holds','hitCount','total','reports'];
function handValues(hand){
  // Native probes can contain references to actual bones. Reuse those
  // references in the target rig, transferring only their solved readings.
  const values=obj=>Object.fromEntries(Object.entries(obj).filter(([,v])=>
    v?.isVector3||v?.isQuaternion||['number','boolean','string'].includes(typeof v)));
  return {values:values(hand),probes:hand.probes.map(values)};
}
function installHand(hand,row){
  function put(obj,values){
    for(const [k,value] of Object.entries(values)){
      if(typeof value==='object')obj[k].copy(value);
      else obj[k]=value;
    }
  }
  requireState(hand?.probes.length===row.probes.length,'hand probe count');
  put(hand,row.values);
  row.probes.forEach((v,i)=>put(hand.probes[i],v));
}
function posed(sim){
  const nodes=[];
  sim.root.traverseVisible(o=>{if(o.isMesh)nodes.push(o);});
  return nodes;
}
function native(sim){
  const c=sim.contact15;
  return {buffers:buffers(sim),skin:buffers(sim.fabric),dermis:buffers(sim.dermis),
    scalars:fields(sim,['contact','handFrame','lastReset']),
    layers:sim.list.map(it=>it.o.visible?{id:it.id,freeWorld:it.freeWorld,garmentSupport:it.garmentSupport}:null),
    posed:posed(sim).map(o=>({name:o.name,position:o.geometry.attributes.position?.array,
      normal:o.geometry.attributes.normal?.array})),
    contact:c&&{values:fields(c,contactFields),hands:Object.entries(c.hands??{}).map(([k,h])=>[k,handValues(h)]),
      live:[...(c.live??[])].map(([key,row])=>[key,row.seen])}};
}
function installNative(sim,row){
  copyBuffers(sim,row.buffers);copyBuffers(sim.fabric,row.skin);copyBuffers(sim.dermis,row.dermis);
  for(const k of ['contact','handFrame','lastReset'])sim[k]=row.scalars[k];
  requireState(sim.list.length===row.layers.length,'native layers');
  row.layers.forEach((layer,i)=>{
    const it=sim.list[i];
    if(!layer)return;
    requireState(layer.id===it.id&&it.o.visible,'enrolled item');
    for(const key of ['freeWorld','garmentSupport']){
      if(layer[key]==null)continue;
      if(!it[key])it[key]=layer[key];
      else copyBuffers(it,{[key]:layer[key]});
    }
  });
  const nodes=posed(sim);
  requireState(nodes.length===row.posed.length,'posed mesh count');
  row.posed.forEach((entry,i)=>{
    const o=nodes[i],g=o.geometry;
    requireState(entry.name===o.name,'posed mesh');
    for(const key of ['position','normal']){
      const a=g.attributes[key];
      if(!entry[key])continue;
      copyBuffers(a,{array:entry[key]});
      a.needsUpdate=true;
    }
    g.boundingBox=g.boundingSphere=null;
    if(o.isSkinnedMesh)o.boundingBox=o.boundingSphere=null;
  });
  const c=sim.contact15;
  requireState(!!c===!!row.contact,'contact module');
  if(!c)return;
  for(const key of contactFields)c[key]=row.contact.values[key];
  for(const [k,h] of row.contact.hands)installHand(c.hands[k],h);
  for(const [key,seen] of row.contact.live){
    const binding=c.live.get(key);
    if(binding)binding.seen=seen;
    else if(c.pointer?.hit?.id===key||Object.values(c.holds??{}).some(hit=>hit?.id===key))
      throw RangeError('Missing active garment binding '+key);
  }
}
