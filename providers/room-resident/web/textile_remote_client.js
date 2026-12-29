// Authoritative renderer adapter. Nothing is applied until the complete
// contact-set result, body frame, and local ownership are all still valid.
import {V,pack} from './textile_mesh.js';
import {constraints,sweptBounds} from './textile_physics.js';
import {H,describeCollider} from './room_fabric.js';
import {exportContactOrder,importContactOrder,contactOrderIdentity,retainContactOrder} from './textile_contact.js';
// The renderer and worker must agree on every moving collider, constraint
// and solver option, even when the controls change during an observer yield.
export function localTextileOptions(options){
 return !!(options?.physicalContact||options?.physicalContactEachSweep||options?.trace||
   options?.profile||options?.validateEndpoint||options?.reconstruct||options?.globalPhysicalQuery);
}
function frameInput(meshes,row){
 const options=row.options??{},colliders=row.shapes.map(describeCollider),h=(row.handles??[]).map(link);
 if(localTextileOptions(options)||
    meshes.some(m=>m.worldStart||m.kinematicSurface)||colliders.some(x=>!x)||!safe(h)||!safe(colliders))
   throw Error('Unserializable complete contact plan');
 const settings={dt:options.dt??H,...Object.fromEntries(['passes','gravity','adaptive','preferIterations','strictLocalWork'].filter(k=>options[k]!==undefined).map(k=>[k,options[k]]))};
 return {settings,colliders,h,stamp:JSON.stringify([settings,colliders,h,options.sweepBreak])};
}
const decoder=new TextDecoder();
const littleEndian=new Uint8Array(new Uint16Array([1]).buffer)[0]===1;
// Keep base64 syntax checks on receipt. Older browsers and Node can
// decode directly into a single allocation without Array.from's iterator.
export function textileBytes(s){
 if(typeof Uint8Array.fromBase64==='function')return Uint8Array.fromBase64(s);
 const raw=atob(s),b=new Uint8Array(raw.length);
 for(let i=0;i<raw.length;i++)b[i]=raw.charCodeAt(i);
 return b;
}
export function textileCheckpoint(s){return JSON.parse(decoder.decode(textileBytes(s)));}
export function encodeTextileValues(a){
 const v=a instanceof Float64Array?a:new Float64Array(a);
 const b=new Uint8Array(v.buffer,v.byteOffset,v.byteLength);
 if(typeof b.toBase64==='function')return b.toBase64();
 if(globalThis.process?.versions?.node&&globalThis.Buffer?.from)
   return globalThis.Buffer.from(v.buffer,v.byteOffset,v.byteLength).toString('base64');
 let s='';
 for(let i=0;i<b.length;i+=8192)s+=String.fromCharCode(...b.subarray(i,i+8192));
 return btoa(s);
}
// Only the returned immutable string escapes. The staging array can be
// reused immediately, including for the previous pose of the same body.
export function encodeTextileVectors(rows,scratch={}){
 const n=rows.length*3;
 if(!scratch.xyz||scratch.xyz.length<n)scratch.xyz=new Float64Array(n);
 const a=scratch.xyz;
 for(let i=0;i<rows.length;i++){
   const p=rows[i],j=3*i;
   if(p.isVector3){a[j]=p.x;a[j+1]=p.y;a[j+2]=p.z;}
   else {const v=vec(p);if(v.length!==3)throw Error('Invalid physical vector');a.set(v,j);}
 }
 return encodeTextileValues(a.length===n?a:a.subarray(0,n));
}
export function textileValues(b){
 if(littleEndian&&b.byteOffset%8===0)return new Float64Array(b.buffer,b.byteOffset,b.byteLength/8);
 const v=new DataView(b.buffer,b.byteOffset,b.byteLength),a=new Float64Array(b.byteLength/8);
 for(let i=0;i<a.length;i++)a[i]=v.getFloat64(i*8,true);
 return a;
}
function f64(s,n){
 const b=textileBytes(s);if(b.byteLength!==8*n)throw Error('Invalid exact textile state size');
 const x=textileValues(b);
 for(let i=0;i<n;i++)if(!Number.isFinite(x[i]))throw Error('Invalid textile state');
 return x;
}
const vec=v=>v?.toArray?v.toArray():v;
const signed=v=>vec(v)?.map(x=>Object.is(x,-0)?'-0':x);
function link(h){
 const {owner,goal,origin,forceEstimateN,slipM,strain,...rest}=h;
 return {...rest,...(goal?{goal:signed(goal)}:{}),...(origin?{origin:signed(origin)}:{})};
}
function safe(value){
 if(value==null||typeof value==='string'||typeof value==='boolean'||typeof value==='number'&&Number.isFinite(value))return true;
 if(Array.isArray(value))return value.every(safe);
 return typeof value==='object'&&Object.getPrototypeOf(value)===Object.prototype&&Object.values(value).every(safe);
}
// Indexed by the ordered face list. Object-keyed maps cannot cross
// JSON directly. Preserve the physical UV and calibrated layer per face.
function chartData(m){
 if(!m.faceCharts)return;
 const layers=[],byLayer=new Map();
 const rows=m.faces.map(f=>{
   const chart=m.faceCharts.get(f);
   if(!chart)throw Error('Missing panel address');
   if(!byLayer.has(chart.material)){
     byLayer.set(chart.material,layers.length);layers.push(chart.material);
   }
   return [chart.panel,chart.uv,byLayer.get(chart.material)];
 });
 return {rows,layers,creases:[...(m.creases??[])]};
}
export function textileSessionAsset(meshes,seams,{localContactOnly=false}={}){
 const rows=meshes.map(m=>{
   const {worldStart,contactNodes,...raw}=pack(m);
   if(m.faceCharts){
     raw.sewnChart=chartData(m);delete raw.faceCharts;delete raw.creases;
   }
   if(worldStart&&(!localContactOnly||worldStart.length!==m.prev.length||worldStart.some((v,i)=>!v.equals(m.prev[i]))))throw Error('External kinematic sweep owns this mesh');
   return {...raw,contactNodes:contactNodes&&Object.fromEntries(Object.entries(contactNodes).map(([k,v])=>[k,[...v]]))};
 });
 const scratch={},xyz=rows=>encodeTextileVectors(rows,scratch);
 const numeric=meshes.map(m=>({p:xyz(m.p),prev:xyz(m.prev),uv:encodeTextileValues(m.uv.flat()),referenceP:m.referenceP?xyz(m.referenceP):null,strain:m.relaxedStrain?encodeTextileValues(m.relaxedStrain):null}));
 const a={meshes:rows,numeric,seams:seams.map(link),contactOrders:meshes.map(exportContactOrder)};
 if(!safe(a))throw Error('Nonportable numerical input');return a;
}
const asset=textileSessionAsset;
function signature(meshes,seams){
 return JSON.stringify([meshes.map(m=>[m.id,m.revision,m.material,m.fit,m.integration,m.faces,m.uv,m.referenceP?.map(vec),chartData(m)]),seams.map(link)]);
}
function sameOrder(a,b){
 if(a===null||b===null)return a===b;
 if(!Array.isArray(a)||!Array.isArray(b)||a.length!==b.length)return false;
 for(let i=0;i<a.length;i++)if(a[i]!==b[i])return false;
 return true;
}
// Retain only decoded numerical arrays from an adopted receipt. Never
// use pose identity or revision alone to infer that live state is equal.
export function textileParent(candidate){
 return candidate.map(({row,p,prev,strain,mesh,appliedOrderIdentity})=>({p,prev,strain,pKey:row.p,prevKey:row.prev,strainKey:row.strain,orderIdentity:appliedOrderIdentity&&contactOrderIdentity(mesh)===appliedOrderIdentity?appliedOrderIdentity:null}));
}
function matches(m,row,parent){
 if(m.id!==row.id||m.revision!==row.revision)return false;
 const n=m.p.length*3;
 const p=parent&&parent.pKey===row.p&&parent.p.length===n?parent.p:f64(row.p,n);
 const prev=parent&&parent.prevKey===row.prev&&parent.prev.length===n?parent.prev:f64(row.prev,n);
 for(let i=0;i<m.p.length;i++){
  const j=3*i;
  if(!Object.is(m.p[i].x,p[j])||!Object.is(m.p[i].y,p[j+1])||!Object.is(m.p[i].z,p[j+2])||
     !Object.is(m.prev[i].x,prev[j])||!Object.is(m.prev[i].y,prev[j+1])||!Object.is(m.prev[i].z,prev[j+2]))return false;
 }
 const count=m.faces.length*3;
 const q=row.strain===null?null:parent&&parent.strainKey===row.strain&&parent.strain?.length===count?parent.strain:f64(row.strain,count);
 if(!!m.relaxedStrain!==!!q||q&&m.relaxedStrain.length!==count)return false;
 if(q)for(let i=0;i<count;i++)if(!Object.is(q[i],m.relaxedStrain[i]))return false;
 if(!(row.contactOrder&&parent?.orderIdentity&&parent.orderIdentity===contactOrderIdentity(m))){
   const order=exportContactOrder(m);
   if(!!order!==!!row.contactOrder||order&&(!sameOrder(order.edges,row.contactOrder.edges)||
      !sameOrder(order.triangles,row.contactOrder.triangles)))return false;
 }
 return (m.stepSeconds??null)===row.stepSeconds&&(m.refinement??null)===row.refinement&&(m.refinementPhase??null)===row.refinementPhase;
}
function decoded(meshes,rows){
 if(rows.length!==meshes.length)throw Error('Complete contact set changed');
 return rows.map((r,i)=>{
  const m=meshes[i],n=m.p.length;if(r.id!==m.id||r.revision!==m.revision)throw Error('Mesh topology changed');
  return {mesh:m,row:r,p:f64(r.p,n*3),prev:f64(r.prev,n*3),start:f64(r.outerStart,n*3),strain:r.strain===null?null:f64(r.strain,m.faces.length*3)};
 });
}
function overlap(candidate,body){
 if(!body?.meshes.length||body.meshes.some(m=>m.rejection))return false;
 const bounds=body.meshes.map(m=>sweptBounds(m));
 for(const d of candidate){
  const {mesh:m,p,prev,start}=d,n=m.p.length;
  const shadow={...m,p:Array.from({length:n},(_,i)=>V().fromArray(p,3*i)),prev:Array.from({length:n},(_,i)=>V().fromArray(prev,3*i)),worldStart:Array.from({length:n},(_,i)=>V().fromArray(start,3*i))};
  const swept=sweptBounds(shadow);
  if(bounds.some(b=>b.intersectsBox(swept)))return true;
 }
 return false;
}
function assignLinks(live,receipts){
 if(live.length!==receipts.length)throw Error('Constraint count changed');
 for(let i=0;i<live.length;i++)for(const k of ['forceEstimateN','slipM','strain']){
  if(receipts[i][k]===undefined)delete live[i][k];else live[i][k]=receipts[i][k];
 }
}
function adopt(candidate,handles,seams,result,prior=candidate.map(d=>exportContactOrder(d.mesh)),retain=[],profile){
 if(handles.length!==result.handles.length||seams.length!==result.seams.length)throw Error('Constraint set changed');
 // The exact contact leaf-order import was qualified on the same topology.
 // Validate numerical arrays before any visible state mutation.
 let at=profile&&performance.now(),reused=0;
 try{for(let i=0;i<candidate.length;i++){
   const d=candidate[i];
   if(retain[i]&&retainContactOrder(d.mesh,retain[i]))reused++;
   else importContactOrder(d.mesh,constraints,d.row.contactOrder);
   d.appliedOrderIdentity=contactOrderIdentity(d.mesh);
 }}
 catch(e){for(let i=0;i<candidate.length;i++)importContactOrder(candidate[i].mesh,constraints,prior[i]);throw e;}
 if(profile){profile.orderImportMs=performance.now()-at;profile.orderReuseCount=reused;at=performance.now();}
 for(const d of candidate){
  const {mesh:m,row:r,p,prev,start,strain}=d,sh=constraints(m);
  for(let i=0;i<m.p.length;i++){m.p[i].fromArray(p,3*i);m.prev[i].fromArray(prev,3*i);}
  if(strain){m.relaxedStrain=Array.from(strain);for(let i=0;i<sh.tris.length;i++)for(let k=0;k<3;k++)sh.tris[i].q[k]=strain[3*i+k];}
  else delete m.relaxedStrain;
  for(const k of ['stepSeconds','refinement','refinementPhase','tension','contacts','contactEstimate']){
   if(r[k]===null)delete m[k];else m[k]=r[k];
  }
  if(r.contactNodes!==null)m.contactNodes=Object.fromEntries(Object.entries(r.contactNodes).map(([k,v])=>[k,new Set(v)]));else delete m.contactNodes;
  const outer=(sh.checkpoints??=[]).outer??=new Float64Array(m.p.length*6+sh.tris.length*3);
  for(let i=0;i<m.p.length;i++){
   const j=3*i,k=6*i;
   outer[k]=start[j];outer[k+1]=start[j+1];outer[k+2]=start[j+2];
  }
 }
 assignLinks(handles,result.handles);assignLinks(seams,result.seams);
 if(profile)profile.geometryAdoptMs=performance.now()-at;
}
// The physical frame budget is the solver's own dt, not a task name or
// fixed timing threshold. Evidence is per actual topology/constraint set.
// We amortize switching with measured warm/init/transfer cost and recent
// realized savings; unknown work starts local and explores only when its
// accumulated excess compute pays for a guarded warm worker.
export class AdaptiveTextilePlacement {
 constructor(){this.key=null;this.local=null;this.remote=null;this.credit=0;this.stayCredit=0;this.ready=false;this.warmMs=null;this.handoffMs=null;this.load=0;this.mode='local';}
 profile(key,dt){
  this.budget=1000*dt;
  if(key===this.key)return;
  this.key=key;this.local=null;this.remote=null;this.credit=0;this.stayCredit=0;this.mode='local';
 }
 localSample(cpuMs,wallMs){
  if(!Number.isFinite(cpuMs)||cpuMs<0||!Number.isFinite(wallMs))return;
  this.local={cpuMs,wallMs};
  const excess=Math.max(0,cpuMs-this.budget);
  this.credit=excess?this.credit+excess:0;
  this.mode='local';
 }
 warmed(r){
  this.ready=!!r.ready;if(Number.isFinite(r.warmMs))this.warmMs=r.warmMs;
  if(Number.isFinite(r.ownerLoad))this.load=Math.max(0,r.ownerLoad);
 }
 get cost(){return this.handoffMs??this.budget;}
 get prepareCost(){return this.ready?this.cost:Math.max(this.cost,this.warmMs??0);}
 get expensive(){return !!this.local&&this.local.cpuMs>this.budget;}
 get benefit(){
  if(!this.local||!this.remote)return 0;
  const r=this.remote,l=this.local;
  const predicted=r.wallMs-r.computeMs+l.cpuMs/Math.max(r.ratio,Number.EPSILON);
  // Batched numerical workers (including a local Metal peer) must win
  // on delivered physical time. Spare CPU alone cannot offset a WAN loss.
  if(r.batch||this.interactive)return l.wallMs-predicted;
  return l.cpuMs-r.cpuMs-Math.max(0,predicted-l.wallMs)/(1+this.load);
 }
 get prepare(){return this.expensive&&this.credit>=this.prepareCost&&(!this.remote||this.benefit>0);}
 get useRemote(){return this.mode==='remote'&&(!this.interactive||!this.remote||this.benefit>0)||(this.ready&&this.prepare);}
 remoteSample(metrics,ownerMs,wallMs,intervals=1){
  if(!metrics||!Number.isFinite(metrics.computeMs)||!Number.isFinite(metrics.wallMs))return;
  if(Number.isFinite(metrics.ownerLoad))this.load=Math.max(0,metrics.ownerLoad);
  if(Number.isFinite(metrics.handoffMs))this.handoffMs=metrics.handoffMs;
  // The first matching local/remote sample estimates relative solver speed;
  // subsequent remote compute changes estimate corresponding local work.
  const previous=this.remote,l=this.local,computeMs=metrics.computeMs/intervals;
  const ratio=previous?.ratio??(l?l.cpuMs/Math.max(computeMs,Number.EPSILON):1);
  const estimated=computeMs*ratio;
  this.local={cpuMs:estimated,wallMs:estimated*(l?.wallMs/Math.max(l?.cpuMs,Number.EPSILON)||1)};
  this.remote={ratio,batch:metrics.kind==='batch',cpuMs:((metrics.ownerCpuMs??0)+ownerMs)/intervals,wallMs:Math.max(computeMs,(wallMs-(metrics.handoffMs??0))/intervals),computeMs,bytesIn:metrics.bytesIn,bytesOut:metrics.bytesOut};
  this.mode='remote';this.ready=false;
  const loss=this.expensive?Math.max(0,-this.benefit):Math.max(0,this.remote.wallMs-this.local.wallMs,this.budget-estimated);
  this.stayCredit=loss?this.stayCredit+loss*intervals:0;
  if(this.stayCredit>=this.cost||!this.expensive){
   this.mode='local';this.credit=0;this.stayCredit=0;
  }
 }
 failed(){this.ready=false;this.mode='local';this.credit=0;this.stayCredit=0;this.remote=null;}
}
export class RemoteTextileDriver {
 #parent=null;
 constructor(request,observe,{adaptive=false}={}){this.request=request;this.observe=observe;this.session=null;this.last=null;this.retryAt=0;this.counter=0;this.policy=adaptive?new AdaptiveTextilePlacement():null;this.preparing=null;this.prepareAt=0;this.preparationGeneration=0;this.warmRequested=false;}
 select(meshes,seams,handles,options,owner){
  if(!this.policy)return true;
  this.lastOwner=owner;this.policy.interactive=!!owner.interactive;this.portable=!(localTextileOptions(options)||meshes.some(m=>m.worldStart||m.kinematicSurface));
  const key=JSON.stringify([meshes.map(m=>[m.id,m.revision,m.p.length,m.faces.length]),seams.length,handles.length]);
  const old=this.policy.key;this.policy.profile(key,options?.dt??1/45);
  if(!this.portable){this.invalidate();return false;}
  if(old!==key&&this.session)this.invalidate();
  if(this.policy.useRemote&&performance.now()>=this.retryAt)return true;
  if(this.session)this.invalidate(true);
  this.prepare(owner,meshes,seams);
  return false;
 }
 prepare(owner,meshes,seams){
  if(!this.portable||!this.policy?.prepare||this.policy.ready||this.preparing||performance.now()<this.prepareAt)return;
  const begin=performance.now(),generation=this.preparationGeneration;
  let prime;
  if(!this.primeSent&&meshes)try{prime=asset(meshes,seams);this.primeSent=true;}catch{}
  this.warmRequested=true;this.preparing=this.request({kind:'prepare',session:'adaptive-placement',owner,...(prime?{asset:prime}:{})}).then(r=>{
   if(generation!==this.preparationGeneration)return;
   this.policy.warmed(r);
   // Poll no more frequently than observed preparation/HTTP duration.
   this.prepareAt=performance.now()+Math.max(this.policy.budget,r.retryAfterMs??0,r.warmMs??0,performance.now()-begin);
  }).catch(()=>{this.primeSent=false;this.prepareAt=performance.now()+Math.max(this.policy.cost,performance.now()-begin);}).finally(()=>{this.preparing=null;});
 }
 localSample(cpuMs,wallMs,owner,meshes,seams){
  if(!this.policy)return;
  this.policy.localSample(cpuMs,wallMs);
  if((!this.portable||!this.policy.expensive)&&(this.warmRequested||this.preparing||this.policy.ready)){
   this.preparationGeneration++;this.policy.ready=false;this.primeSent=false;this.warmRequested=false;
   void this.request({kind:'cancel-prepare',session:'adaptive-placement',owner}).catch(()=>{});
  }else this.prepare(owner,meshes,seams);
  this.observe?.({mode:'local',reason:'Measured adaptive placement',placement:{cpuMs,wallMs,frameBudgetMs:this.policy.budget,warmReady:this.policy.ready,estimatedBenefitMs:this.policy.benefit}});
 }
 invalidate(preserveWarm=false){
  this.#parent=null;
  if(!preserveWarm&&this.policy&&(this.warmRequested||this.preparing||this.policy.ready)&&this.lastOwner){this.preparationGeneration++;this.policy.ready=false;this.primeSent=false;this.warmRequested=false;void this.request({kind:'cancel-prepare',session:'adaptive-placement',owner:this.lastOwner}).catch(()=>{});}
  if(!preserveWarm&&this.policy?.mode==='remote')this.policy.failed();
  const key=this.session;this.session=null;this.unread=false;this.seq=0;this.last=null;this.shapes=null;this.handles=null;this.sig=null;this.hash=null;
  if(key)void this.request({kind:'close',session:key}).catch(()=>{});
 }
 async proposeBatch(meshes,plan,seams,owner,baseClock){
  if(plan.length<2||performance.now()<this.retryAt)return null;
  const start=performance.now();
  let sig;
  try{sig=signature(meshes,seams);}catch{this.invalidate();return null;}
  if(this.unread||this.sig!==sig||this.last&&(!this.last.length||this.last.length!==meshes.length||meshes.some((m,i)=>!matches(m,this.last[i],this.#parent?.[i]))))this.invalidate(true);
  let initial;const base=this.session?this.bodyFrame:JSON.stringify([owner.roomRevision,owner.physicalEpoch,owner.actionId,'origin']);
  if(!this.session){try{initial=textileSessionAsset(meshes,seams);}catch{this.invalidate();return null;}this.session=crypto.randomUUID();}
  // Starting another plan with unconsumed rows must re-open from the
  // renderer's last adopted prefix. The host may have computed farther.
  this.unread=true;
  const ownerStamp=JSON.stringify(owner),startSeq=this.seq??0;
  const parent=this.last??initial.meshes.map((m,i)=>({id:m.id,revision:m.revision,...initial.numeric[i],
    contactOrder:initial.contactOrders[i],stepSeconds:m.stepSeconds??null,
    refinement:m.refinement??null,refinementPhase:m.refinementPhase??null}));
  const key=this.session,plans=[],inputs=[];let oldShapes=this.shapes,oldHandles=this.handles;
  try{
   for(const row of plan){
    const {colliders,h,stamp,settings}=frameInput(meshes,row);
    const bodyFrame=JSON.stringify([owner.roomRevision,owner.physicalEpoch,owner.actionId,owner.physicalElapsed,++this.counter]);
    const input={bodyFrame,...settings};
    if(!oldShapes||oldShapes.length!==colliders.length)input.shapes=colliders;
    else{const changes=colliders.flatMap((v,i)=>JSON.stringify(v)===JSON.stringify(oldShapes[i])?[]:[{index:i,value:v}]);if(changes.length)input.shapeUpdates=changes;}
    if(JSON.stringify(h)!==JSON.stringify(oldHandles))input.handles=h;
    inputs.push(input);plans.push({colliders,h,stamp,bodyFrame});oldShapes=colliders;oldHandles=h;
   }
   const encoded=performance.now()-start;
   const pending=this.request({kind:'batch',session:key,owner,previousBodyFrame:base,previousHash:this.hash??null,inputs,baseClock,...(initial?{asset:initial}:{}),...(this.policy?{adaptive:true}:{})});
   const requestCpu=performance.now()-start-encoded,result=await pending,received=performance.now();
   if(this.session!==key)return null;
   if(result.session!==key||!Array.isArray(result.frames)||result.frames.length>plan.length||
      (result.frames.length<plan.length)!==!!result.rejected||result.seq!==startSeq+result.frames.length)
     throw Error(result.reason??'Superseded numerical batch');
   const rows=result.frames.map((frame,i)=>{
    if(frame.bodyFrame!==plans[i].bodyFrame||frame.seq!==startSeq+i+1||!frame.checkpoint||
       frame.report?.accepted===false||!frame.report?.checked||frame.report?.rejected||
       frame.acceptedSeconds!==inputs[i].dt||frame.handles?.length!==plans[i].h.length||
       frame.seams?.length!==seams.length)throw Error('Physical plan receipt differs');
    const state=textileCheckpoint(frame.checkpoint.stateBytes);
    return {frame,state,d:decoded(meshes,state.meshes),...plans[i]};
   });
   if(rows.length&&(result.stateHash!==rows.at(-1).frame.stateHash||result.bodyFrame!==rows.at(-1).frame.bodyFrame))throw Error('Batch state identity differs');
   if(result.rejected&&(result.rejected.report?.accepted!==false||result.rejected.seq!==result.seq+1||result.rejected.bodyFrame!==plans[rows.length]?.bodyFrame))throw Error('Rejected plan identity differs');
   let next=0,cpu=performance.now()-received,rejectionApplied=false;
   const reject=reason=>{if(this.session!==key)return null;this.invalidate();this.policy?.failed();this.observe?.({mode:'local',reason});return null;};
   return {length:rows.length+Number(!!result.rejected),accepted:rows.length,
    validate:(body)=>this.session===key&&!rows.some(x=>overlap(x.d,body)),
    apply:(i,live,body)=>{
     if(this.session!==key||i!==next||!plans[i])return reject('Superseded numerical batch adoption');
     const t=performance.now(),row=rows[i],prior=i?rows[i-1].state.meshes:parent;
     const current=live??{...plan[i],meshes,seams};
     try{
      if(JSON.stringify(owner)!==ownerStamp||current.meshes.length!==meshes.length||
         current.meshes.some((m,j)=>m!==meshes[j]||!matches(m,prior[j],this.#parent?.[j]))||
         signature(current.meshes,current.seams)!==sig||frameInput(meshes,current).stamp!==plans[i].stamp)
        return reject('Physical input changed before adoption');
      if(i===rows.length&&result.rejected){rejectionApplied=true;const report=result.rejected.report;reject('Physical interval rejected');return report;}
      if(!row||overlap(row.d,body))return reject('Complete contact set changed before adoption');
      adopt(row.d,current.handles??[],current.seams,row.frame);
     }catch(e){return reject(e.message);}
     this.#parent=textileParent(row.d);
     cpu+=performance.now()-t;next++;
     this.seq=row.frame.seq;this.last=row.state.meshes;this.sig=sig;this.shapes=row.colliders;this.handles=row.h;this.hash=row.frame.stateHash;this.bodyFrame=row.bodyFrame;
     if(next===rows.length){
      this.unread=!!result.rejected;this.primeSent=false;this.warmRequested=false;this.policy?.remoteSample(result.metrics,encoded+requestCpu+cpu,performance.now()-start,Math.max(1,rows.length));
      this.observe?.({mode:result.mode,session:key,seq:result.seq,stateHash:result.stateHash,acceptedSeconds:result.acceptedSeconds,metrics:result.metrics,
        placement:this.policy&&{mode:this.policy.mode,estimatedLocalMs:this.policy.local?.cpuMs,estimatedBenefitMs:this.policy.benefit,warmMs:this.policy.warmMs,handoffMs:this.policy.handoffMs}});
     }
     return row.frame.report;
    },
    finalize:(materialClock)=>{
     if(!baseClock||!next&&!rejectionApplied)return Promise.resolve(null);
     const last=next?rows[next-1].frame:result.initial;
     return this.request({kind:'batch-accepted',session:key,owner,seq:last.seq,stateHash:last.stateHash,acceptedIntervals:next,rejectedApplied:rejectionApplied,materialClock}).catch(()=>null);
    },
    reject:()=>reject('Room and wardrobe share swept contact; solve together locally')
   };
  }catch(e){if(this.session===key){this.invalidate();this.policy?.failed();this.observe?.({mode:'local',reason:e.message});}return null;}
 }
}

// Shared exact numerical state custody for the separate COLOCATED
// physical callback path. No change to remote batch admission.
export {signature as textileSessionSignature,matches as matchesTextileSession,
        decoded as decodeTextileSession,adopt as adoptTextileSession};
