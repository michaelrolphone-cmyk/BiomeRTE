// Fixed owner-authorized physical-only numeric packet, on the retained
// device. No portrait bundle, textures, images, messages or arbitrary
// asset/program path. The host guard verifies the exact packet digest.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {inflateSync} from 'node:zlib';
import {dispatchSessionFrame as dispatch,numericalProfile} from '../textile_session_worker.mjs';
const at=process.argv.indexOf('--case'),index=Number(process.argv[at+1]);
assert.ok(at>=0&&Number.isInteger(index)&&index>=0&&index<5);
const decodeStart=performance.now();const raw=readFileSync(new URL('./qualified-private/physical-frame-'+index+'.json',import.meta.url)),packet=JSON.parse(raw);
const packetDecodeMs=performance.now()-decodeStart;assert.equal(packet.schema,1);assert.equal(packet.frame,index);assert.equal(packet.reference.checked,true);
const serializeStart=performance.now(),hash=x=>createHash('sha256').update(x).digest('hex'),asset=JSON.stringify(packet.asset),assetSerializationMs=performance.now()-serializeStart;
const id={protocol:'textile-session/2',epoch:'enrolled-physical-only',kernel:'actual-enrolled-native',assetHash:hash(asset)};
const initStarted=performance.now(),ready=dispatch({kind:'init',...id,asset,bodyFrame:'initial'}),base=Buffer.from(ready.checkpoint.stateBytes,'base64'),sessionInitMs=performance.now()-initStarted;
const input=JSON.stringify({...packet.input,previousBodyFrame:'initial',geometry:false,checkpoint:true}),started=performance.now();
const r=dispatch({kind:'propose',...id,seq:1,previousHash:ready.stateHash,input,inputHash:hash(input)});
const wallMs=performance.now()-started,verifyStart=performance.now(),delta=r.stateDelta,xor=inflateSync(Buffer.from(delta.data,'base64'));
assert.equal(delta.baseHash,ready.stateHash);assert.equal(xor.length,delta.length);
for(let i=0;i<xor.length;i++)xor[i]^=base[i]??0;
assert.equal(hash(xor),r.stateHash);assert.equal(xor.toString('base64'),r.checkpoint.stateBytes);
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
const independentVerificationMs=performance.now()-verifyStart,commitStart=performance.now();const committed=dispatch({kind:'commit',...id,seq:r.seq,inputHash:r.inputHash,stateHash:r.stateHash});assert.equal(committed.stateHash,r.stateHash);const commitMs=performance.now()-commitStart,profile=process.env.TEXTILE_GPU_PROFILE==='1'?numericalProfile():null;
console.log(JSON.stringify({scope:'Actual enrolled CPU-accepted physical geometry only, exact same native device computation and local receipt',frame:index,packetSha256:hash(raw),acceptedSeconds:r.acceptedSeconds,
 stateSha256:r.stateHash,sensorySha256:hash(JSON.stringify([r.sensory,r.handles,r.seams])),
 handleCount:r.handles.length,computeMs:r.computeMs,wallMs,packetDecodeMs,assetSerializationMs,sessionInitMs,independentVerificationMs,commitMs,profile,positionErrorM,previousErrorM,historyError,fineHistoryError,forceErrorN,handleForceErrorN,handleSlipErrorM,workErrorJ,nodes,reference:packet.reference,numerical:proof}));
