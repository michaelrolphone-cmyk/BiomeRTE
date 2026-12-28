import {test} from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {createHash,randomUUID} from 'node:crypto';
import {inflateSync} from 'node:zlib';
import {V,panel} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth} from '../web/textile_physics.js';
import {box,H} from '../web/room_fabric.js';
import {RemoteTextileDriver} from '../web/textile_remote_client.js';
import {sceneSolver} from '../web/textile_view.js';
import {runScene} from '../web/textile_async.js';
const sha=x=>createHash('sha256').update(x).digest('hex');
const owner={roomRevision:'r',physicalEpoch:'e',actionId:'',physicalElapsed:0};
function fixture(){const m=panel({id:'neutral',material:PRESETS.kes_twill,width:.2,length:.2,pitch:.05,center:[0,.05,0]});m.contactNodes={};return m;}
const coords=m=>m.p.flatMap(v=>v.toArray());
function worker(){
 let child,lines,state,hash,seq=0,epoch,assetHash,bodyFrame;const requests=[],calls=[];
 const id=()=>({protocol:'textile-session/2',epoch,kernel:'fixture',assetHash});
 async function call(q){calls.push(q.kind);child.stdin.write(JSON.stringify(q)+'\n');const r=JSON.parse((await lines.next()).value);if(r.kind==='error')throw Error(r.reason);return r;}
 const close=()=>{child?.stdin.end();child=null;};
 const request=async q=>{
  requests.push(q.kind);
  if(q.kind==='close'){close();return {mode:'closed'};}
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
 return {request,close,requests,calls};
}
test('complete known plan is one owner request and two worker exchanges, exact intermediate states',async()=>{
 const a=fixture(),b=fixture(),w=worker(),driver=new RemoteTextileDriver(w.request);
 const plan=Array.from({length:3},(_,i)=>({shapes:[box('floor',[0,-.1,0],[2,.2,2])],handles:[],options:{dt:H}}));
 try{
  const batch=await runScene(due=>sceneSolver({},due,{driver,owner}).batch([a],plan,[]),()=>{});
  assert.ok(batch);assert.deepEqual(w.requests,['batch']);assert.deepEqual(w.calls,['init','batch','batchCommit']);
  for(let i=0;i<plan.length;i++){const r=batch.apply(i),e=stepCloth([b],plan[i].shapes,[],[],{dt:H});assert.deepEqual(r,e);assert.deepEqual(coords(a),coords(b));}
 }finally{driver.invalidate();w.close();}
});
test('any coupled swept interval rejects whole plan before any visible mutation',async()=>{
 const a=fixture(),w=worker(),driver=new RemoteTextileDriver(w.request);const before=coords(a);
 const plan=Array.from({length:3},()=>({shapes:[],handles:[],options:{dt:H}}));
 try{
  const batch=await runScene(due=>sceneSolver({textileSurfaces:()=>({meshes:[fixture()]})},due,{driver,owner}).batch([a],plan,[]),()=>{});
  assert.equal(batch,null);assert.deepEqual(coords(a),before);assert.equal(w.requests[0],'batch');
 }finally{driver.invalidate();w.close();}
});
test('production adaptive single dependent interval stays local without any request',async()=>{
 const a=fixture(),b=fixture(),requests=[],driver=new RemoteTextileDriver(q=>{requests.push(q);return Promise.resolve({})},null,{adaptive:true});
 const r=await runScene(due=>sceneSolver({},due,{driver,owner})([a],[],[],[],{dt:H}),()=>{});
 assert.deepEqual(r,stepCloth([b],[],[],[],{dt:H}));assert.deepEqual(coords(a),coords(b));assert.equal(requests.length,0);
});
