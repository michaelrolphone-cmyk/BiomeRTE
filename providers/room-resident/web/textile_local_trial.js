// Colocated execution only. No arbitrary source code or closures are
// serialized. The exact native skin projector is reconstructed on the
// numerical host; the caller's independent endpoint callback is NOT
// delegated or replaced. It still owns acceptance of the trial.
import {textileSessionAsset,textileSessionSignature,matchesTextileSession,decodeTextileSession,
        adoptTextileSession,textileParent,textileCheckpoint,textileBytes,textileValues,
        encodeTextileValues as physicalBytes,encodeTextileVectors} from './textile_remote_client.js';
import {deviceOccupancy,encodeOccupancy} from './textile_occupancy.js';
import {deviceSurfaceFor} from './textile_kinematic_surface.js';
import {describeCollider,H} from './room_fabric.js';
const vec=v=>v?.toArray?v.toArray():v,signed=v=>vec(v)?.map(x=>Object.is(x,-0)?'-0':x);
export {physicalBytes};
export function physicalValues(s,n){
 const b=textileBytes(s);if(b.byteLength!==8*n)throw Error('Invalid exact physical state length');
 return checkedValues(b);
}
function checkedValues(b){
 const v=textileValues(b);
 for(let i=0;i<v.length;i++)if(!Number.isFinite(v[i]))throw Error('Nonfinite exact physical state');
 return v;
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
 return physicalAsset(meshes,seams,options,skin(meshes,options),fine(meshes,options));
}
function physicalAsset(meshes,seams,options,s,f,initial){
 const result=textileSessionAsset(meshes,seams,{localContactOnly:options.crossClock!=null});
 result.localPhysical={version:1,skin:s?{id:s.body.id,vertices:s.body.p.length,faces:s.body.faces,material:s.body.material,signed:!!s.signed,orderTopology:s.order.topology}:null,
   fine:f.map((d,i)=>d?{id:meshes[i].id,dense:textileSessionAsset([d.dense],[]),initial:initial?.[i]??physicalBytes(d.initial),rows:d.rows.map(r=>({dense:r.dense,f:Array.from(r.f),weights:Array.from(r.weights,x=>Object.is(x,-0)?'-0':x),detail:Array.from(r.detail,x=>Object.is(x,-0)?'-0':x)}))}:null)};
 return result;
}
// Omission is negotiated with the worker. The reference for both poses
// is the last accepted current pose, never the latest attempted pose.
function samePose(points,xyz){
 if(!xyz||points.length*3!==xyz.length)return false;
 for(let i=0;i<points.length;i++){
   const v=points[i],j=i*3;
   if(!v.isVector3||!Object.is(v.x,xyz[j])||!Object.is(v.y,xyz[j+1])||!Object.is(v.z,xyz[j+2]))return false;
 }
 return true;
}
function skinInput(s,parent,scratch){
 if(!s)return {wire:null,next:null};
 const {p,prev}=s.body,{triangles,edges}=s.order,wire={};
 let xyz=parent?.xyz,order=parent?.order;
 if(!samePose(p,xyz)){
   wire.p=encodeTextileVectors(p,scratch);
   xyz=scratch.xyz.subarray(0,p.length*3);
   scratch.xyz=null; // keep this candidate's coordinates private until finish
 }
 if(!samePose(prev,parent?.xyz))wire.prev=encodeTextileVectors(prev,scratch);
 const same=(a,b)=>a.length===b.length&&a.every((v,i)=>v===b[i]);
 if(!order||!same(triangles,order.triangles)||!same(edges,order.edges)){
   wire.order={triangles,edges};
   order={triangles:triangles.slice(),edges:edges.slice()};
 }
 return {wire,next:{xyz,order}};
}
export function localPhysicalInput(meshes,shapes,handles,options,bodyFrame){
 if(options.reconstruct||options.globalPhysicalQuery)throw Error('Distinct undelegated contact metric');
 const s=skin(meshes,options),scratch={};
 const surface=s?{p:encodeTextileVectors(s.body.p,scratch),prev:encodeTextileVectors(s.body.prev,scratch),order:{triangles:s.order.triangles,edges:s.order.edges}}:null;
 return physicalInput(shapes,handles,options,bodyFrame,surface,fine(meshes,options));
}
function physicalInput(shapes,handles,options,bodyFrame,surface,f,parent){
 const colliders=shapes.map(shape=>{const d=deviceOccupancy(shape);return d?encodeOccupancy(d):describeCollider(shape);});
 if(colliders.some(x=>!x))throw Error('Nondeclarative local physical collider');
 const h=handles.map(({owner,goal,origin,forceEstimateN,slipM,strain,...rest})=>({...rest,...(goal?{goal:signed(goal)}:{}),...(origin?{origin:signed(origin)}:{})}));
 const settings={dt:options.dt??H,...Object.fromEntries(['passes','gravity','adaptive','preferIterations','strictLocalWork'].filter(k=>options[k]!==undefined).map(k=>[k,options[k]]))};
 return {bodyFrame,...settings,shapes:colliders,handles:h,localPhysical:{version:1,
   skin:surface,
   crossClock:options.crossClock??null,physicalContactEachSweep:!!options.physicalContactEachSweep,compact:!!options.compactDeviceFineHistory,
   fine:f.map((d,i)=>{
     if(!d)return null;
     const prev=parent?.[i];
     if(prev&&prev.length===d.initial.length){
       let j=0;while(j<prev.length&&Object.is(prev[j],d.initial[j]))j++;
       if(j===prev.length)return {parent:true};
     }
     return physicalBytes(d.initial);
   })}};
}

