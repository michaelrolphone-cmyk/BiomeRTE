// Run on the execution host with the same inherited binary descriptors.
// Only the enrolled numeric packets selected by the existing guard are read.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {inflateSync} from 'node:zlib';
import * as worker from '../textile_session_worker.mjs';
const now=()=>performance.now(),hash=x=>createHash('sha256').update(x).digest('hex');
const dispatch=worker.dispatchSessionFrame;
const index=Number(process.argv[process.argv.indexOf('--case')+1]);
assert.ok(Number.isInteger(index)&&index>=0&&index<5);
const started=now(),packets=[];
const sequence=process.argv.includes('--chain')?[2,3,4]:[index];
if(sequence.length>1)assert.equal(index,2);
for(const i of sequence){
 const raw=readFileSync(new URL('./qualified-private/physical-frame-'+i+'.json',import.meta.url));
 const packet=JSON.parse(raw);
 assert.equal(packet.schema,1);assert.equal(packet.frame,i);assert.equal(packet.reference.checked,true);
 packets.push({packet,packetSha256:hash(raw),packetBytes:raw.length});
}
const decoded=now(),asset=JSON.stringify(packets[0].packet.asset);
const id={protocol:'textile-session/2',epoch:'enrolled-physical-only',kernel:'actual-enrolled-native',assetHash:hash(asset)};
const init=now();
let parent=dispatch({kind:'init',...id,asset,bodyFrame:'initial'});
let base=Buffer.from(parent.checkpoint.stateBytes,'base64');
assert.equal(hash(base),parent.stateHash);
const ready=now(),rows=[];
const report={packetDecodeMs:decoded-started,assetAndHashMs:init-decoded,assetBytes:Buffer.byteLength(asset),
 sessionInitMs:ready-init,initProfile:worker.hostProfile?.(),rows};
