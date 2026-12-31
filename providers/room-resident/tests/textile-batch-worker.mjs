// Real resident Node worker behind the same renderer checkpoint interface.
// Keep the request and worker exchange counters independent.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {createHash,randomUUID} from 'node:crypto';
import {inflateSync} from 'node:zlib';
const sha=x=>createHash('sha256').update(x).digest('hex');
export function worker(){
 let child,lines,state,hash,seq=0,epoch,assetHash,bodyFrame;const requests=[],calls=[],payloads=[];
 const id=()=>({protocol:'textile-session/2',epoch,kernel:'fixture',assetHash});
 async function call(q){calls.push(q.kind);child.stdin.write(JSON.stringify(q)+'\n');const r=JSON.parse((await lines.next()).value);if(r.kind==='error')throw Error(r.reason);return r;}
 const close=()=>{child?.stdin.end();child=null;};
 const request=async q=>{
  requests.push(q.kind);payloads.push(q);
  if(q.kind==='close'){close();return {mode:'closed'};}
  if(q.kind==='batch-accepted'){
   assert.equal(q.seq,seq);assert.equal(q.stateHash,hash);
   return {mode:'accepted',seq,stateHash:hash};
  }
  assert.equal(q.kind,'batch');
  if(q.asset){
   close();child=spawn(process.execPath,[new URL('../textile_session_worker.mjs',import.meta.url).pathname],{stdio:['pipe','pipe','ignore']});
   lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();epoch=randomUUID();
   const asset=JSON.stringify(q.asset);assetHash=sha(asset);bodyFrame=q.previousBodyFrame;
   const r=await call({kind:'init',...id(),asset,bodyFrame});seq=r.seq;hash=r.stateHash;state=Buffer.from(r.checkpoint.stateBytes,'base64');
  }
  let prev=bodyFrame;
  const list=q.inputs.map(x=>{const text=JSON.stringify({...x,previousBodyFrame:prev,geometry:false,checkpoint:false});prev=x.bodyFrame;return text;});
  const inputs=JSON.stringify(list),inputsHash=sha(inputs),startHash=hash,fromSeq=seq+1;
  const r=await call({kind:'batch',...id(),seq:fromSeq,previousHash:hash,inputs,inputsHash});
  const frames=[];
  for(const row of r.frames){const delta=inflateSync(Buffer.from(row.stateDelta.data,'base64'));state=Buffer.from(delta.map((v,i)=>v^(state[i]??0)));assert.equal(sha(state),row.stateHash);frames.push({...row,checkpoint:{stateBytes:state.toString('base64')}});}
  await call({kind:'batchCommit',...id(),inputsHash,fromSeq,initialHash:startHash,seq:r.seq,stateHash:r.stateHash,bodyFrame:r.bodyFrame});
  seq=r.seq;hash=r.stateHash;bodyFrame=r.bodyFrame;return {mode:'remote',session:q.session,seq,stateHash:hash,bodyFrame,frames,rejected:r.rejected,acceptedSeconds:frames.reduce((s,x)=>s+x.acceptedSeconds,0)};
 };
 return {request,close,requests,calls,payloads};
}