// The existing session geometry decoder/writeback remains the only
// implementation of numerical checkpoint adoption.
import {V} from './textile_mesh.js';
import {constraints,acceptedMaterialSubsteps,acceptedFineHistory} from './textile_physics.js';
import {exportContactOrder,importContactOrder,contactOrderIdentity,retainContactOrder} from './textile_contact.js';
function localReport(receipt,meshes,checkpoint,fineParent){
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
     const raw=textileBytes(v.history);if(raw.length%8)throw Error('Invalid dense history length');
     const values=checkedValues(raw),index=meshes.findIndex(m=>m.id===v.id);
     // Endpoint code owns its own mutable material array. Only retain
     // a private decoded view that exactly matches the checkpoint.
     if(index>=0&&checkpoint.fine?.[index]===v.history)fineParent[index]=values;
     return [v.id,Array.from(values)];
   }));
 }
 return r;
}
// The wardrobe world adapter shares these dictionaries with its actual
// native article. Contact-only adoption must not replace their objects
// or touch accepted velocity, shell strain, force estimates or clock.
function adoptCrossClock(decoded,retain=[]){
 for(const d of decoded){
   const {mesh:m,row:r,prev,strain}=d,sh=constraints(m);
   if(r.stepSeconds!==(m.stepSeconds??null)||prev.some((x,k)=>!Object.is(x,m.prev[Math.floor(k/3)].getComponent(k%3)))||
       strain&&strain.some((x,k)=>!Object.is(x,sh.tris[Math.floor(k/3)].q[k%3]))||
       !r.contacts||typeof r.contacts!=='object')throw Error('Contact-only candidate changed material memory or time');
 }
 for(let i=0;i<decoded.length;i++){const d=decoded[i];if(!retain[i]||!retainContactOrder(d.mesh,retain[i]))importContactOrder(d.mesh,constraints,d.row.contactOrder);d.appliedOrderIdentity=contactOrderIdentity(d.mesh);}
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
 #parent=null;
 #scratch={};
 constructor(request,observe){this.request=request;this.observe=observe;this.counter=0;}
 invalidate(notify=true,reason="renderer-owner-invalidated"){
   this.retiredReason=reason;
   this.#parent=null;this.#scratch={};
   const key=this.session;this.session=this.last=this.sig=this.hash=this.frame=this.skinFaces=this.fineIDs=null;
   if(notify&&key)Promise.resolve(this.request({kind:'local-physical-close',session:key})).catch(()=>{});
 }
 async propose(meshes,shapes,seams,handles,options,state){
   if(options.globalPhysicalQuery||options.reconstruct)return null;
   // Round trips include the worker and its transport. The remaining
   // fields are exclusive to this client. Endpoint timing belongs to
   // stepClothSteps and excludes both rollback and finish.
   const profile=options.profile&&(options.profile.localClient={});
   const start=()=>profile&&performance.now();
   const end=(key,t)=>{if(profile)profile[key]=performance.now()-t;};
    const remaining=()=>options.shouldYield?.remainingMs?.()??Infinity;
    const expired=()=>{const e=new DOMException('Physical convergence effort exhausted','AbortError');e.convergenceExhausted=true;return e;};
   let tick=start();
   let s,f,sig,packet;
   try{
     s=skin(meshes,options);f=fine(meshes,options);sig=textileSessionSignature(meshes,seams);
     const skinMaterial=JSON.stringify(s?.body.material);
     if(this.session){
       // Exact identity mismatch is observable without exposing geometry.
       // None of these checks relaxes the accepted-state comparison.
       const changes=[];
       if(this.sig!==sig)changes.push('material-reference-topology');
       if(this.skinFaces!==s?.body.faces)changes.push('skin-topology');
       if(this.skinMaterial!==skinMaterial||this.skinSigned!==s?.signed)changes.push('skin-material');
       if(this.fineIDs?.some((d,i)=>d!==f[i]?.identity))changes.push('adaptive-fine-binding');
       if(!this.last||this.last.length!==meshes.length||(!changes.includes('material-reference-topology')&&meshes.some((m,i)=>!matchesTextileSession(m,this.last[i],this.#parent?.meshes[i]))))changes.push('accepted-parent-state');
       if(changes.length)this.invalidate(true,changes.join(','));
     }
     end('prepareMs',tick);tick=start();
     const owner={roomRevision:state.roomRevision,physicalEpoch:state.physicalEpoch,actionId:state.actionId};
     if(Number.isFinite(state.physicalElapsed))owner.physicalElapsed=state.physicalElapsed;
     const bodyFrame=JSON.stringify([owner,++this.counter]),parent=this.#parent;
     const surface=skinInput(s,parent?.skin,this.#scratch);
     const input=physicalInput(shapes,handles,options,bodyFrame,surface.wire,f,parent?.fine);
     const initial=!this.session,key=this.session??crypto.randomUUID();
     packet={kind:'local-physical-propose',session:key,owner,previousBodyFrame:this.frame??JSON.stringify([owner,'origin']),previousHash:this.hash??null,
       input,rendererCodec:'checked-render-state-v1',diagnostic:{initialReason:initial?(this.retiredReason??'first-contact-set'):null,physicalFaces:meshes.map(m=>m.faces.length),fineFaces:f.map(d=>d?.dense?.faces?.length??null)},...(initial?{asset:physicalAsset(meshes,seams,options,s,f,input.localPhysical.fine)}:{})};
     this.session=key;this.skinFaces=s?.body.faces;this.skinMaterial=skinMaterial;this.skinSigned=s?.signed;this.fineIDs=f.map(d=>d?.identity);this.sig=sig;
     end('encodeMs',tick);tick=start();
      const effort=remaining();
      if(effort<=0)throw expired();
      if(Number.isFinite(effort))packet.effortSeconds=effort/1000;
     let result;
     try{result=await this.request(packet);}
     finally{end('proposalRoundTripMs',tick);}
     tick=start();
     if(this.session!==key)throw new DOMException('Physical transaction superseded','AbortError');
     if(result.mode==='superseded'){this.invalidate(false,'renderer-owner-superseded');this.observe?.({mode:'superseded',reason:result.reason});throw new DOMException(result.reason,'AbortError');}
     if(result.mode==='numerical-rejected'){
       this.invalidate(false,'native-numerical-rejected');
       this.observe?.({mode:'numerical-rejected',reason:result.reason,numerical:result.numerical});
       if(result.detail?.convergenceExhausted)throw expired();
        const error=new RangeError(result.reason||'Native physical work rejected');error.detail=result.detail;error.physicalNumericalRejected=true;throw error;
     }
     if(result.mode!=='local-physical-candidate'){if(remaining()<=0)throw expired();this.invalidate(false);this.observe?.({mode:'local',reason:result.reason,numerical:result.numerical});return null;}
     const r=result.receipt,c=result.checkpoint;
     if(result.session!==key||r.bodyFrame!==bodyFrame||r.previousHash!==(this.hash??r.previousHash)||r.stateHash!==c.stateHash||r.seq!==c.seq||
        r.acceptedSeconds!==(input.localPhysical.crossClock==null?input.dt:0)||r.report?.accepted===false||r.report?.rejected||!r.report?.checked)throw Error('Invalid colocated candidate');
     const decoded=result.rendererCodec==='checked-render-state-v1'?result.renderState:textileCheckpoint(c.stateBytes);
     if(!decoded||!Array.isArray(decoded.meshes)||decoded.meshes.length!==meshes.length)throw Error('Invalid checked renderer state');
     if(result.rendererCodec==='checked-render-state-v1')decoded.meshes=decoded.meshes.map((row,i)=>{
       if(!row.orderParent)return row;
       if(!this.last||this.hash!==r.previousHash||!this.last[i]||Object.hasOwn(row,'contactOrder'))throw Error('Missing exact accepted order parent');
       const {orderParent,...rest}=row;return {...rest,contactOrder:this.last[i].contactOrder};
     });
     end('checkpointParseMs',tick);let phase=start();
     const d=decodeTextileSession(meshes,decoded.meshes);end('numericDecodeMs',phase);phase=start();
     const fineParent=[],report=localReport(r,meshes,decoded,fineParent);end('materialDecodeMs',phase);
     end('decodeMs',tick);
     // Caller must run original validateEndpoint after provisional
     // numerical adoption and before requesting actual host acceptance.
     // adopt() runs on the returned candidate. Capture the accepted rows
     // belonging to this proposal, never a later driver's mutable head.
     const acceptedRows=this.hash===r.previousHash?this.last:null;
     let adopted=false,settled=false,prior,retain;
     return {
       adopt(){
         const t=start();
         try{
           const tokens=meshes.map((m,i)=>parent?.meshes[i]?.orderIdentity===contactOrderIdentity(m)?parent?.meshes[i]?.orderIdentity:null);
           prior=meshes.map((m,i)=>tokens[i]&&acceptedRows?.[i]?acceptedRows[i].contactOrder:exportContactOrder(m));adopted=true;
           retain=tokens.map((token,i)=>token&&d[i].row.contactOrder===prior[i]?token:null);
           end('orderPrepareMs',t);
           if(input.localPhysical.crossClock!=null)adoptCrossClock(d,retain);
           else adoptTextileSession(d,handles,seams,r,prior,retain,profile);
           return report;
         }finally{end('adoptMs',t);}
       },
       rollback(){
         const t=start();
         try{
           if(adopted)for(const [i,m] of meshes.entries()){
             if(!retain?.[i]||!retainContactOrder(m,retain[i]))importContactOrder(m,constraints,prior[i]);
           }
           adopted=false;
         }finally{end('rollbackOrderMs',t);}
       },
       finish:async (accept,reason=null)=>{
         if(settled||this.session!==key)return false;settled=true;
         try{
           let ack;
           const t=start();
           try{ack=await this.request({kind:'local-physical-finish',session:key,owner,seq:r.seq,inputHash:r.inputHash,stateHash:r.stateHash,accept,diagnostic:{endpointReason:accept?null:String(reason??'renderer-endpoint-rejected').slice(0,200)}});}
           finally{end('finishRoundTripMs',t);}
           if(this.session!==key)return false;
           if(ack.mode==='superseded'){
             this.invalidate(false,'renderer-owner-superseded');this.observe?.({mode:'superseded',reason:ack.reason});
             // Cross-clock commit may already have accepted both participants
             // locally; missing subordinate acknowledgement must not replay it.
             if(accept&&input.localPhysical.crossClock!=null)return false;
             throw new DOMException(ack.reason,'AbortError');
           }
           if(ack.mode!=='local-physical-finished'||ack.session!==key||ack.accepted!==accept||accept&&(ack.seq!==r.seq||ack.stateHash!==r.stateHash))throw Error('Colocated endpoint commit unavailable');
           if(accept){
             const useReferences=r.localReferences===1;
             this.#parent={meshes:textileParent(d),skin:useReferences?surface.next:null,fine:useReferences?fineParent:null};
             this.last=decoded.meshes;this.frame=r.bodyFrame;this.hash=r.stateHash;
             this.observe?.({mode:input.localPhysical.crossClock==null?'local-device':'local-device-cross-clock',numerical:r.localNumerical,seq:r.seq});
           }else if(initial)this.invalidate(true,'rejected-initial-candidate');
           const retired=accept?parent?.skin:surface.next;
           if(this.session===key&&retired&&retired.xyz!==this.#parent?.skin?.xyz)this.#scratch.xyz=retired.xyz;
           return true;
         }catch(e){if(e.name==='AbortError')throw e;if(this.session===key)this.invalidate();this.observe?.({mode:'local',reason:e.message});return false;}
       }
     };
   }catch(e){if(e.name==='AbortError'||e.physicalNumericalRejected)throw e;if(remaining()<=0)throw expired();this.invalidate();this.observe?.({mode:'local',reason:e.message});return null;}
 }
}