function verify(r,packet){
const delta=r.stateDelta,data=Buffer.from(delta.data,'base64');
assert.equal(delta.baseHash,parent.stateHash);assert.equal(hash(base),parent.stateHash);
let xor;
if(delta.codec==='local-splice-v1'){
 const {offset,count,at}=delta;
 assert.ok([offset,count,at].every(x=>Number.isSafeInteger(x)&&x>=0));
 assert.ok(offset+count<=base.length&&at<=data.length);
 assert.equal(r.checkpoint,undefined);
 xor=Buffer.concat([data.subarray(0,at),base.subarray(offset,offset+count),data.subarray(at)]);
}else{
 assert.equal(delta.codec,'xor-deflate-v1');
 xor=inflateSync(data);
 for(let i=0;i<xor.length;i++)xor[i]^=base[i]??0;
 assert.equal(xor.toString('base64'),r.checkpoint.stateBytes);
}
assert.equal(xor.length,delta.length);assert.equal(hash(xor),r.stateHash);
const state=JSON.parse(xor.toString()),error=(x,y)=>{const a=Buffer.from(x,'base64'),b=Buffer.from(y,'base64');assert.equal(a.length,b.length);let max=0;for(let i=0;i<a.length;i+=8)max=Math.max(max,Math.abs(a.readDoubleLE(i)-b.readDoubleLE(i)));return max;};
let positionErrorM=0,previousErrorM=0,historyError=0,fineHistoryError=0;
const nodes=[];let forceErrorN=0,handleForceErrorN=0,handleSlipErrorM=0,workErrorJ=0;
for(const [i,m] of state.meshes.entries()){
 const e=packet.expected[i];assert.equal(m.id,e.id);
 positionErrorM=Math.max(positionErrorM,error(m.p,e.p));previousErrorM=Math.max(previousErrorM,error(m.prev,e.prev));historyError=Math.max(historyError,error(m.strain,e.history));
 if(e.fine)fineHistoryError=Math.max(fineHistoryError,error(state.fine[i],e.fine));
 const a=Object.fromEntries(Object.entries(m.contactNodes??{}).map(([k,v])=>[k,[...v].sort((a,b)=>a-b)])),b=Object.fromEntries(Object.entries(e.nodes).map(([k,v])=>[k,[...v].sort((a,b)=>a-b)]));assert.deepEqual(a,b);
 nodes.push(Object.fromEntries(Object.entries(a).map(([k,v])=>[k,v.length])));
 if(e.forceN!==undefined){assert.ok(Number.isFinite(e.forceN));forceErrorN=Math.max(forceErrorN,Math.abs((m.contactEstimate?.forceN??0)-e.forceN));}
}
for(const k of ['workBoundJ','capsuleWorkJ','handleWorkJ','unresolvedJ'])if(packet.reference[k]!==undefined){
 assert.ok(Number.isFinite(packet.reference[k])&&Number.isFinite(r.report[k]),'Missing exact work receipt '+k);
 workErrorJ=Math.max(workErrorJ,Math.abs(r.report[k]-packet.reference[k]));
}
if(packet.reference.handles){
 assert.equal(r.handles.length,packet.reference.handles.length);
 for(const [i,h] of r.handles.entries()){
   const e=packet.reference.handles[i];assert.equal(h.id,e.id);
   for(const k of ['forceEstimateN','slipM'])assert.ok(Number.isFinite(h[k])&&Number.isFinite(e[k]),'Missing handle receipt '+k);
   handleForceErrorN=Math.max(handleForceErrorN,Math.abs(h.forceEstimateN-e.forceEstimateN));
   handleSlipErrorM=Math.max(handleSlipErrorM,Math.abs(h.slipM-e.slipM));
 }
}
assert.ok(forceErrorN<=1e-10&&handleForceErrorN<=1e-10&&handleSlipErrorM<=1e-12&&workErrorJ<=1e-12,JSON.stringify({forceErrorN,handleForceErrorN,handleSlipErrorM,workErrorJ}));
const proof=r.localNumerical;
assert.ok(positionErrorM<=1e-12&&previousErrorM<=1e-12&&historyError<=1e-12&&fineHistoryError<=1e-12,JSON.stringify({positionErrorM,previousErrorM,historyError,fineHistoryError}));
assert.ok(r.report.checked&&r.report.substeps===packet.reference.substeps&&r.acceptedSeconds===packet.reference.acceptedSeconds);
const complete=proof.device==='cuda'?proof.deviceIntervals:proof.device==='portable'?proof.portableIntervals:0;assert.ok(complete===1&&proof.fallbacks===0&&proof.faults===0,JSON.stringify(proof));

 return {state,xor,parity:{positionErrorM,previousErrorM,historyError,fineHistoryError,forceErrorN,handleForceErrorN,handleSlipErrorM,workErrorJ,nodes}};
}
const difference=(a,b)=>Object.fromEntries(Object.entries(a).map(([k,v])=>[k,typeof v==='object'&&v!==null?difference(v,b?.[k]):typeof v==='number'?v-(b?.[k]??0):v]));
let lastStats={},lastHost=report.initProfile,previousSkin,previousState;
for(const {packet,packetSha256,packetBytes} of packets){
 const entry=now();
 const input={...packet.input,previousBodyFrame:parent.bodyFrame,geometry:false,checkpoint:true};
 if(previousState){
   assert.deepEqual(packet.asset.meshes.map(m=>[m.id,m.revision,m.p.length,m.faces.length]),previousState.meshes.map((m,i)=>[m.id,m.revision,packets[0].packet.asset.meshes[i].p.length,packets[0].packet.asset.meshes[i].faces.length]));
   // An unchanged chart can reference its verified parent, never an
   // unaccepted trial. Replay the recorded trajectory only on this chart.
   assert.deepEqual(packet.asset.localPhysical.skin,packets[0].packet.asset.localPhysical.skin);
 }
 const beforeInput=now();
 const d=input.localPhysical;
 if(previousState&&parent.references){
   const skin=d.skin;
   if(skin&&previousSkin){
     const changed={...skin};
     if(skin.prev===previousSkin.p)delete changed.prev;
     if(skin.p===previousSkin.p)delete changed.p;
     if(JSON.stringify(skin.order)===JSON.stringify(previousSkin.order))delete changed.order;
     input.localPhysical={...d,skin:changed};
   }
   input.localPhysical={...input.localPhysical,fine:d.fine.map((v,i)=>v&&v===previousState.fine[i]?{parent:true}:v)};
 }
 const text=JSON.stringify(input),q={...id,kind:'propose',localSplice:1,seq:parent.seq+1,previousHash:parent.stateHash,input:text,inputHash:hash(text)};
 const encodeMs=now()-beforeInput;
 const repeat=process.argv.includes('--replay')?2:0;
 let prior;
 for(let i=0;i<=repeat;i++){
   const t=now(),r=dispatch(q),done=now();
   const {state,xor,parity}=verify(r,packet);
   const sensorySha256=hash(JSON.stringify([r.sensory,r.handles,r.seams]));
   if(prior){assert.equal(r.stateHash,prior.hash);assert.equal(sensorySha256,prior.sensory);}
   prior={hash:r.stateHash,sensory:sensorySha256};
   const verified=now(),accept=i===repeat;
   const ack=dispatch({...id,kind:accept?'commit':'reject-local',seq:r.seq,inputHash:r.inputHash,stateHash:r.stateHash});
   const settled=now();
   if(!accept){assert.equal(ack.stateHash,parent.stateHash);assert.equal(ack.seq,parent.seq);}
   else {
     assert.equal(ack.stateHash,r.stateHash);assert.equal(ack.seq,parent.seq+1);
     previousState=state;previousSkin=d.skin;parent={...ack,references:r.localReferences===1};base=xor;
   }
   const host=worker.hostProfile?.(),profile=worker.numericalProfile?.();
   const stats=profile?.stats??{},delta=difference(stats,lastStats);
   const row={frame:packet.frame,packetSha256,packetBytes,seq:r.seq,accepted:accept,replay:i,acceptedSeconds:accept?r.acceptedSeconds:0,
     stateSha256:r.stateHash,sensorySha256,parity,computeMs:r.computeMs,proposalMs:done-t,verifyMs:verified-done,settleMs:settled-verified,
     inputMs:i?0:encodeMs,fixtureCheckMs:i?0:beforeInput-entry,updateMs:settled-t+(i?0:encodeMs),inputBytes:Buffer.byteLength(text),
     checkpointBytes:xor.length,deltaBytes:r.stateDelta.data.length,deltaCodec:r.stateDelta.codec,reusedBytes:r.stateDelta.count??0,checkpointWireBytes:r.checkpoint?.stateBytes.length??0,numerical:r.localNumerical,
     host:host&&difference(host,lastHost),nativeBoundary:delta,nativeHost:profile?.nativeHost,
     kernels:profile?.kernels,rssBytes:process.memoryUsage.rss()};
   lastHost=host;lastStats=stats;rows.push(row);
 }
}
report.totalMs=now()-started;
console.log(JSON.stringify(report));
