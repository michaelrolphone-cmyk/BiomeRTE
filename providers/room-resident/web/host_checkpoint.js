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
function encode(x,parts=null){
  if(x===undefined)return {$room:'undefined'};
  if(typeof x==='number')return Object.is(x,-0)?{$room:'-0'}:finite(x);
  if(x===null||typeof x==='string'||typeof x==='boolean')return x;
  if(ArrayBuffer.isView(x)){
    const type=x.constructor.name;
    requireState(Object.hasOwn(arrays,type),type);
    if(type.startsWith('Float'))for(let i=0;i<x.length;i++)if(!Number.isFinite(x[i]))throw RangeError('Physical checkpoint mismatch: nonfinite '+type);
    const bytes=littleEndian(bytesOf(x),x.BYTES_PER_ELEMENT);
    if(parts){const part=parts.length;parts.push(bytes);return {$room:type,length:x.length,part};}
    let data='';
    for(let i=0;i<bytes.length;i+=8192)data+=String.fromCharCode(...bytes.subarray(i,i+8192));
    return {$room:type,length:x.length,data:btoa(data)};
  }
  if(Array.isArray(x)){
    // Large ordinary Number arrays are common in exact material history.
    // Binary transport retains the original Array semantics and every
    // Float64 bit instead of reconstructing decimal JSON characters.
    if(parts&&x.length>=32){
      let numeric=true;
      for(let i=0;i<x.length;i++)if(typeof x[i]!=='number'){numeric=false;break;}
      if(numeric)return {$room:'number-array',data:encode(Float64Array.from(x),parts)};
    }
    if(x.length&&x[0]?.isVector3&&x.every(q=>q?.isVector3)){
      const a=new Float64Array(3*x.length);
      for(let i=0;i<x.length;i++)x[i].toArray(a,3*i);
      return {$room:'points',data:encode(a,parts)};
    }
    return x.map(v=>encode(v,parts));
  }
  if(x instanceof Set)return {$room:'set',data:encode([...x],parts)};
  if(x instanceof Map)return {$room:'map',data:[...x].map(([k,v])=>[encode(k,parts),encode(v,parts)])};
  if(x.isPlane)return {$room:'plane',normal:encode(x.normal,parts),constant:encode(x.constant,parts)};
  for(const type in math)if(x['is'+type])return {$room:type,data:encode(x.toArray(),parts)};
  const proto=Object.getPrototypeOf(x);
  requireState((proto===Object.prototype||proto===null)&&!Object.hasOwn(x,'$room'),'unbound '+x.constructor?.name);
  const row=Object.fromEntries(Object.entries(x).map(([k,v])=>[k,encode(v,parts)]));
  return proto===null?{$room:'dict',data:row}:row;
}
function decode(x,parts=null){
  if(typeof x==='number')return finite(x);
  if(!x||typeof x!=='object')return x;
  if(Array.isArray(x))return x.map(v=>decode(v,parts));
  const type=x.$room;
  if(type===undefined)return Object.fromEntries(Object.entries(x).map(([k,v])=>[k,decode(v,parts)]));
  if(type==='undefined')return;
  if(type==='-0')return -0;
  if(type==='dict')return Object.assign(Object.create(null),decode(x.data,parts));
  if(type==='set')return new Set(decode(x.data,parts));
  if(type==='map')return new Map(decode(x.data,parts));
  if(type==='plane')return new T.Plane(decode(x.normal,parts),decode(x.constant,parts));
  if(type==='number-array'){
    const a=decode(x.data,parts);
    requireState(a instanceof Float64Array,'numeric Array');
    return Array.from(a);
  }
  if(type==='points'){
    const a=decode(x.data,parts);
    requireState(a instanceof Float64Array&&a.length%3===0,'XYZ');
    return Array.from({length:a.length/3},(_,i)=>new T.Vector3().fromArray(a,3*i));
  }
  if(Object.hasOwn(math,type)){
    const row=decode(x.data,parts),obj=new math[type]();
    requireState(row.length===obj.toArray().length&&row.every(Number.isFinite),type);
    return obj.fromArray(row);
  }
  requireState(Object.hasOwn(arrays,type),'array type');
  const C=arrays[type];
  const bytes=parts?(parts[x.part]&&new Uint8Array(parts[x.part])):Uint8Array.from(atob(x.data),c=>c.charCodeAt(0));
  requireState(bytes instanceof Uint8Array,'binary array part');
  requireState(bytes.byteLength===x.length*C.BYTES_PER_ELEMENT,'array size');
  const row=new C(littleEndian(bytes,C.BYTES_PER_ELEMENT).buffer);
  if(type.startsWith('Float'))for(let i=0;i<row.length;i++)if(!Number.isFinite(row[i]))throw RangeError('Physical checkpoint mismatch: nonfinite '+type);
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
function mesh(m,{includeTopology=true,includeOrder=true}={}){
  const s=constraints(m);
  return {...(includeTopology?{topology:topology(m)}:{}),values:{...fields(m,dynamic),...(m.interactiveRest?{interactiveRest:m.interactiveRest}:{})},...(includeOrder?{order:exportContactOrder(m)}:{}),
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
  const local=encode(topology(m)),saved=encode(row.topology);
  if(!same(local,saved))
    throw RangeError('Physical checkpoint mismatch: '+contactDifference(local,saved,m.id+'.topology'));
  for(const key of ['p','prev','worldStart']){
    if(key==='worldStart'&&!v[key])continue;
    requireState(v[key].length===n&&v[key].every(q=>q?.isVector3),m.id+' '+key);
  }
  requireState(inverse.length===n&&inverse.every(w=>Number.isFinite(w)&&w>=0),m.id+' mass');
  requireState(!outer||outer.length===6*n+3*m.faces.length,m.id+' sweep');
  requireState(!v.relaxedStrain||v.relaxedStrain.length===3*m.faces.length&&v.relaxedStrain.every(Number.isFinite),m.id+' strain');
  requireState(v.stepSeconds===undefined||v.stepSeconds>0,m.id+' interval');
  requireState(v.interactiveRest===undefined||v.interactiveRest instanceof Float64Array&&v.interactiveRest.length===s.edges.size&&v.interactiveRest.every(x=>Number.isFinite(x)&&x>=0),m.id+' interactive rest');
  for(const list of Object.values(v.contactNodes??{}))
    requireState(list instanceof Set&&[...list].every(i=>Number.isInteger(i)&&i>=0&&i<n),m.id+' contact');
  // Keep mesh, particle, and material owner identities. Link, surface and
  // native reconstruction callbacks close over these specific objects.
  for(let i=0;i<n;i++){m.p[i].copy(v.p[i]);m.prev[i].copy(v.prev[i]);}
  for(const key of dynamic.slice(2))if(v[key]===undefined)delete m[key];else m[key]=v[key];
  s.inv=inverse;
  if(v.interactiveRest===undefined)delete m.interactiveRest;else m.interactiveRest=v.interactiveRest;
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
export function completedCaptureBoundary(room,body,boundary){
  return !body.writing&&(!room.writing||!!boundary&&room.acceptedCaptureBoundary===boundary);
}
function available(room,body,boundary){
  requireState(completedCaptureBoundary(room,body,boundary),'in-flight solve');
}
// Capture only: the source camera may omit the instanced fibre shader.
// It has no physical nodes. The destination regenerates its atlas from the
// exact solved ribbons. Ordinary host migrations still compare every node.
const fibreInstance=o=>o.geometry?.isInstancedBufferGeometry&&o.geometry.attributes.guide24;
function read({room,body,state,wall=performance.now()/1000,captureOnly=false,acceptedCaptureBoundary=null,wardrobeReference=null}){
  available(room,body,captureOnly?acceptedCaptureBoundary:null);
  const quilt=room.quiltPhysics.checkpoint(mesh);
  const textiles=room.textiles.checkpoint(mesh);
  requireState(quilt.sheet?quilt.seq>=(state.quiltSurface?.seq??0):!state.silk,'quilt boundary');
  requireState(state.textiles?textiles.shop?.epoch===state.textiles.epoch&&textiles.shop.seq>=state.textiles.seq:
    !textiles.shop,'workshop boundary');
  const exclude=captureOnly?fibreInstance:null;
  return {wall,quilt,textiles,body:body.checkpoint({mesh,exclude,wardrobeReference,native:sim=>wardrobeReference?nativeReferenceExtras(sim,exclude):native(sim,exclude)})};
}
// Older durable producers supply their row directly. The regular execution
// checkpoint wraps the pattern beside the garment selection metadata.
function wardrobePattern(body){
  const w=body.native?.garments?.textiles;
  return w?.format==='wardrobe-physical/1'?w:w?.pattern;
}
// Read the immutable drafting reference before enrolling the destination.
// Only the rig uses it. It must never appear on a viewer or model channel.
export function cutOrigin(snapshot,state){
  requireState(snapshot?.format===format&&same(snapshot.identity,identity(state)),'world boundary');
  const pattern=wardrobePattern(snapshot.payload.body);
  // The durable format owns the original material charts and their full
  // physical history. Bind those directly, without remeasuring this pose.
  if(pattern?.format==='wardrobe-interactive-source/1'){
    const row=decode(pattern);return mergeInteractivePattern(row.anchor,row.patch,{skin:decode(snapshot.payload.body.native.native.skin)});
  }
  if(pattern?.format==='wardrobe-physical/1')return decode(pattern);
  const raw=pattern?.cut;
  if(raw===undefined)return;
  const cut=decode(raw);
  requireState(cut?.points instanceof Float64Array&&cut.addresses instanceof Uint32Array&&
    cut.points.length===3*cut.addresses.length,'pattern basis');
  return cut;
}
export async function capturePhysical(ctx){
  const data=read(ctx);
  return {format:ctx.wardrobeReference?'room-physical-reference/1':format,identity:identity(ctx.state),payload:encode(data),...(ctx.wardrobeReference?{wardrobeReference:ctx.wardrobeReference}:{})};
}
function apply({room,body,state,captureOnly=false},data,wall,undo){
  const shift=finite(wall-data.wall);
  const exclude=captureOnly?fibreInstance:null;
  body.restoreCheckpoint(data.body,state,{installMesh,exclude,installNative:(sim,row)=>installNative(sim,row,undo,exclude)},shift);
  // Only monotonic UI and rig timers move to the destination timebase.
  // Hosted material integrators retain their exact simulation-time origin.
  const materialShift=state.execution?.simulationTime?0:shift;
  room.textiles.restoreCheckpoint(data.textiles,installMesh,materialShift,shift);
  room.quiltPhysics.restoreCheckpoint(data.quilt,state,installMesh,materialShift);
}
// Read back actual solver bindings, including the sources of velocity and
// contact history. Exclude destination monotonic times and profile counters.
export function verificationFields({body,quilt,textiles}){
  const native=body.native?.native,pattern=wardrobePattern(body);
  const articles=pattern?.format==='wardrobe-physical/1'?pattern.entries:body.native?.garments?.textiles?.entries;
  return {pose:body.pose,tissue:native?.buffers,skin:native?.skin,nativeContact:native?.contact,
    posed:native?.posed,material:articles?.map(a=>[a.physical??a.mesh,a.factors,a.support,a.world,
      ...(a.adaptive?[a.links,a.adaptive]:[])]),
    quilt:quilt.sheet?.mesh,grip:quilt.sheet?.grip,viewerGrip:quilt.sheet?.viewerGrip,
    clock:quilt.sheet?[quilt.materialClock.attemptedSteps,quilt.materialClock.acceptedSteps]:null,
    workshop:textiles.shop?.shells??null};
}
// Show the first mismatched contact address only. Do not log either hand,
// sensor values or packet contents when a transfer fails verification.
function contactDifference(a,b,path='nativeContact'){
  if(!a||!b||typeof a!=='object'||typeof b!=='object'||Array.isArray(a)!==Array.isArray(b))return path;
  for(const k of new Set([...Object.keys(a),...Object.keys(b)])){
    const child=Array.isArray(a)?path+'['+k+']':path+'.'+k;
    if(!Object.hasOwn(a,k)||!Object.hasOwn(b,k))return child;
    if(!same(a[k],b[k]))return contactDifference(a[k],b[k],child);
  }
  return path;
}
export async function restorePhysical(ctx,snapshot){
  available(ctx.room,ctx.body);
  requireState(snapshot?.format===format&&same(snapshot.identity,identity(ctx.state)),'world boundary');
  const data=decode(snapshot.payload);
  const cloth=data.body?.native?.garments?.textiles,compact=cloth?.pattern?.format==='wardrobe-interactive-source/1';
  if(compact)cloth.pattern=mergeInteractivePattern(cloth.pattern.anchor,cloth.pattern.patch,data.body.native.native);
  requireState(data.quilt.sheet?data.quilt.seq>=(ctx.state.quiltSurface?.seq??0):!ctx.state.silk,'stale quilt');
  const saved=ctx.state.textiles;
  requireState(saved?data.textiles.shop?.epoch===saved.epoch&&data.textiles.shop.seq>=saved.seq:
    !data.textiles.shop,'stale workshop');
  // The coordinator keeps the destination fenced during preparation. There
  // are no awaits during installation or rollback, even on a late bad row.
  // An isolated studio has no previous authoritative scene. Its empty
  // quilt and workshop cannot satisfy the incoming boundary before bind.
  const before=ctx.captureOnly||ctx.privateInitial?null:decode(encode(read(ctx)));
  const wall=ctx.wall??performance.now()/1000,undo=[];
  try{
    apply(ctx,data,wall,undo);
    const current=encode(read(ctx));
    let expected=snapshot.payload;
    if(compact){
      // Exact dense XYZ/previous, contact display and seam readings are
      // deterministic from the persisted coarse chart. All other native
      // buffers, authored topology, binding and constitutive history must
      // match independently; the actual posed capture geometry is verified.
      expected=encode(data);
      function normalize(body){
        const cloth=body.native.garments.textiles,p=cloth.pattern;
        delete p.interactiveCompact;
        for(const e of p.entries){
          const fine=e.adaptive.fine;
          // Fitted/full material has binding===null and fine===null.
          // Unlike a reduced chart, its physical mesh is authoritative:
          // leave all dense history in the exact comparison.
          if(fine===null)continue;
          for(const k of ['p','prev','stepSeconds','contacts','contactNodes','contactEstimate','tension'])delete fine.mesh.values[k];
          for(const link of fine.links)for(const k of ['forceEstimateN','slipM','strain'])delete link[k];
        }
      }
      normalize(current.body);normalize(expected.body);
    }
    if(ctx.captureOnly)requireState(same(wardrobePattern(current.body),
      wardrobePattern(expected.body)),'readback wardrobe pattern');
    if(ctx.captureOnly)requireState(same(current.body.native?.native?.fastening,expected.body.native?.native?.fastening),
      'readback fastening');
    if(ctx.captureOnly)requireState(same(current.body.native?.locks,expected.body.native?.locks),
      'readback hair guides');
    // An original fine-only packet predates adaptive binding records.
    // Accept it only after restoring the original dense topology and
    // verifying no reduction was introduced by the receiving host.
    const old=expected.body.native?.garments?.textiles?.entries;
    current.body.native?.garments?.textiles?.entries?.forEach((a,i)=>{
      if(a.adaptive&&!Object.hasOwn(old?.[i]??{},'adaptive')&&a.adaptive.binding===null)delete a.adaptive;
    });
    const installed=verificationFields(current);
    for(const [key,value] of Object.entries(verificationFields(expected))){
      if(!same(installed[key],value)){
        const field=key==='nativeContact'?contactDifference(value,installed[key]):key;
        throw RangeError('Physical checkpoint mismatch: readback '+field);
      }
    }
  }catch(error){
    // Recover any live references removed during rebind before restoring values.
    for(const reset of undo.reverse())reset();
    if(before)apply(ctx,before,wall);
    throw error;
  }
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
  const result={values:values(hand),probes:hand.probes.map(values)};
  // On the first measurement a previous pad can share its vector with
  // the current one. On subsequent frames they are independent. Record
  // identity separately from coordinates, including equal-valued vectors.
  const seen=new Map(),aliases=[];
  for(const [i,fields] of [result.values,...result.probes].entries()){
    for(const [key,v] of Object.entries(fields)){
      if(typeof v!=='object')continue;
      if(seen.has(v))aliases.push([i,key,...seen.get(v)]);
      else seen.set(v,[i,key]);
    }
  }
  return {...result,aliases};
}
function installHand(hand,row,undo){
  requireState(hand?.probes.length===row.probes.length,'hand probe count');
  const targets=[hand,...hand.probes],used=new Set();
  const links=new Map(row.aliases?.map(([i,k,j,source])=>[i+':'+k,[j,source]]));
  const assign=(object,k,v)=>{
    const before=object[k],own=Object.hasOwn(object,k);
    undo?.push(()=>{if(own)object[k]=before;else delete object[k];});
    object[k]=v;
  };
  for(const [i,fields] of [row.values,...row.probes].entries()){
    const target=targets[i];
    for(const [key,v] of Object.entries(fields)){
      if(typeof v!=='object'){assign(target,key,v);continue;}
      const link=links.get(i+':'+key);
      if(link){
        const reference=targets[link[0]]?.[link[1]];
        requireState(used.has(reference)&&reference.equals(v),'hand alias');
        if(reference!==target[key])assign(target,key,reference);
        continue;
      }
      let dest=target[key];
      if(!dest||used.has(dest)){
        dest=v.clone();
        assign(target,key,dest);
      }
      dest.copy(v);
      used.add(dest);
    }
  }
}
function posed(sim,exclude){
  const nodes=[];
  sim.root.traverseVisible(o=>{if(o.isMesh&&!exclude?.(o))nodes.push(o);});
  return nodes;
}
// Capture-only differences from the already durable exact native checkpoint.
function nativeReferenceExtras(sim,exclude){
  const all=posed(sim),included=posed(sim,exclude),fastening=sim.wardrobeTextiles?.captureClosure?.();
  return {fastening,posed:included.map(o=>({ordinal:all.indexOf(o),name:o.name,
    ...(o.geometry.userData?.solvedGarment?{color:o.geometry.attributes.color?.array}:{})}))};
}
function native(sim,exclude){
  const c=sim.contact15;
  const fastening=exclude&&sim.wardrobeTextiles?.captureClosure?.();
  return {buffers:buffers(sim),skin:buffers(sim.fabric),dermis:buffers(sim.dermis),
    ...(fastening?{fastening}:{}),
    scalars:fields(sim,['contact','handFrame','lastReset']),
    layers:sim.list.map(it=>it.o.visible?{id:it.id,freeWorld:it.freeWorld,garmentSupport:it.garmentSupport}:null),
    posed:posed(sim,exclude).map(o=>({name:o.name,position:o.geometry.attributes.position?.array,
      normal:o.geometry.attributes.normal?.array,
      // Sewn dye is assigned once at first wear. A different accepted
      // drape cannot reproduce its address by a second nearest lookup.
      ...(exclude&&o.geometry.userData?.solvedGarment?{color:o.geometry.attributes.color?.array}:{})})),
    contact:c&&{values:fields(c,contactFields),hands:Object.entries(c.hands??{}).map(([k,h])=>[k,handValues(h)]),
      live:[...(c.live??[])].map(([key,row])=>[key,row.seen])}};
}
function installNative(sim,row,undo,exclude){
  if(exclude)sim.wardrobeTextiles?.restoreCaptureClosure?.(row.fastening);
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
  const nodes=posed(sim,exclude);
  requireState(nodes.length===row.posed.length,'posed mesh count');
  row.posed.forEach((entry,i)=>{
    const o=nodes[i],g=o.geometry;
    requireState(entry.name===o.name,'posed mesh');
    for(const key of ['position','normal','color']){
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
  for(const [k,h] of row.contact.hands)installHand(c.hands[k],h,undo);
  // First wear registers pattern sources. Subsequent solves publish only the
  // active groups. Restore the accepted map (including its traversal order)
  // using this host's actual solver buffers, never a copied particle array.
  const live=c.live,groups=sim.wardrobeTextiles?.articles??[];
  const bound=new Map();
  for(const [i,[key,seen]] of row.contact.live.entries()){
    const group=groups.find(a=>a.group?.id===key)?.group;
    const current=live?.get(key);
    const binding=group&&group.p!==current?.p?{p:group.p}:current;
    requireState(live&&binding?.p&&!bound.has(key),'nativeContact.live['+i+']');
    bound.set(key,{binding,seen});
  }
  for(const hit of [c.pointer?.hit,...Object.values(c.holds??{})]){
    requireState(hit?.id==null||bound.has(hit.id),'nativeContact missing held binding');
  }
  if(!live)return;
  const previous=new Map(live);
  undo?.push(()=>{live.clear();for(const [k,v] of previous)live.set(k,v);});
  live.clear();
  for(const [key,{binding,seen}] of bound){
    binding.seen=seen;
    live.set(key,binding);
  }
}

// Same exact checkpoint codec and numerical mesh/native bindings are used
// by the local durable wardrobe custody, without starting another solver.
export {encode as encodePhysicalValue,decode as decodePhysicalValue,mesh as checkpointMesh,
        installMesh as installCheckpointMesh,native as checkpointNative,installNative as installCheckpointNative,
        same as equalPhysicalValue};


// The interactive chart is the authoritative dynamic textile state; its
// authored dense mesh is a deterministic lift. This format preserves all
// non-derived native and material history and never substitutes a rest cut.
export function interactivePatternAnchor(full){
 return {format:'wardrobe-interactive-anchor/1',signature:full.signature,addresses:full.addresses,skinOrder:full.skinOrder,
  entries:full.entries.map(e=>({slot:e.slot,itemId:e.itemId,itemKey:e.itemKey,material:e.material,draft:e.draft,adaptive:{format:e.adaptive.format,binding:e.adaptive.binding,fine:e.adaptive.fine},...(e.adaptive.binding===null&&e.physical?.topology?{physicalStatic:{topology:e.physical.topology,order:e.physical.order}}:{}),
     ...(e.world?.mesh?.topology?{worldStatic:{topology:e.world.mesh.topology,order:e.world.mesh.order}}:{})}))};
}
export function mergeInteractivePattern(anchor,patch,native=null){
 if(anchor?.format!=='wardrobe-interactive-anchor/1'||patch?.format!=='wardrobe-interactive-pattern/1'||anchor.signature!==patch.signature||anchor.entries.length!==patch.entries.length)
  throw Error('Interactive wardrobe anchor mismatch');
 const {priorAddresses,priorAddressOrder,skinNativeUnitM,skinPreviousF32,skinPreviousUnitM,...dynamic}=patch;
 if(skinNativeUnitM!==undefined){
  const B=native?.skin?.B,unit=skinNativeUnitM;
  if(!(B instanceof Float32Array)||!(unit>0)||!Number.isFinite(unit))throw Error('Missing exact native skin coordinate source');
  dynamic.positions=Array.from(anchor.addresses,key=>{
   if(12*key+2>=B.length)throw Error('Changed native skin address');
   return new T.Vector3(B[12*key]*unit,B[12*key+1]*unit,B[12*key+2]*unit);
  });
 }
 if(skinPreviousF32){
  const unit=skinPreviousUnitM;
  if(!(skinPreviousF32 instanceof Float32Array)||skinPreviousF32.length!==3*anchor.addresses.length||!(unit>0)||!Number.isFinite(unit))throw Error('Invalid exact previous skin units');
  dynamic.previous=Array.from({length:anchor.addresses.length},(_,i)=>new T.Vector3(skinPreviousF32[3*i]*unit,skinPreviousF32[3*i+1]*unit,skinPreviousF32[3*i+2]*unit));
 }
 if(priorAddressOrder!==undefined&&priorAddressOrder!=='anchor')throw Error('Invalid retained skin address order');
 const order=priorAddressOrder==='anchor'?anchor.addresses:priorAddresses;
 if(order){
  if(!(order instanceof Uint32Array)||order.length!==anchor.addresses.length)throw Error('Interactive skin source addresses changed');
  const index=new Map(Array.from(anchor.addresses,(key,i)=>[key,i]));
  dynamic.prior=new Map(Array.from(order,key=>{
   if(!index.has(key))throw Error('Unknown interactive skin address');return [key,dynamic.positions[index.get(key)].clone()];
  }));
  if(dynamic.prior.size!==index.size)throw Error('Duplicate interactive skin address');
 }
 return {...dynamic,format:'wardrobe-physical/1',interactiveCompact:true,addresses:anchor.addresses,skinOrder:anchor.skinOrder,
  entries:patch.entries.map((e,i)=>{
     const {physicalStatic,worldStatic,...identity}=anchor.entries[i];
     let physical=e.physical;
     if(physicalStatic){
       if(physical?.topology!==undefined&&!same(encode(physical.topology),encode(physicalStatic.topology)))throw Error('Fitted material topology changed');
       if(physical?.order!==undefined&&!same(encode(physical.order),encode(physicalStatic.order)))throw Error('Fitted material contact order changed');
       physical={...physicalStatic,...physical};
     }
     let world=e.world;
     if(worldStatic){
       if(!world?.mesh)throw Error('Missing retained world material mesh');
       for(const k of ['topology','order'])if(world.mesh[k]!==undefined&&!same(encode(world.mesh[k]),encode(worldStatic[k])))
         throw Error('World material '+k+' changed');
       world={...world,mesh:{...worldStatic,...world.mesh}};
     }
     const adaptive={...identity.adaptive,...e.adaptive};
      // Durable adaptive checkpoints omit an absent LOD. Earlier compact
      // fitted patches carried it explicitly as undefined; normalize the
      // optional member before exact readback without changing any value.
      if(adaptive.lod===undefined)delete adaptive.lod;
      return {...identity,...e,physical,adaptive,...(worldStatic?{world}:{})};
   })};
}

// Same portable physical codec, with byte arrays retained as binary parts
// instead of roundtripping base64 and gzip through two local processes.
const physicalBlob=(rows)=>new Blob(rows,{type:'application/vnd.biomerte.physical-binary'});
function fullPhysicalBinary(meta,parts){
 const header=new Uint8Array(12+4*parts.length),view=new DataView(header.buffer);
 header.set([66,82,80,49]);view.setUint32(4,meta.length,true);view.setUint32(8,parts.length,true);
 for(let i=0;i<parts.length;i++)view.setUint32(12+4*i,parts[i].byteLength,true);
 return physicalBlob([header,meta,...parts]);
}
export function encodePhysicalBinary(value){
 const parts=[],meta=new TextEncoder().encode(JSON.stringify(encode(value,parts)));
 return fullPhysicalBinary(meta,parts);
}
function physicalBinaryParts(value){
 const bytes=value instanceof Uint8Array?value:new Uint8Array(value),view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
 requireState(bytes.length>=12&&bytes[0]===66&&bytes[1]===82&&bytes[2]===80&&bytes[3]===49,'binary header');
 const n=view.getUint32(8,true),m=view.getUint32(4,true),start=12+4*n;
 requireState(start+m<=bytes.length,'binary metadata size');
 let offset=start+m;const parts=[];
 for(let i=0;i<n;i++){const len=view.getUint32(12+4*i,true);requireState(offset+len<=bytes.length,'binary part size');parts.push(bytes.subarray(offset,offset+len));offset+=len;}
 requireState(offset===bytes.length,'binary trailing bytes');
 return {meta:bytes.subarray(start,start+m),parts};
}
export function physicalDeltaBase(digest,value){
 requireState(typeof digest==='string'&&/^[0-9a-f]{64}$/.test(digest),'binary base identity');
 return {digest,parts:physicalBinaryParts(value).parts};
}
// Exact independent deltas against a full immutable accepted packet. A
// current typed array is stored raw if sparse XOR cannot reduce it. The
// base is never another delta and no physical number is rounded.
export function encodePhysicalDelta(value,base){
 const parts=[],meta=new TextEncoder().encode(JSON.stringify(encode(value,parts)));
 if(!base)return {blob:fullPhysicalBinary(meta,parts),delta:false};
 const header=new Uint8Array(76+12*parts.length),view=new DataView(header.buffer),payload=[];
 header.set([66,82,68,49]);view.setUint32(4,meta.length,true);view.setUint32(8,parts.length,true);
 header.set(new TextEncoder().encode(base.digest),12);
 let packed=header.length+meta.length,full=12+4*parts.length+meta.length,scratch=new Uint8Array(0);
 for(const [i,current] of parts.entries()){
   const prior=base.parts[i],len=current.byteLength,at=76+12*i;
   let mode=1,rows=[current],size=len;
   if(prior?.byteLength===len){
     const count=Math.ceil(len/32),masks=new Uint32Array(count);let changed=0;
     if(scratch.length<len)scratch=new Uint8Array(len);
     // One reusable scratch, not one full-sized temporary per part.
     const a=new DataView(prior.buffer,prior.byteOffset,len),b=new DataView(current.buffer,current.byteOffset,len);
     for(let k=0;k<count;k++){
       const begin=32*k,end=Math.min(len,begin+32);let mask=0,j=begin;
       // Equal words require no four individual byte queries; byte
       // masks remain exact for changed words and the final partial word.
       for(;j+4<=end;j+=4){
         const word=a.getUint32(j,true)^b.getUint32(j,true);
         if(!word)continue;
         for(let q=0;q<4;q++){const xor=(word>>>(8*q))&255;if(xor){mask|=1<<(j+q-begin);scratch[changed++]=xor;}}
       }
       for(;j<end;j++){const xor=prior[j]^current[j];if(xor){mask|=1<<(j-begin);scratch[changed++]=xor;}}
       masks[k]=mask;
     }
     if(!changed){mode=0;rows=[];size=0;}
     else if(masks.byteLength+changed<len){
       const xor=scratch.slice(0,changed);
       mode=2;rows=[littleEndian(bytesOf(masks),4),xor];size=masks.byteLength+xor.byteLength;
     }
   }
   view.setUint32(at,len,true);view.setUint32(at+4,size,true);view.setUint32(at+8,mode,true);payload.push(...rows);packed+=size;full+=len;
 }
 // Content-dependent selection: a changed representation is immediately
 // promoted to a full base if a delta is not smaller.
 if(packed>=full)return {blob:fullPhysicalBinary(meta,parts),delta:false};
 return {blob:physicalBlob([header,meta,...payload]),delta:true,baseDigest:base.digest};
}
function decodeDelta(value,base){
 const bytes=value instanceof Uint8Array?value:new Uint8Array(value),view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
 requireState(bytes.length>=76&&base?.parts,'binary delta base');
 requireState(new TextDecoder().decode(bytes.subarray(12,76))===base.digest,'binary delta identity');
 const n=view.getUint32(8,true),m=view.getUint32(4,true),start=76+12*n;
 requireState(start+m<=bytes.length,'binary delta metadata');
 let offset=start+m;const parts=[];
 for(let i=0;i<n;i++){
   const pos=76+12*i,len=view.getUint32(pos,true),size=view.getUint32(pos+4,true),mode=view.getUint32(pos+8,true),prior=base.parts[i];
   requireState(offset+size<=bytes.length,'binary delta span');
   if(mode===1){requireState(size===len,'raw delta span');parts.push(bytes.subarray(offset,offset+size));}
   else{
     requireState(prior?.length===len,'binary base part size');
     if(mode===0){requireState(size===0,'unchanged delta span');parts.push(prior);}
     else{
       const count=Math.ceil(len/32),maskBytes=4*count;
       requireState(mode===2&&size>=maskBytes&&size<len,'sparse delta span');
       const result=new Uint8Array(prior);let cursor=offset+maskBytes;
       for(let k=0;k<count;k++){let bits=view.getUint32(offset+4*k,true);while(bits){const j=31-Math.clz32(bits&-bits),q=32*k+j;requireState(q<len&&cursor<offset+size,'sparse delta index');result[q]^=bytes[cursor++];bits&=bits-1;}}
       requireState(cursor===offset+size,'sparse delta bytes');parts.push(result);
     }
   }
   offset+=size;
 }
 requireState(offset===bytes.length,'binary delta trailing bytes');
 return {meta:bytes.subarray(start,start+m),parts};
}
export function decodePhysicalBinary(value,base=null){
 const bytes=value instanceof Uint8Array?value:new Uint8Array(value);
 const row=bytes[2]===68?decodeDelta(bytes,base):physicalBinaryParts(bytes);
 return decode(JSON.parse(new TextDecoder().decode(row.meta)),row.parts);
}
