// Authoritative renderer adapter. Nothing is applied until the complete
// contact-set result, body frame, and local ownership are all still valid.
import {V,pack} from './textile_mesh.js';
import {constraints,sweptBounds,sweepStart} from './textile_physics.js';
import {describeCollider} from './room_fabric.js';
import {exportContactOrder,importContactOrder} from './textile_contact.js';
const decoder=new TextDecoder();
function bytes(s){return Uint8Array.from(atob(s),c=>c.charCodeAt(0));}
function encode(a){const b=new Uint8Array(new Float64Array(a).buffer);let s='';for(let i=0;i<b.length;i+=8192)s+=String.fromCharCode(...b.subarray(i,i+8192));return btoa(s);}
function f64(s,n){
 const b=bytes(s);if(b.byteLength!==8*n)throw Error('Invalid exact textile state size');
 const v=new DataView(b.buffer);const x=Float64Array.from({length:n},(_,i)=>v.getFloat64(i*8,true));
 if(!x.every(Number.isFinite))throw Error('Invalid textile state');return x;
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
function asset(meshes,seams){
 const rows=meshes.map(m=>{
   const {worldStart,contactNodes,...raw}=pack(m);
   if(worldStart)throw Error('External kinematic sweep owns this mesh');
   return {...raw,contactNodes:contactNodes&&Object.fromEntries(Object.entries(contactNodes).map(([k,v])=>[k,[...v]]))};
 });
 const numeric=meshes.map(m=>({p:encode(m.p.flatMap(vec)),prev:encode(m.prev.flatMap(vec)),uv:encode(m.uv.flat()),referenceP:m.referenceP?encode(m.referenceP.flatMap(vec)):null,strain:m.relaxedStrain?encode(m.relaxedStrain):null}));
 const a={meshes:rows,numeric,seams:seams.map(link),contactOrders:meshes.map(exportContactOrder)};
 if(!safe(a))throw Error('Nonportable numerical input');return a;
}
function signature(meshes,seams){
 return JSON.stringify([meshes.map(m=>[m.id,m.revision,m.material,m.fit,m.integration,m.faces,m.uv,m.referenceP?.map(vec)]),seams.map(link)]);
}
function matches(m,row){
 if(m.id!==row.id||m.revision!==row.revision)return false;
 const p=f64(row.p,m.p.length*3),prev=f64(row.prev,m.p.length*3);
 for(let i=0;i<m.p.length;i++){
  const j=3*i;if(m.p[i].x!==p[j]||m.p[i].y!==p[j+1]||m.p[i].z!==p[j+2]||m.prev[i].x!==prev[j]||m.prev[i].y!==prev[j+1]||m.prev[i].z!==prev[j+2])return false;
 }
 const q=row.strain===null?null:f64(row.strain,m.faces.length*3);
 if(!!m.relaxedStrain!==!!q||q&&q.some((v,i)=>v!==m.relaxedStrain[i]))return false;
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
  if(bounds.some(b=>b.intersectsBox(sweptBounds(shadow))))return true;
 }
 return false;
}
function assignLinks(live,receipts){
 if(live.length!==receipts.length)throw Error('Constraint count changed');
 for(let i=0;i<live.length;i++)for(const k of ['forceEstimateN','slipM','strain']){
  if(receipts[i][k]===undefined)delete live[i][k];else live[i][k]=receipts[i][k];
 }
}
function adopt(candidate,handles,seams,result){
 if(handles.length!==result.handles.length||seams.length!==result.seams.length)throw Error('Constraint set changed');
 // The exact contact leaf-order import was qualified on the same topology.
 // Validate numerical arrays before any visible state mutation.
 const prior=candidate.map(d=>exportContactOrder(d.mesh));
 try{for(const d of candidate)importContactOrder(d.mesh,constraints,d.row.contactOrder);}
 catch(e){for(let i=0;i<candidate.length;i++)importContactOrder(candidate[i].mesh,constraints,prior[i]);throw e;}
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
  for(let i=0;i<m.p.length;i++)outer.set(start.subarray(3*i,3*i+3),6*i);
 }
 assignLinks(handles,result.handles);assignLinks(seams,result.seams);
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
  return l.cpuMs-r.cpuMs-Math.max(0,predicted-l.wallMs)/(1+this.load);
 }
 get prepare(){return this.expensive&&this.credit>=this.prepareCost&&(!this.remote||this.benefit>0);}
 get useRemote(){return this.mode==='remote'||(this.ready&&this.prepare);}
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
  this.remote={ratio,cpuMs:((metrics.ownerCpuMs??0)+ownerMs)/intervals,wallMs:Math.max(computeMs,(wallMs-(metrics.handoffMs??0))/intervals),computeMs,bytesIn:metrics.bytesIn,bytesOut:metrics.bytesOut};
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
 constructor(request,observe,{adaptive=false}={}){this.request=request;this.observe=observe;this.session=null;this.last=null;this.retryAt=0;this.counter=0;this.policy=adaptive?new AdaptiveTextilePlacement():null;this.preparing=null;this.prepareAt=0;this.preparationGeneration=0;this.warmRequested=false;}
 select(meshes,seams,handles,options,owner){
  if(!this.policy)return true;
  this.lastOwner=owner;this.portable=!(options?.physicalContact||options?.physicalContactEachSweep||options?.trace||options?.profile||meshes.some(m=>m.worldStart||m.kinematicSurface));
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
  if(!preserveWarm&&this.policy&&(this.warmRequested||this.preparing||this.policy.ready)&&this.lastOwner){this.preparationGeneration++;this.policy.ready=false;this.primeSent=false;this.warmRequested=false;void this.request({kind:'cancel-prepare',session:'adaptive-placement',owner:this.lastOwner}).catch(()=>{});}
  if(!preserveWarm&&this.policy?.mode==='remote')this.policy.failed();
  const key=this.session;this.session=null;this.last=null;this.shapes=null;this.handles=null;this.sig=null;this.hash=null;
  if(key)void this.request({kind:'close',session:key}).catch(()=>{});
 }
 async proposeBatch(meshes,plan,seams,owner){
  if(plan.length<2||performance.now()<this.retryAt)return null;
  const start=performance.now();
  let sig;
  try{sig=signature(meshes,seams);}catch{this.invalidate();return null;}
  if(this.sig!==sig||this.last&&(!this.last.length||this.last.length!==meshes.length||meshes.some((m,i)=>!matches(m,this.last[i]))))this.invalidate(true);
  let initial;const base=this.session?this.bodyFrame:JSON.stringify([owner.roomRevision,owner.physicalEpoch,owner.actionId,'origin']);
  if(!this.session){try{initial=asset(meshes,seams);}catch{this.invalidate();return null;}this.session=crypto.randomUUID();}
  const key=this.session,plans=[],inputs=[];let oldShapes=this.shapes,oldHandles=this.handles;
  try{
   for(const row of plan){
    const options=row.options??{},colliders=row.shapes.map(describeCollider),h=(row.handles??[]).map(link);
    if(options.physicalContact||options.physicalContactEachSweep||options.trace||options.profile||meshes.some(m=>m.worldStart||m.kinematicSurface)||colliders.some(x=>!x)||!safe(h)||!safe(colliders))throw Error('Unserializable complete contact plan');
    const bodyFrame=JSON.stringify([owner.roomRevision,owner.physicalEpoch,owner.actionId,owner.physicalElapsed,++this.counter]);
    const input={bodyFrame,...Object.fromEntries(['dt','passes','gravity','adaptive','preferIterations'].filter(k=>options[k]!==undefined).map(k=>[k,options[k]]))};
    if(!oldShapes||oldShapes.length!==colliders.length)input.shapes=colliders;
    else{const changes=colliders.flatMap((v,i)=>JSON.stringify(v)===JSON.stringify(oldShapes[i])?[]:[{index:i,value:v}]);if(changes.length)input.shapeUpdates=changes;}
    if(JSON.stringify(h)!==JSON.stringify(oldHandles))input.handles=h;
    inputs.push(input);plans.push({colliders,h,handles:row.handles??[],bodyFrame});oldShapes=colliders;oldHandles=h;
   }
   const encoded=performance.now()-start;
   const pending=this.request({kind:'batch',session:key,owner,previousBodyFrame:base,previousHash:this.hash??null,inputs,...(initial?{asset:initial}:{}),...(this.policy?{adaptive:true}:{})});
   const requestCpu=performance.now()-start-encoded,result=await pending,received=performance.now();
   if(this.session!==key||result.session!==key||!Array.isArray(result.frames)||result.frames.length>plan.length||result.frames.length<plan.length&&!result.rejected)throw Error(result.reason??'Superseded numerical batch');
   const rows=result.frames.map((frame,i)=>{
    if(frame.bodyFrame!==plans[i].bodyFrame||!frame.checkpoint)throw Error('Physical plan receipt differs');
    const state=JSON.parse(decoder.decode(bytes(frame.checkpoint.stateBytes)));
    return {frame,state,d:decoded(meshes,state.meshes),...plans[i]};
   });
   if(rows.length&&result.stateHash!==rows.at(-1).frame.stateHash)throw Error('Batch state identity differs');
   if(result.rejected&&result.rejected.bodyFrame!==plans[rows.length]?.bodyFrame)throw Error('Rejected plan identity differs');
   let next=0,cpu=performance.now()-received;
   const reject=reason=>{this.invalidate();this.policy?.failed();this.observe?.({mode:'local',reason});return null;};
   return {length:rows.length+Number(!!result.rejected),accepted:rows.length,
    validate:(body)=>this.session===key&&!rows.some(x=>overlap(x.d,body)),
    apply:(i)=>{
     if(this.session!==key||i!==next)return reject('Superseded numerical batch adoption');
     if(i===rows.length&&result.rejected){next++;const report=result.rejected.report;reject('Physical interval rejected');return report;}
     const row=rows[i];if(!row)return reject('Missing physical interval receipt');
     const t=performance.now();try{adopt(row.d,row.handles,seams,row.frame);}catch(e){return reject(e.message);}
     cpu+=performance.now()-t;next++;
     this.last=row.state.meshes;this.sig=sig;this.shapes=row.colliders;this.handles=row.h;this.hash=row.frame.stateHash;this.bodyFrame=row.bodyFrame;
     if(next===rows.length){
      this.primeSent=false;this.warmRequested=false;this.policy?.remoteSample(result.metrics,encoded+requestCpu+cpu,performance.now()-start,Math.max(1,rows.length));
      this.observe?.({mode:result.mode,session:key,seq:result.seq,stateHash:result.stateHash,acceptedSeconds:result.acceptedSeconds,metrics:result.metrics,
        placement:this.policy&&{mode:this.policy.mode,estimatedLocalMs:this.policy.local?.cpuMs,estimatedBenefitMs:this.policy.benefit,warmMs:this.policy.warmMs,handoffMs:this.policy.handoffMs}});
     }
     return row.frame.report;
    },
    reject:()=>reject('Room and wardrobe share swept contact; solve together locally')
   };
  }catch(e){this.invalidate();this.policy?.failed();this.observe?.({mode:'local',reason:e.message});return null;}
 }
 async propose(meshes,shapes,seams,handles,options,owner){
  if(performance.now()<this.retryAt)return null;
  const started=performance.now();
  if(options?.physicalContact||options?.physicalContactEachSweep||options?.trace||options?.profile||meshes.some(m=>m.worldStart||m.kinematicSurface)){
   this.invalidate();this.observe?.({mode:'local',reason:'Complete contact set has local numerical callbacks'});return null;
  }
  const colliders=shapes.map(describeCollider);
  if(colliders.some(x=>!x)){this.invalidate();this.observe?.({mode:'local',reason:'Unserializable collider'});return null;}
  const h=handles.map(link);if(!safe(h)||!safe(colliders)){this.invalidate();return null;}
  let sig;
  try{sig=signature(meshes,seams);}catch{this.invalidate();return null;}
  if(this.sig!==sig||this.last&&(!this.last.length||this.last.length!==meshes.length||meshes.some((m,i)=>!matches(m,this.last[i]))))this.invalidate(true);
  const base=this.session?this.bodyFrame:JSON.stringify([owner.roomRevision,owner.physicalEpoch,owner.actionId,'origin']);
  const bodyFrame=JSON.stringify([owner.roomRevision,owner.physicalEpoch,owner.actionId,owner.physicalElapsed,++this.counter]);
  const input={bodyFrame,...Object.fromEntries(['dt','passes','gravity','adaptive','preferIterations'].filter(k=>options?.[k]!==undefined).map(k=>[k,options[k]]))};
  if(!this.shapes||this.shapes.length!==colliders.length)input.shapes=colliders;
  else{
   const changes=colliders.flatMap((v,i)=>JSON.stringify(v)===JSON.stringify(this.shapes[i])?[]:[{index:i,value:v}]);
   if(changes.length)input.shapeUpdates=changes;
  }
  if(JSON.stringify(h)!==JSON.stringify(this.handles))input.handles=h;
  let initial;
  if(!this.session){try{initial=asset(meshes,seams);}catch(e){this.observe?.({mode:'local',reason:e.message});return null;}this.session=crypto.randomUUID();}
  const key=this.session;
  try{
   const encodeMs=performance.now()-started;
   const pending=this.request({kind:'step',session:key,owner,previousBodyFrame:base,previousHash:this.hash??null,input,...(initial?{asset:initial}:{}),...(this.policy?{adaptive:true}:{})});
   const requestCpuMs=performance.now()-started-encodeMs,result=await pending;
   const received=performance.now();
   if(this.session!==key||!result.checkpoint||result.session!==key||result.bodyFrame!==bodyFrame){
    this.invalidate();this.policy?.failed();this.retryAt=performance.now()+1000*(result.retryAfter??0);this.observe?.({mode:'local',reason:result.reason??'Superseded numerical session'});return null;
   }
   const state=JSON.parse(decoder.decode(bytes(result.checkpoint.stateBytes)));
   const d=decoded(meshes,state.meshes);
   return {result,state,d,sig,colliders,h,key,bodyFrame,adopt:(body)=>{
    if(this.session!==key||overlap(d,body)){this.invalidate();this.observe?.({mode:'local',reason:'Room and wardrobe share swept contact; solve together locally'});return null;}
    try{adopt(d,handles,seams,result);}catch(e){this.invalidate();this.observe?.({mode:'local',reason:e.message});return null;}
    this.last=state.meshes;this.sig=sig;this.shapes=colliders;this.handles=h;this.hash=result.stateHash;this.bodyFrame=bodyFrame;
    this.primeSent=false;this.warmRequested=false;this.policy?.remoteSample(result.metrics,encodeMs+requestCpuMs+performance.now()-received,performance.now()-started);
    this.observe?.({mode:result.mode,session:key,seq:result.seq,stateHash:result.stateHash,acceptedSeconds:result.acceptedSeconds,metrics:result.metrics,placement:this.policy&&{mode:this.policy.mode,estimatedLocalMs:this.policy.local?.cpuMs,estimatedBenefitMs:this.policy.benefit,warmMs:this.policy.warmMs,handoffMs:this.policy.handoffMs}});
    return result.report;
   }};
  }catch(e){this.invalidate();this.policy?.failed();this.observe?.({mode:'local',reason:e.message});return null;}
 }
}
