// Colocated execution only. No arbitrary source code or closures are
// serialized. The exact native skin projector is reconstructed on the
// numerical host; the caller's independent endpoint callback is NOT
// delegated or replaced. It still owns acceptance of the trial.
import {textileSessionAsset} from './textile_remote_client.js';
import {deviceOccupancy,encodeOccupancy} from './textile_occupancy.js';
import {deviceSurfaceFor} from './textile_kinematic_surface.js';
import {describeCollider,H} from './room_fabric.js';
const vec=v=>v?.toArray?v.toArray():v,signed=v=>vec(v)?.map(x=>Object.is(x,-0)?'-0':x);
export function physicalBytes(a){
 const b=new Uint8Array(new Float64Array(a).buffer);let s='';
 for(let i=0;i<b.length;i+=8192)s+=String.fromCharCode(...b.subarray(i,i+8192));return btoa(s);
}
export function physicalValues(s,n){
 const b=Uint8Array.from(atob(s),c=>c.charCodeAt(0));if(b.byteLength!==8*n)throw Error('Invalid exact physical state length');
 const d=new DataView(b.buffer),v=Float64Array.from({length:n},(_,i)=>d.getFloat64(i*8,true));
 if(!v.every(Number.isFinite))throw Error('Nonfinite exact physical state');return v;
}
function skin(meshes,options){
 if(!options.physicalContact)return null;
 const rows=meshes.map(m=>deviceSurfaceFor(options.physicalContact,0,1,m,!!options.physicalContactEachSweep));
 if(rows.some(r=>!r)||rows.some(r=>r.body!==rows[0].body||r.signed!==rows[0].signed))
   throw Error('Nondeclarative or inconsistent complete physical surface');
 return rows[0];
}
function fine(meshes,options){
 return meshes.map(m=>{
   if(!options.captureMaterialSubsteps?.has(m.id))return null;
   const source=options.deviceFineHistory?.get(m.id),d=typeof source==='function'?source():source;
   if(!d?.initial||!d.dense||!Array.isArray(d.rows))throw Error('Missing exact dense native material descriptor');
   return d;
 });
}
export function localPhysicalAsset(meshes,seams,options){
 if(options.reconstruct||options.globalPhysicalQuery)throw Error('Distinct undelegated contact metric');
 const result=textileSessionAsset(meshes,seams,{localContactOnly:options.crossClock!=null}),s=skin(meshes,options),f=fine(meshes,options);
 result.localPhysical={version:1,skin:s?{id:s.body.id,vertices:s.body.p.length,faces:s.body.faces,material:s.body.material,signed:!!s.signed,orderTopology:s.order.topology}:null,
   fine:f.map((d,i)=>d?{id:meshes[i].id,dense:textileSessionAsset([d.dense],[]),initial:physicalBytes(d.initial),rows:d.rows.map(r=>({dense:r.dense,f:Array.from(r.f),weights:Array.from(r.weights,x=>Object.is(x,-0)?'-0':x),detail:Array.from(r.detail,x=>Object.is(x,-0)?'-0':x)}))}:null)};
 return result;
}
export function localPhysicalInput(meshes,shapes,handles,options,bodyFrame){
 if(options.reconstruct||options.globalPhysicalQuery)throw Error('Distinct undelegated contact metric');
 const s=skin(meshes,options),f=fine(meshes,options),colliders=shapes.map(shape=>{const d=deviceOccupancy(shape);return d?encodeOccupancy(d):describeCollider(shape);});
 if(colliders.some(x=>!x))throw Error('Nondeclarative local physical collider');
 const h=handles.map(({owner,goal,origin,forceEstimateN,slipM,strain,...rest})=>({...rest,...(goal?{goal:signed(goal)}:{}),...(origin?{origin:signed(origin)}:{})}));
 const settings={dt:options.dt??H,...Object.fromEntries(['passes','gravity','adaptive','preferIterations'].filter(k=>options[k]!==undefined).map(k=>[k,options[k]]))};
 return {bodyFrame,...settings,shapes:colliders,handles:h,localPhysical:{version:1,
   skin:s?{p:physicalBytes(s.body.p.flatMap(vec)),prev:physicalBytes(s.body.prev.flatMap(vec)),order:{triangles:s.order.triangles,edges:s.order.edges}}:null,
   crossClock:options.crossClock??null,physicalContactEachSweep:!!options.physicalContactEachSweep,compact:!!options.compactDeviceFineHistory,
   fine:f.map(d=>d?physicalBytes(d.initial):null)}};
}

