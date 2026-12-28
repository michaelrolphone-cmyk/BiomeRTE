// Real fixed worker protocol under the existing primary/resource-fenced
// native benchmark. One signed/unsigned or dense-history actual local
// candidate is rejected, replayed, and independently accepted.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {inflateSync} from 'node:zlib';
import {callbackFixture} from './device-local-callback.mjs';
import {fineFixture} from './device-local-fine.mjs';
import {dispatchSessionFrame as dispatch} from '../textile_session_worker.mjs';
const at=process.argv.indexOf('--case'),index=at>=0?Number(process.argv[at+1]):0;
assert.ok(Number.isInteger(index)&&index>=0&&index<3);
const packet=index===2?fineFixture():callbackFixture(index===1),hash=x=>createHash('sha256').update(x).digest('hex');
const asset=JSON.stringify(packet.asset),id={protocol:'textile-session/2',epoch:'native-fixed-callback',kernel:'neutral-callback',assetHash:hash(asset)};
const ready=dispatch({kind:'init',...id,asset,bodyFrame:'initial'});
const before=ready.checkpoint,base=Buffer.from(before.stateBytes,'base64');assert.equal(hash(base),ready.stateHash);
const input=JSON.stringify({...packet.input,previousBodyFrame:'initial',geometry:false,checkpoint:true});
const proposal={kind:'propose',...id,seq:1,previousHash:ready.stateHash,input,inputHash:hash(input)};
const first=dispatch(proposal),receipt=x=>({seq:x.seq,inputHash:x.inputHash,stateHash:x.stateHash});
function verified(r){
 const d=r.stateDelta,xor=inflateSync(Buffer.from(d.data,'base64'));assert.equal(d.baseHash,ready.stateHash);assert.equal(xor.length,d.length);
 for(let i=0;i<xor.length;i++)xor[i]^=base[i]??0;
 assert.equal(hash(xor),r.stateHash);assert.equal(xor.toString('base64'),r.checkpoint.stateBytes);return JSON.parse(xor.toString());
}
verified(first);
assert.equal(dispatch({kind:'reject-local',...id,...receipt(first)}).stateHash,ready.stateHash);
assert.equal(dispatch({kind:'view',...id,seq:0,stateHash:ready.stateHash}).geometry[0].xyzF64LE,packet.initial);
const second=dispatch(proposal),state=verified(second);assert.equal(second.stateHash,first.stateHash);
assert.throws(()=>dispatch({kind:'commit',...id,...receipt(second),seq:999}),/Stale commit/);
const committed=dispatch({kind:'commit',...id,...receipt(second)});assert.equal(committed.stateHash,second.stateHash);assert.equal(committed.seq,1);
const values=x=>{const b=Buffer.from(x,'base64');return Array.from({length:b.length/8},(_,i)=>b.readDoubleLE(i*8));};
const error=(x,y)=>Math.max(...values(x).map((v,i)=>Math.abs(v-values(y)[i])));
const geometryError=error(state.meshes[0].p,packet.reference.p);assert.ok(geometryError<=1e-12);assert.equal(second.report.substeps,packet.reference.report.substeps);
let fineHistoryError;
if(index===2){
 assert.equal(JSON.parse(base.toString()).fine[0],packet.reference.fineInitial);fineHistoryError=error(state.fine[0],packet.reference.fine);assert.ok(fineHistoryError<=1e-12);
 assert.equal(second.localMaterial[0].fine[0].history,state.fine[0]);
 assert.ok(second.localMaterial[0].rows.every(r=>r.rows.every(x=>x.p===null)));
}else{
 assert.ok(Math.abs(second.report.workBoundJ-packet.reference.workJ)<=1e-12);
 assert.deepEqual(second.sensory[0].contacts,packet.reference.contacts);
 assert.equal(second.sensory[0].contactCounts['moving-native-skin'],packet.reference.contactNodes);
}
for(const r of [first,second]){
 const q=r.localNumerical,proof=q.device==='cuda'?q.deviceIntervals:q.device==='metal'?q.metalFullIntervals:q.portableIntervals;
 assert.ok(proof===1&&q.fallbacks===0&&q.faults===0,JSON.stringify(q));
}
console.log(JSON.stringify({scope:'Actual fixed colocated native worker protocol and independent reference, no WAN steps',index,accepted:1,rejected:1,replayedCandidateExact:true,staleRejected:true,geometryError,fineHistoryError,contactNodes:packet.reference.contactNodes,numerical:second.localNumerical,rejectedNumerical:first.localNumerical}));
