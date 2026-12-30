// Fixed-code textile session. No caller-provided executable, imports or URLs.
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {createInterface} from 'node:readline';
import {deflateSync,inflateSync} from 'node:zlib';
const PROTOCOL='textile-session/2';
import {V,unpack} from './web/textile_mesh.js';
import {stepCloth,textileReading,constraints,sweepStart,projectNativeCrossClock,acceptedMaterialSubsteps,acceptedFineHistory} from './web/textile_physics.js';
import {restoreOccupancy} from './web/textile_occupancy.js';
import {capsule,box,H,restoreCollider} from './web/room_fabric.js';
import {contactOrderIdentity,setContactCandidates,exportContactOrder,importContactOrder} from './web/textile_contact.js';
import {stageKinematicOrder,kinematicSurfaceProjector,bindOrientedClosedSkin} from './web/textile_kinematic_surface.js';
let accelerator,installDevice;
if(process.env.TEXTILE_GPU_PROTOCOL==='variational-v2'){
 const {variationalDevice}=await import('./textile_gpu.mjs');
 const {setVariationalDevice}=await import('./web/textile_physics.js');
 accelerator=await variationalDevice();
 // The guard opens the inherited descriptors before the numerical
 // worker receives its first immutable asset. Bind the measured workload
 // here, after the worker verifies the actual bytes (including delta init).
 installDevice=setVariationalDevice;
}else if(process.env.TEXTILE_GPU_DEVICE){
 const {candidateDevice}=await import('./textile_gpu.mjs');
 accelerator=candidateDevice();
 if(accelerator)setContactCandidates(accelerator);
}
// Each timing is exclusive of instrumented children. The process boundary
// encloses the native worker, so never add it to the native event totals.
const profileEnabled=process.env.TEXTILE_GPU_PROFILE==='1'||process.env.TEXTILE_HOST_PROFILE==='1';
const host={stages:Object.create(null),bytes:Object.create(null),counts:Object.create(null)};
let parentTimer;
function measure(name,fn){
 if(!profileEnabled)return fn();
 const parent=parentTimer,frame=parentTimer={child:0},start=performance.now();
 try{return fn();}
 finally{
   const elapsed=performance.now()-start;
   parentTimer=parent;if(parent)parent.child+=elapsed;
   const row=host.stages[name]??={calls:0,inclusiveMs:0,exclusiveMs:0};
   row.inclusiveMs+=elapsed;row.exclusiveMs+=elapsed-frame.child;row.calls++;
 }
}
function add(group,key,n=1){if(profileEnabled)host[group][key]=(host[group][key]??0)+n;}
export function hostProfile(){return structuredClone(host);}
const hash=s=>measure('sha256',()=>createHash('sha256').update(s).digest('hex'));
const clone=x=>x&&typeof x==='object'?structuredClone(x):x;
const stable=x=>JSON.stringify(x,(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
const fail=m=>{throw Error(m);};
const vector=x=>Array.isArray(x)&&x.length===3&&x.every(Number.isFinite);
const toVec=x=>{const a=x?.map(v=>v==='-0'?-0:v);return vector(a)?V(...a):fail('Invalid physical vector');};
const finite=x=>Number.isFinite(x)?x:fail('Nonfinite physical value');
const encode=v=>{
 const a=v instanceof Float64Array?v:new Float64Array(v);
 add('bytes','encodedF64',a.byteLength);
 return Buffer.from(a.buffer,a.byteOffset,a.byteLength).toString('base64');
};
const decode=(v,n)=>{
 const b=Buffer.from(v,'base64');if(b.byteLength!==n*8)fail('Invalid checkpoint byte count');
 add('bytes','decodedF64',b.length);
 const a=b.byteOffset%8===0&&new Uint8Array(new Uint16Array([1]).buffer)[0]?
   new Float64Array(b.buffer,b.byteOffset,n):Float64Array.from({length:n},(_,i)=>b.readDoubleLE(i*8));if(!a.every(Number.isFinite))fail('Nonfinite checkpoint');return a;
};
// Scratch never escapes. The encoded strings and canonical bytes are
// immutable for the lifetime of the candidate and its accepted parent.
let vectors=new Float64Array(0);
function geom(m,points=m.p,outer=false){
 const n=points.length*3;
 if(vectors.length<n){vectors=new Float64Array(n);add('bytes','vectorAlloc',vectors.byteLength);add('counts','vectorAlloc');}
 const scratch=V();
 for(let i=0;i<points.length;i++){
   const v=outer?sweepStart(m,i,scratch):points[i];
   vectors[3*i]=v.x;vectors[3*i+1]=v.y;vectors[3*i+2]=v.z;
 }
 return encode(vectors.subarray(0,n));
}
const savedOrders=new WeakMap();
function savedOrder(m){
 const identity=contactOrderIdentity(m),prior=savedOrders.get(m);
 if(identity&&identity===prior?.identity)return prior.order;
 const order=exportContactOrder(m);
 if(identity)savedOrders.set(m,{identity,order});
 return order;
}
function snapshot(meshes){
 for(const m of meshes)constraints(m);
 return meshes.map(m=>({id:m.id,revision:m.revision,p:geom(m),prev:geom(m,m.prev),
  outerStart:geom(m,m.p,true),contactOrder:savedOrder(m),
  strain:m.relaxedStrain?encode(m.relaxedStrain):null,stepSeconds:m.stepSeconds??null,
  refinement:m.refinement??null,refinementPhase:m.refinementPhase??null,tension:clone(m.tension??null),
  contacts:clone(m.contacts??null),contactEstimate:clone(m.contactEstimate??null),
  contactNodes:m.contactNodes?Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,[...v]])):null}));
}
function restore(meshes,rows){
 if(rows.length!==meshes.length)fail('Checkpoint topology changed');
 for(let i=0;i<meshes.length;i++){
  const m=meshes[i],r=rows[i],n=m.p.length;
  if(r.id!==m.id||r.revision!==m.revision)fail('Checkpoint topology changed');
  const p=decode(r.p,3*n),prev=decode(r.prev,3*n);
  for(let j=0;j<n;j++){m.p[j].fromArray(p,j*3);m.prev[j].fromArray(prev,j*3);}
  if(r.strain!==null)m.relaxedStrain=Array.from(decode(r.strain,3*m.faces.length));
  else delete m.relaxedStrain;
  if(m.relaxedStrain){const sh=constraints(m);for(let j=0;j<sh.tris.length;j++)for(let k=0;k<3;k++)sh.tris[j].q[k]=m.relaxedStrain[j*3+k];}
  for(const k of ['stepSeconds','refinement','refinementPhase','tension','contacts','contactEstimate']){
   if(r[k]===null)delete m[k];else m[k]=clone(r[k]);
  }
  if(r.contactNodes!==null)m.contactNodes=Object.fromEntries(Object.entries(r.contactNodes).map(([k,v])=>[k,new Set(v)]));else delete m.contactNodes;
  const cached=savedOrders.get(m);
  if(!cached||r.contactOrder!==cached.order||cached.identity!==contactOrderIdentity(m))
    importContactOrder(m,constraints,r.contactOrder);
  const sh=constraints(m),start=decode(r.outerStart,3*n),outer=(sh.checkpoints??=[]).outer??=new Float64Array(n*6+sh.tris.length*3);
  for(let j=0;j<n;j++)outer.set(start.subarray(3*j,3*j+3),6*j);
 }
}
function validateAsset(a){
 if(!Array.isArray(a.meshes)||!a.meshes.length||!Array.isArray(a.seams))fail('Invalid complete contact set');
 const ids=new Set();
 for(const m of a.meshes){
  if(typeof m.id!=='string'||ids.has(m.id)||!Number.isInteger(m.revision)||!Array.isArray(m.p)||m.p.length!==m.prev?.length||m.p.length!==m.uv?.length||!m.faces?.length||!m.material)fail('Invalid mesh topology');
  ids.add(m.id);if(!m.p.every(vector)||!m.prev.every(vector)||!m.uv.every(v=>Array.isArray(v)&&v.length===2&&v.every(Number.isFinite))||!m.faces.every(f=>Array.isArray(f)&&f.length===3&&f.every(i=>Number.isInteger(i)&&i>=0&&i<m.p.length)))fail('Invalid mesh values');
  // No executable/callback objects cross the wire. The exact material and
  // full contacting set are supplied by the owner and validated by solver.
 }
 return a;
}
function shapes(v){
 if(!Array.isArray(v))fail('Complete shape set required');
 return v.map(o=>{const shape=localFine&&o.type==='occupancy'?restoreOccupancy(o):restoreCollider(o);if(!shape)fail('Unsupported collider: use exact local solver');return shape;});
}
const handles=v=>{
 if(!Array.isArray(v))fail('Complete handle set required');
 return v.map(h=>({...h,goal:toVec(h.goal),...(h.origin?{origin:toVec(h.origin)}:{})}));
};
let asset,assetHash,epoch,kernel,meshes,seq=0,accepted,acceptedHash,acceptedBytes,candidate,bodyFrame,shapeState=[],handleState=[],seedInput=null,primed,localFine,localSkin;
function identity(q){
 if(q.protocol!==PROTOCOL||q.epoch!==epoch||q.kernel!==kernel||q.assetHash!==assetHash)fail('Session identity mismatch');
}
function unpackSessionMeshes(asset){
 const meshes=asset.meshes.map(row=>{
   const {sewnChart,...data}=row;
   if(data.faceCharts||data.creases)fail('Expected ordered sewn topology');
   const m=unpack(data);
   if(sewnChart){
     const {rows,layers,creases}=sewnChart;
     if(!Array.isArray(rows)||rows.length!==m.faces.length||!Array.isArray(layers)||
        !Array.isArray(creases)||creases.some(([id,v])=>typeof id!=='string'||!Number.isFinite(v)))
       fail('Invalid sewn topology');
     m.faceCharts=new Map(rows.map(([panel,uv,id],i)=>{
       if(!Number.isInteger(id)||!layers[id]?.response||typeof panel!=='string'||
          !Array.isArray(uv)||uv.length!==3||uv.some(p=>!Array.isArray(p)||p.length!==2||!p.every(Number.isFinite)))
         fail('Invalid sewn address');
       return [m.faces[i],{panel,uv,material:layers[id]}];
     }));
     m.creases=new Map(creases);
   }
   return m;
 });
 if(asset.numeric)for(let i=0;i<meshes.length;i++){
  const m=meshes[i],d=asset.numeric[i],n=m.p.length,p=decode(d.p,3*n),prev=decode(d.prev,3*n),uv=decode(d.uv,2*n);
  for(let j=0;j<n;j++){m.p[j].fromArray(p,3*j);m.prev[j].fromArray(prev,3*j);m.uv[j]=[uv[2*j],uv[2*j+1]];}
  if(d.referenceP!==null){const a=decode(d.referenceP,3*n);m.referenceP=Array.from({length:n},(_,j)=>V().fromArray(a,3*j));}
  if(d.strain!==null)m.relaxedStrain=Array.from(decode(d.strain,3*m.faces.length));
 }
 for(let i=0;i<meshes.length;i++){
  if(asset.meshes[i].contactNodes)meshes[i].contactNodes=Object.fromEntries(Object.entries(asset.meshes[i].contactNodes).map(([k,v])=>[k,new Set(v)]));
  if(asset.contactOrders?.[i])importContactOrder(meshes[i],constraints,asset.contactOrders[i]);
 }
 return meshes;
}
function init(q){
 if(asset)fail('One session per worker');
 if(q.assetDelta){
  const d=q.assetDelta;
  if(typeof primed!=='string'||d.baseHash!==hash(primed)||!Number.isSafeInteger(d.length)||d.length<=0)fail('Prepared asset identity differs');
  const a=Buffer.from(primed),x=inflateSync(Buffer.from(d.data,'base64'),{maxOutputLength:d.length});
  if(x.length!==d.length)fail('Prepared asset delta differs');
  for(let i=0;i<x.length;i++)x[i]^=a[i]??0;
  q.asset=x.toString('utf8');
 }
 primed=undefined;
 if(q.protocol!==PROTOCOL||typeof q.epoch!=='string'||typeof q.kernel!=='string'||typeof q.asset!=='string'||hash(q.asset)!==q.assetHash)fail('Invalid initialization identity');
 asset=measure('validateAsset',()=>validateAsset(measure('parseAsset',()=>JSON.parse(q.asset))));assetHash=q.assetHash;epoch=q.epoch;kernel=q.kernel;
 if(installDevice&&accelerator){
   const qualified=process.env.TEXTILE_GPU_ASSET;
   if(qualified===assetHash||(!qualified&&process.env.TEXTILE_GPU_POLICY==='benchmark')){
     installDevice(accelerator);
   }else{
     accelerator.stats.excluded='asset differs from measured workload';
     installDevice(null);
   }
 }
 meshes=measure('geometry',()=>unpackSessionMeshes(asset));
 if(asset.localPhysical){
   if(process.env.TEXTILE_PHYSICAL_LOCAL!=="1")fail('Physical callback data requires colocated trusted worker');
   const d=asset.localPhysical;if(d.version!==1||!Array.isArray(d.fine)||d.fine.length!==meshes.length)fail('Invalid local physical asset');
   if(d.skin){
     const b=d.skin;if(typeof b.id!=='string'||!b.material||typeof b.signed!=='boolean'||!Array.isArray(b.faces)||!b.faces.length||!b.orderTopology||!b.faces.every(f=>Array.isArray(f)&&f.length===3&&f.every(i=>Number.isInteger(i)&&i>=0)))fail('Invalid local physical skin');
     const n=b.vertices;if(!Number.isSafeInteger(n)||n<=0||b.faces.some(f=>f.some(i=>i>=n)))fail("Invalid native skin vertex count");
     localSkin={...b,p:Array.from({length:n},()=>V()),prev:Array.from({length:n},()=>V()),kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{}};
   }
   localFine=d.fine.map((row,i)=>{
     if(!row)return null;
     if(row.id!==meshes[i].id||!Array.isArray(row.rows)||!row.dense||row.dense.localPhysical)fail('Invalid local fine material address');
     const dense=measure('fineGeometry',()=>unpackSessionMeshes(validateAsset(row.dense)));if(dense.length!==1)fail('Invalid local dense topology');
     const m=dense[0];constraints(m);
     const initial=Array.from(decode(row.initial,m.faces.length*3));m.relaxedStrain=initial;
     const sh=constraints(m);for(let j=0;j<sh.tris.length;j++)for(let k=0;k<3;k++)sh.tris[j].q[k]=initial[j*3+k];
     for(const r of row.rows){if(!Array.isArray(r.weights)||!Array.isArray(r.detail))fail('Invalid fine physical vector');r.weights=r.weights.map(v=>v==='-0'?-0:v);r.detail=r.detail.map(v=>v==='-0'?-0:v);}
     if(!m.relaxedStrain||m.relaxedStrain.length!==m.faces.length*3||!row.rows.every(r=>Number.isInteger(r.dense)&&r.dense>=0&&r.dense<m.p.length&&Array.isArray(r.f)&&r.f.length===3&&r.f.every(j=>Number.isInteger(j)&&j>=0&&j<meshes[i].p.length)&&Array.isArray(r.weights)&&r.weights.length===3&&r.weights.every(Number.isFinite)&&Array.isArray(r.detail)&&r.detail.length===3&&r.detail.every(Number.isFinite)))fail('Invalid fine material binding');
     return {id:row.id,dense:m,target:m,rows:row.rows,identity:row.rows,initial:m.relaxedStrain};
   });
 }
 if(q.checkpoint){
  const c=q.checkpoint;
  const raw=Buffer.from(c.stateBytes,'base64');
  if(c.protocol!==PROTOCOL||c.assetHash!==assetHash||c.kernel!==kernel||hash(raw)!==c.stateHash||!Number.isSafeInteger(c.seq))fail('Invalid checkpoint identity');
  const saved=JSON.parse(raw.toString('utf8'));
  // The exact deployed contact BVH keeps its initial ordering. Rebuild
  // it using the measured first physical input, then restore the accepted
  // numerical state. No whole-session replay or alternate solver.
  seedInput=saved.seedInput;
  if(seedInput&&!saved.meshes.every(m=>m.contactOrder)){
   if(localFine)fail('Local physical checkpoint missing exact material order');
   const seed=JSON.parse(seedInput);
   stepCloth(meshes,shapes(seed.shapes??[]),asset.seams,handles(seed.handles??[]),{dt:seed.dt??H});
  }
  restore(meshes,saved.meshes);restoreFine(saved);shapeState=saved.shapes;handleState=saved.handles;seq=c.seq;bodyFrame=c.bodyFrame;
 }else bodyFrame=q.bodyFrame;
 accepted={meshes:snapshot(meshes),shapes:shapeState,handles:handleState,seedInput,...(localFine?{fine:localFine.map(d=>d?encode(d.initial):null)}:{})};acceptedBytes=measure('canonical',()=>Buffer.from(stable(accepted)));acceptedHash=hash(acceptedBytes);
 if(q.checkpoint&&acceptedHash!==q.checkpoint.stateHash)fail('Restored exact checkpoint differs');
 return {kind:'ready',protocol:PROTOCOL,epoch,kernel,assetHash,seq,stateHash:acceptedHash,bodyFrame,checkpoint:checkpoint()};
}
function restoreFine(saved){
 if(!localFine)return;
 if(!Array.isArray(saved.fine)||saved.fine.length!==localFine.length)fail('Missing accepted fine checkpoint');
 for(const [i,d] of localFine.entries())if(d){
   // The private dense chart is read-only between commits. Equal binary64
   // histories retain the exact input object, including after a rejection.
   // prepareFine can then reuse its resident initial buffer (mode 2).
   if(accepted&&saved.fine[i]===accepted.fine[i]){add('counts','fineParentReuses');continue;}
   d.initial=Array.from(decode(saved.fine[i],d.dense.faces.length*3));d.dense.relaxedStrain=d.initial;
   const sh=constraints(d.dense);for(let j=0;j<sh.tris.length;j++)for(let k=0;k<3;k++)sh.tris[j].q[k]=d.initial[j*3+k];
 }else if(saved.fine[i]!==null)fail('Wrong accepted fine topology');
}
// References resolve only against a committed body. The sweep cache
// may hold a discarded proposal, so its keys are independently checked.
let acceptedSkin,preparedSkin;
const equalOrder=(a,b)=>a===b||Array.isArray(a)&&Array.isArray(b)&&a.length===b.length&&a.every((x,i)=>x===b[i]);
function localOptions(input){
 if(!localFine){if(input.localPhysical)fail('Physical local input has no local asset');return {};}
 const d=input.localPhysical;if(d?.version!==1||!Array.isArray(d.fine)||d.fine.length!==localFine.length||!!d.skin!==!!localSkin)fail('Incomplete local physical input');
 const capture=new Set(),fines=new Map();
 for(const [i,f] of localFine.entries())if(f){
   if(!(seq>0&&d.fine[i]?.parent===true&&Object.keys(d.fine[i]).length===1)&&d.fine[i]!==accepted.fine[i])fail('Native fine material parent differs');
   capture.add(f.id);fines.set(f.id,()=>f);
 }else if(d.fine[i]!==null)fail('Unexpected fine material input');
 let contact;
 if(localSkin){
   const skin=d.skin,base=acceptedSkin;
   for(const key of ['p','prev','order'])if(!Object.hasOwn(skin,key)){
     if(!base)fail('Missing committed skin parent');
     skin[key]=key==='order'?base.order:base.p;add('counts','skinReferences');
   }
   if(typeof skin.p!=='string'||typeof skin.prev!=='string'||!skin.order)fail('Invalid physical skin reference');
   const order=skin.order,prior=preparedSkin;
   const sameOrder=prior&&prior.identity&&
     equalOrder(order.triangles,prior.order.triangles)&&equalOrder(order.edges,prior.order.edges);
   if(!sameOrder||prior.p!==skin.p||prior.prev!==skin.prev){
     preparedSkin=null;
     // The previous endpoint of a moving sweep is usually the exact
     // current endpoint of the prepared sweep. Copy it before overwriting
     // p, including when an earlier proposal was discarded.
     const n=localSkin.p.length,keepCurrent=prior?.p===skin.p;
     const keepPrevious=prior?.prev===skin.prev,shift=!keepPrevious&&prior?.p===skin.prev;
     const a=keepCurrent?null:decode(skin.p,n*3);
     const b=keepPrevious||shift?null:skin.p===skin.prev?a:decode(skin.prev,n*3);
     if(shift)add('counts','skinEndpointShifts');
     for(let i=0;i<n;i++){
       if(shift)localSkin.prev[i].copy(localSkin.p[i]);
       else if(b)localSkin.prev[i].fromArray(b,i*3);
       if(a)localSkin.p[i].fromArray(a,i*3);
     }
     localSkin.sweepRevision={};
     let identity=prior?.identity;
     if(!sameOrder){
       identity=measure('skinOrder',()=>stageKinematicOrder(localSkin,
         {version:1,topology:localSkin.orderTopology,triangles:order.triangles,edges:order.edges}));
     }else add('counts','skinOrderReuses');
     if(localSkin.signed)measure('orientation',()=>bindOrientedClosedSkin(localSkin));
     preparedSkin={p:skin.p,prev:skin.prev,order,identity,project:kinematicSurfaceProjector(localSkin,constraints)};
   }else add('counts','skinSweepReuses');
   contact=preparedSkin.project;
 }
 return {captureMaterialSubsteps:capture,deviceFineHistory:fines,compactDeviceFineHistory:!!d.compact,
         physicalContact:contact,physicalContactEachSweep:!!d.physicalContactEachSweep};
}
function localHistory(report){
 if(!localFine)return null;
 const components=(report.components??[report]).map(c=>({
   ids:c.ids??meshes.map(m=>m.id),
   rows:(c[acceptedMaterialSubsteps]??[]).map(r=>({seconds:r.seconds,from:r.from,to:r.to,rows:r.rows.map(m=>({id:m.id,p:m.p?geom(m):null}))})),
   fine:Array.from(c[acceptedFineHistory]??[],([id,v])=>({id,history:encode(v)}))}));
 const exact=new Map(components.flatMap(c=>c.fine.map(r=>[r.id,r.history])));
 // A native frame does not claim dense material authority when the
 // current physical trial falls back to raw CPU substep history. Return
 // control to the caller's existing exact local path in that case.
 if(localFine.some(d=>d&&!exact.has(d.id))){const e=new RangeError('Native dense material history unavailable');e.detail={accepted:false,reason:e.message};throw e;}
 return {components,fine:localFine.map(d=>d?exact.get(d.id):null)};
}
function rejectCandidate(q){
 identity(q);
 if(!localFine||!candidate||q.seq!==candidate.receipt.seq||q.inputHash!==candidate.receipt.inputHash||q.stateHash!==candidate.receipt.stateHash)fail('Stale local physical rejection');
 restore(meshes,accepted.meshes);restoreFine(accepted);shapeState=accepted.shapes;handleState=accepted.handles;seedInput=accepted.seedInput;candidate=null;
 return {kind:'rejected',protocol:PROTOCOL,epoch,kernel,assetHash,seq,stateHash:acceptedHash,bodyFrame};
}
let batchPending=null;
function batch(q){
 identity(q);
 if(localFine)fail("Dependent physical callbacks require colocated candidate acceptance");
 if(candidate||batchPending||q.seq!==seq+1||q.previousHash!==acceptedHash||typeof q.inputs!=='string'||hash(q.inputs)!==q.inputsHash)fail('Stale batch');
 const inputs=JSON.parse(q.inputs);
 if(!Array.isArray(inputs)||inputs.length<2||!inputs.every(x=>typeof x==='string'))fail('Invalid coherent interval plan');
 const initialHash=acceptedHash,fromSeq=seq+1,frames=[];let rejected=null;
 for(const text of inputs){
  const input=JSON.parse(text),inputHash=hash(text);
  try{
   const r=proposal({protocol:PROTOCOL,epoch,kernel,assetHash,seq:seq+1,previousHash:acceptedHash,input:text,inputHash});
   commit({protocol:PROTOCOL,epoch,kernel,assetHash,seq:r.seq,inputHash:r.inputHash,stateHash:r.stateHash});frames.push(r);
  }catch(e){
   if(!(e instanceof RangeError&&e.detail))throw e;
   // No failed trial affects the accepted prefix. Restore retained numerical
   // and input state before returning the exact first rejected event.
   restore(meshes,accepted.meshes);shapeState=accepted.shapes;handleState=accepted.handles;seedInput=accepted.seedInput;candidate=null;
   rejected={seq:seq+1,inputHash,bodyFrame:input.bodyFrame,report:{...e.detail,accepted:false}};break;
  }
 }
 batchPending={inputsHash:q.inputsHash,fromSeq,initialHash,seq,stateHash:acceptedHash,bodyFrame};
 return {kind:'batch-candidate',protocol:PROTOCOL,epoch,kernel,assetHash,...batchPending,frames,rejected,...(accelerator?{accelerator:accelerator.stats}:{})};
}
function batchCommit(q){
 identity(q);
 if(!batchPending||Object.entries(batchPending).some(([k,v])=>q[k]!==v))fail('Stale batch commit');
 const r={kind:'batch-committed',protocol:PROTOCOL,epoch,kernel,assetHash,...batchPending};batchPending=null;return r;
}
const checkpoint=()=>({protocol:PROTOCOL,kernel,assetHash,seq,bodyFrame,stateHash:acceptedHash,stateBytes:acceptedBytes.toString('base64')});
let deltaBuffer=Buffer.alloc(0);
function losslessDelta(b){
 const a=acceptedBytes;
 if(deltaBuffer.length<b.length){deltaBuffer=Buffer.allocUnsafe(b.length);add('counts','deltaAlloc');add('bytes','deltaAlloc',b.length);}
 const xor=deltaBuffer.subarray(0,b.length),n=Math.min(a.length,b.length);
 let i=0;
 if(!((a.byteOffset|b.byteOffset|xor.byteOffset)&3)){
   const count=Math.floor(n/4),av=new Uint32Array(a.buffer,a.byteOffset,count),bv=new Uint32Array(b.buffer,b.byteOffset,count),out=new Uint32Array(xor.buffer,xor.byteOffset,count);
   for(let j=0;j<count;j++)out[j]=av[j]^bv[j];
   i=count*4;
 }
 for(;i<n;i++)xor[i]=a[i]^b[i];
 if(i<b.length)b.copy(xor,i,i);
 add('bytes','canonical',b.length);
 return {baseHash:acceptedHash,length:b.length,codec:'xor-deflate-v1',data:measure('deflate',()=>deflateSync(xor,{level:localFine?1:-1}).toString('base64'))};
}
// On a colocated channel the parent checkpoint is already held and
// authenticated by both sides. Its exact quoted seed can be several MB.
// Keep the same canonical bytes, including JSON escaping and UTF-8 offsets.
// Only commit may change the range usable by the next proposal.
let acceptedSeed;
// savedOrder owns an immutable export for exactly one material order.
// Serialize its large nested index lists once. Dynamic mesh fields still
// use the original sorted JSON encoding, including numeric object keys.
const canonicalOrders=new WeakMap();
function canonicalMesh(row){
 const {contactOrder,contactEstimate,contactNodes,...rest}=row;
 if(!contactOrder)return stable(row);
 let packed=canonicalOrders.get(contactOrder);
 if(packed===undefined){packed=stable(contactOrder);canonicalOrders.set(contactOrder,packed);}
 else add('counts','canonicalOrderReuses');
 // Alphabetical field boundaries are fixed by snapshot().
 return stable({contactEstimate,contactNodes}).slice(0,-1)+',"contactOrder":'+packed+','+stable(rest).slice(1);
}
function localCheckpoint(state){
 const reusable=acceptedSeed&&accepted.seedInput===state.seedInput?acceptedSeed:null;
 const {seedInput,shapes,meshes,...before}=state;
 // Sorted state keys are fine, handles, meshes, seedInput, shapes.
 const prefix=Buffer.from(stable(before).slice(0,-1)+',"meshes":['+meshes.map(canonicalMesh).join(',')+'],"seedInput":');
 const tail=Buffer.from(',"shapes":'+stable(shapes)+'}');
 const seed=reusable?acceptedBytes.subarray(reusable.at,reusable.at+reusable.count):Buffer.from(stable(seedInput));
 const bytes=Buffer.concat([prefix,seed,tail]);
 return {bytes,seed:{at:prefix.length,count:seed.length},delta(){
   const literal=reusable?Buffer.concat([prefix,tail]):bytes;
   add('bytes','canonical',bytes.length);add('bytes','parentReference',bytes.length-literal.length);
   return {codec:'local-splice-v1',baseHash:acceptedHash,length:bytes.length,
     offset:reusable?.at??0,count:reusable?.count??0,at:reusable?prefix.length:0,data:literal.toString('base64')};
 }};
}
function proposal(q){
 identity(q);
 if(candidate||q.seq!==seq+1||q.previousHash!==acceptedHash||typeof q.input!=='string'||hash(q.input)!==q.inputHash)fail('Unaccepted or stale frame');
 const input=measure('parseInput',()=>JSON.parse(q.input));
 if(seq===0)seedInput=q.input;
 if(input.previousBodyFrame!==bodyFrame||typeof input.bodyFrame!=='string')fail('Body frame discontinuity');
 // Each request is a full contacting set for this session; only changed
 // environmental/handle inputs cross the network, not persistent mesh state.
 if(input.shapes!==undefined)shapeState=input.shapes;
 if(input.shapeUpdates!==undefined){
  shapeState=shapeState.slice();for(const u of input.shapeUpdates){if(!Number.isInteger(u.index)||u.index<0||u.index>=shapeState.length)fail('Invalid collider index');shapeState[u.index]=u.value;}
 }
 if(input.shapeDelta!==undefined){
  const map=new Map(shapeState.map(v=>[v.id,v]));for(const id of input.shapeDelta.remove??[])map.delete(id);
  for(const o of input.shapeDelta.upsert??[])map.set(o.id,o);shapeState=[...map.values()];
 }
 if(input.handles!==undefined)handleState=input.handles;
 const h=handles(handleState),s=measure('colliders',()=>shapes(shapeState)),dt=finite(input.dt??H);
 if(dt<=0)fail('Invalid accepted timestep');
 const options={dt,...Object.fromEntries(['passes','gravity','adaptive','preferIterations','strictLocalWork'].filter(k=>input[k]!==undefined).map(k=>[k,input[k]])),...measure('skinAndFine',()=>localOptions(input))};
 const prior=localFine&&accelerator?{...accelerator.stats}:null;
 const t=performance.now(),partition=input.localPhysical?.crossClock;
 let report;
 if(partition!=null){
   if(!localFine||!Number.isSafeInteger(partition)||partition<=0||partition>=meshes.length||s.length||h.length||asset.seams.length||localFine.some(Boolean)||localSkin)fail('Invalid colocated cross-clock partition');
   report=projectNativeCrossClock(meshes,partition,dt);
   if(!report)fail('Complete native cross-clock correction unavailable');
 }else report=measure('physics',()=>stepCloth(meshes,s,asset.seams,h,options));
 const computeMs=performance.now()-t;
 const numerical=prior?{scope:'worker-provisional-candidate',device:prior.device,protocol:prior.protocol,fallbackReasons:accelerator.stats.fallbackReasons,lastError:accelerator.stats.lastError,firstError:accelerator.stats.firstError,lastOuterRejection:accelerator.stats.lastOuterRejection,
   ...Object.fromEntries(['attempts','metalFullIntervals','deviceIntervals','portableIntervals','fallbacks','faults','nativeOuterProposals','nativeOuterSweeps','nativeOuterRejected','nativeOuterOrderingFallbacks','metalShellIntervals','nativeCrossClockCandidates'].map(k=>[k,(accelerator.stats[k]??0)-(prior[k]??0)]))}:null;

 if(!report.checked||report.rejected||report.accepted===false){const e=new RangeError('Physical step rejected');e.detail=report;throw e;}
 attachSkinProfile(numerical);
 const material=measure('material',()=>localHistory(report));
 const state={meshes:measure('snapshot',()=>snapshot(meshes)),shapes:shapeState,handles:handleState,seedInput,...(material?{fine:material.fine}:{})};
 const splice=localFine&&input.checkpoint===true&&q.localSplice===1;
 const packed=measure('canonical',()=>splice?localCheckpoint(state):{bytes:Buffer.from(stable(state))});
 const {bytes}=packed,stateHash=hash(bytes);
 const receipt={kind:'candidate',protocol:PROTOCOL,epoch,kernel,assetHash,seq:q.seq,previousHash:acceptedHash,inputHash:q.inputHash,
  bodyFrame:input.bodyFrame,stateHash,acceptedSeconds:partition!=null?0:dt,computeMs,report,...(material?{localMaterial:material.components,localNumerical:numerical,localReferences:1}:{}),stateDelta:measure('delta',()=>splice?packed.delta():losslessDelta(bytes)),
  sensory:meshes.map(m=>({reading:textileReading(m),contacts:Object.keys(m.contacts??{}),
   contactCounts:Object.fromEntries(Object.entries(m.contactNodes??{}).map(([k,v])=>[k,v.size]))})),
  handles:h.map(x=>({id:x.id,uv:x.uv,forceEstimateN:x.forceEstimateN,slipM:x.slipM,strain:x.strain})),
  seams:asset.seams.map(x=>({forceEstimateN:x.forceEstimateN,slipM:x.slipM,strain:x.strain}))};
 if(input.geometry)receipt.geometry=meshes.map((m,i)=>({id:m.id,xyzF64LE:state.meshes[i].p}));
 if(input.checkpoint&&!splice)receipt.checkpoint={protocol:PROTOCOL,kernel,assetHash,seq:q.seq,bodyFrame:input.bodyFrame,stateHash,stateBytes:measure('checkpoint',()=>bytes.toString('base64'))};
 // Neither the canonical buffer nor the pending proof is exposed by the
 // in-process dispatcher. A caller cannot mutate custody via the reply.
 candidate={state,bytes,seed:packed.seed,skin:input.localPhysical?.skin,receipt:{seq:q.seq,inputHash:q.inputHash,stateHash,bodyFrame:input.bodyFrame}};return receipt;
}
function commit(q){
 identity(q);
 if(!candidate||q.seq!==candidate.receipt.seq||q.inputHash!==candidate.receipt.inputHash||q.stateHash!==candidate.receipt.stateHash)fail('Stale commit');
 const r=candidate.receipt;if(hash(candidate.bytes)!==r.stateHash)fail("Committed checkpoint changed");
 restoreFine(candidate.state);accepted=candidate.state;acceptedBytes=candidate.bytes;acceptedSkin=candidate.skin;acceptedSeed=candidate.seed;acceptedHash=r.stateHash;seq=r.seq;bodyFrame=r.bodyFrame;candidate=null;
 return {kind:'committed',protocol:PROTOCOL,epoch,kernel,assetHash,seq,inputHash:r.inputHash,stateHash:acceptedHash,bodyFrame};
}
function view(q){
 identity(q);if(candidate||q.seq!==seq||q.stateHash!==acceptedHash)fail('Unaccepted view');
 return {kind:'geometry',protocol:PROTOCOL,epoch,kernel,assetHash,seq,stateHash:acceptedHash,bodyFrame,geometry:meshes.map(m=>({id:m.id,xyzF64LE:geom(m)}))};
}
// The fixed guard can invoke the actual same worker protocol in-process
// for a neutral native qualification. The operational CLI uses precisely
// this dispatcher; no alternative numerical path or caller code.
// Only the trusted Mac launcher requests these subinterval diagnostics.
// Do not consume a benchmark's own profile window or change a state hash.
function attachSkinProfile(numerical){
 if(numerical?.device!=='portable'||process.env.ROOM_PROFILE_SKIN_LOD!=='1')return;
 const p=numericalProfile()?.nativeHost;
 if(p?.skinLodEnabled!=null)numerical.skinLod={enabled:!!p.skinLodEnabled,sweeps:p.skinLodSweeps,
   inputs:p.skinLodInputs,leaves:p.skinLodLeaves,partitions:p.skinLodPartitions,
   prepareMs:p.skinLodPrepareNs/1e6,solveMs:p.skinLodSolveNs/1e6,host:p};
}
export function numericalProfile(){return accelerator?.profile?.()??null;}
export function dispatchSessionFrame(q){return measure(q.kind,()=>dispatch(q));}
function dispatch(q){
 let r;
  if(batchPending&&q.kind!=='batchCommit')fail('Unaccepted batch');
  switch(q.kind){case 'batch':r=batch(q);break;case 'batchCommit':r=batchCommit(q);break;case 'warm':if(asset)fail('Already initialized');if(q.asset!==undefined){if(typeof q.asset!=='string'||hash(q.asset)!==q.assetHash)fail('Prepared asset digest differs');validateAsset(JSON.parse(q.asset));primed=q.asset;}r={kind:'warm',protocol:PROTOCOL,nonce:q.nonce,...(primed?{assetHash:hash(primed)}:{})};break;case 'init':r=init(q);break;case 'propose':r=proposal(q);break;case 'commit':r=commit(q);break;case 'reject-local':r=rejectCandidate(q);break;case 'view':r=view(q);break;default:fail('Unknown session frame');}
 return r;
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 const io=createInterface({input:process.stdin,crlfDelay:Infinity,terminal:false});
 for await(const line of io){
  try{const result=dispatchSessionFrame(measure('wireParse',()=>JSON.parse(line)));process.stdout.write(measure('wireSerialize',()=>JSON.stringify(result))+'\n');}
  catch(e){
    const native=e instanceof RangeError&&e.detail?.nativeOuterRejected===true;
    const stats=accelerator?.stats;
    const numerical=native&&stats?{device:stats.device,protocol:stats.protocol,attempts:stats.attempts,nativeOuterRejected:stats.nativeOuterRejected,
      nativeOuterSweeps:stats.nativeOuterSweeps,nativeOuterProposals:stats.nativeOuterProposals,fallbacks:stats.fallbacks,faults:stats.faults,lastOuterRejection:stats.lastOuterRejection}:null;
    attachSkinProfile(numerical);
    process.stdout.write(JSON.stringify({kind:'error',reason:String(e.message),category:native?'native_physics_rejection':e instanceof RangeError&&e.detail?'physics_rejection':'transport',
      ...(native?{detail:e.detail,numerical}:{})})+'\n');break;
  }
 }
}