// The existing session geometry decoder/writeback remains the only
// implementation of numerical checkpoint adoption.
import {V} from './textile_mesh.js';
import {constraints,acceptedMaterialSubsteps,acceptedFineHistory} from './textile_physics.js';
import {exportContactOrder,importContactOrder} from './textile_contact.js';
import {textileSessionSignature,matchesTextileSession,decodeTextileSession,adoptTextileSession} from './textile_remote_client.js';
const unbytes=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
function localReport(receipt,meshes){
 const r=receipt.report,parts=r.components??[r],rows=receipt.localMaterial;
 if(!Array.isArray(rows)||rows.length!==parts.length)throw Error('Physical material receipt differs');
 for(const [i,part] of parts.entries()){
   const row=rows[i],ids=part.ids??meshes.map(m=>m.id);
   if(JSON.stringify(ids)!==JSON.stringify(row.ids)||!Array.isArray(row.rows)||!Array.isArray(row.fine))throw Error('Material component identity differs');
   let prior=0;
   part[acceptedMaterialSubsteps]=row.rows.map(x=>{
     if(!(x.from===prior&&x.to>x.from&&x.to<=1&&Number.isFinite(x.seconds)&&x.seconds>0)||!Array.isArray(x.rows))throw Error('Material substep history differs');
     prior=x.to;
     return {...x,rows:x.rows.map(v=>{
       const m=meshes.find(k=>k.id===v.id);if(!m||!ids.includes(v.id))throw Error('Unknown material history owner');
       const coords=v.p===null?null:physicalValues(v.p,m.p.length*3);
       return {id:v.id,p:coords&&Array.from({length:m.p.length},(_,j)=>V().fromArray(coords,3*j))};
     })};
   });
   if(row.rows.length&&prior!==1)throw Error('Incomplete material interval');
   part[acceptedFineHistory]=new Map(row.fine.map(v=>{
     if(!ids.includes(v.id)||typeof v.history!=='string')throw Error('Invalid fine history owner');
     const raw=unbytes(v.history);if(raw.length%8)throw Error('Invalid dense history length');
     return [v.id,Array.from(physicalValues(v.history,raw.length/8))];
   }));
 }
 return r;
}
// The wardrobe world adapter shares these dictionaries with its actual
// native article. Contact-only adoption must not replace their objects
// or touch accepted velocity, shell strain, force estimates or clock.
function adoptCrossClock(decoded){
 for(const d of decoded){
   const {mesh:m,row:r,prev,strain}=d,sh=constraints(m);
   if(r.stepSeconds!==(m.stepSeconds??null)||prev.some((x,k)=>!Object.is(x,m.prev[Math.floor(k/3)].getComponent(k%3)))||
       strain&&strain.some((x,k)=>!Object.is(x,sh.tris[Math.floor(k/3)].q[k%3]))||
       !r.contacts||typeof r.contacts!=='object')throw Error('Contact-only candidate changed material memory or time');
 }
 for(const d of decoded)importContactOrder(d.mesh,constraints,d.row.contactOrder);
 for(const {mesh:m,row:r,p} of decoded){
   for(let i=0;i<m.p.length;i++)m.p[i].fromArray(p,3*i);
   const contacts=m.contacts??={};
   for(const k of Object.keys(contacts))delete contacts[k];
   Object.assign(contacts,r.contacts);
   if(m.contactNodes){
     for(const k of Object.keys(m.contactNodes))delete m.contactNodes[k];
     for(const [k,v] of Object.entries(r.contactNodes??{}))m.contactNodes[k]=new Set(v);
   }
 }
}
export class LocalPhysicalDriver {
 constructor(request,observe){this.request=request;this.observe=observe;this.counter=0;}
 invalidate(notify=true){
   const key=this.session;this.session=this.last=this.sig=this.hash=this.frame=this.skinFaces=this.fineIDs=null;
   if(notify&&key)Promise.resolve(this.request({kind:'local-physical-close',session:key})).catch(()=>{});
 }
 async propose(meshes,shapes,seams,handles,options,state){
   if(options.globalPhysicalQuery||options.reconstruct)return null;
   let s,f,sig,packet;
   try{
     s=skin(meshes,options);f=fine(meshes,options);sig=textileSessionSignature(meshes,seams);
     if(this.session&&(this.sig!==sig||this.skinFaces!==s?.body.faces||this.skinMaterial!==JSON.stringify(s?.body.material)||this.skinSigned!==s?.signed||
         this.fineIDs?.some((d,i)=>d!==f[i]?.identity)||!this.last||meshes.some((m,i)=>!matchesTextileSession(m,this.last[i]))))this.invalidate();
     const owner={roomRevision:state.roomRevision,physicalEpoch:state.physicalEpoch,actionId:state.actionId};
     if(Number.isFinite(state.physicalElapsed))owner.physicalElapsed=state.physicalElapsed;
     const bodyFrame=JSON.stringify([owner,++this.counter]),input=localPhysicalInput(meshes,shapes,handles,options,bodyFrame);
     const initial=!this.session,key=this.session??crypto.randomUUID();
     packet={kind:'local-physical-propose',session:key,owner,previousBodyFrame:this.frame??JSON.stringify([owner,'origin']),previousHash:this.hash??null,
       input,...(initial?{asset:localPhysicalAsset(meshes,seams,options)}:{})};
     this.session=key;this.skinFaces=s?.body.faces;this.skinMaterial=JSON.stringify(s?.body.material);this.skinSigned=s?.signed;this.fineIDs=f.map(d=>d?.identity);this.sig=sig;
     const result=await this.request(packet);
     if(this.session!==key)return null;
     if(result.mode!=='local-physical-candidate'){this.invalidate(false);this.observe?.({mode:'local',reason:result.reason,numerical:result.numerical});return null;}
     const r=result.receipt,c=result.checkpoint;
     if(result.session!==key||r.bodyFrame!==bodyFrame||r.previousHash!==(this.hash??r.previousHash)||r.stateHash!==c.stateHash||r.seq!==c.seq||
        r.acceptedSeconds!==(input.localPhysical.crossClock==null?input.dt:0)||r.report?.accepted===false||r.report?.rejected||!r.report?.checked)throw Error('Invalid colocated candidate');
     const prior=meshes.map(exportContactOrder),decoded=JSON.parse(new TextDecoder().decode(unbytes(c.stateBytes))),d=decodeTextileSession(meshes,decoded.meshes);
     const report=localReport(r,meshes);
     // Caller must run original validateEndpoint after provisional
     // numerical adoption and before requesting actual host acceptance.
     let adopted=false,settled=false;
     return {
       adopt(){adopted=true;if(input.localPhysical.crossClock!=null)adoptCrossClock(d);else adoptTextileSession(d,handles,seams,r);return report;},
       rollback(){if(adopted)for(const [i,m] of meshes.entries())importContactOrder(m,constraints,prior[i]);adopted=false;},
       finish:async accept=>{
         if(settled||this.session!==key)return false;settled=true;
         try{
           const ack=await this.request({kind:'local-physical-finish',session:key,owner,seq:r.seq,inputHash:r.inputHash,stateHash:r.stateHash,accept});
           if(ack.mode!=='local-physical-finished'||ack.session!==key||ack.accepted!==accept||accept&&(ack.seq!==r.seq||ack.stateHash!==r.stateHash))throw Error('Colocated endpoint commit unavailable');
           if(accept){this.last=decoded.meshes;this.frame=r.bodyFrame;this.hash=r.stateHash;this.observe?.({mode:input.localPhysical.crossClock==null?'local-device':'local-device-cross-clock',numerical:r.localNumerical,seq:r.seq});}
           else if(initial)this.invalidate();
           return true;
         }catch(e){this.invalidate();this.observe?.({mode:'local',reason:e.message});return false;}
       }
     };
   }catch(e){this.invalidate();this.observe?.({mode:'local',reason:e.message});return null;}
 }
}
