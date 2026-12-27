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
function fixture(){
 const pitch=1/64,material=PRESETS.kes_twill,m=panel({id:'fold',material,width:33*pitch,length:16*pitch,pitch,center:[0,0,0]});
 for(const [i,[u,v]] of m.uv.entries()){const top=u>=17*pitch;m.p[i].set((top?33*pitch-u:u)-8*pitch,material.thickness/2+(top?pitch:0),v-8*pitch);m.prev[i].copy(m.p[i]);}
 m.contactNodes={};return m;
}
function worker(){
 let child,lines,state,hash,seq=0,epoch,assetHash,bodyFrame;
 const id=()=>({protocol:'textile-session/2',epoch,kernel:'fixture',assetHash});
 async function call(q){child.stdin.write(JSON.stringify(q)+'\n');const r=JSON.parse((await lines.next()).value);if(r.kind==='error')throw Error(r.reason);return r;}
 const close=()=>{child?.stdin.end();child=null;};
 const request=async q=>{
  if(q.kind==='close'){close();return {mode:'closed'};}
  if(q.asset){
   close();child=spawn(process.execPath,[new URL('../textile_session_worker.mjs',import.meta.url).pathname],{stdio:['pipe','pipe','ignore']});
   lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();epoch=randomUUID();
   const asset=JSON.stringify(q.asset);assetHash=sha(asset);bodyFrame=q.previousBodyFrame;
   const r=await call({kind:'init',...id(),asset,bodyFrame});seq=r.seq;hash=r.stateHash;state=Buffer.from(r.checkpoint.stateBytes,'base64');
  }
  const input=JSON.stringify({...q.input,previousBodyFrame:bodyFrame,geometry:false,checkpoint:false});
  const r=await call({kind:'propose',...id(),seq:seq+1,previousHash:hash,input,inputHash:sha(input)});
  const delta=inflateSync(Buffer.from(r.stateDelta.data,'base64'));const next=Buffer.from(delta.map((v,i)=>v^(state[i]??0)));assert.equal(sha(next),r.stateHash);
  await call({kind:'commit',...id(),seq:r.seq,inputHash:r.inputHash,stateHash:r.stateHash});
  seq=r.seq;hash=r.stateHash;state=next;bodyFrame=r.bodyFrame;
  return {mode:'remote',session:q.session,seq,stateHash:hash,bodyFrame,checkpoint:{stateBytes:state.toString('base64')},report:r.report,handles:r.handles,seams:r.seams,acceptedSeconds:r.acceptedSeconds};
 };
 return {request,close};
}
const coords=m=>m.p.flatMap(v=>v.toArray());
test('live scene generator adopts exact midstream contact cache and ordered collider data',async()=>{
 const a=fixture(),b=fixture(),shapes=[box('bed',[0,-.1,0],[2,.2,2])];const owner={roomRevision:'r',physicalEpoch:'e',actionId:'a',physicalElapsed:0};
 const w=worker(),receipts=[],driver=new RemoteTextileDriver(w.request,r=>receipts.push(r));
 try{
  for(let i=0;i<2;i++){stepCloth([a],shapes,[],[],{dt:H});stepCloth([b],shapes,[],[],{dt:H});}
  assert.deepEqual(coords(a),coords(b));
  for(let i=0;i<2;i++){
   owner.physicalElapsed+=H;
   const expected=stepCloth([b],shapes,[],[],{dt:H});
   const actual=await runScene(due=>sceneSolver({},due,{driver,owner})([a],shapes,[],[],{dt:H}),()=>{});
   assert.deepEqual(actual,expected);assert.deepEqual(coords(a),coords(b));
  }
  assert.equal(receipts.filter(x=>x.mode==='remote').length,2);
 }finally{driver.invalidate();w.close();}
});
test('shared room-body sweep rejects unadopted candidate without changing local geometry',async()=>{
 const m=fixture(),w=worker(),driver=new RemoteTextileDriver(w.request);
 try{
  const before=coords(m),candidate=await driver.propose([m],[],[],[],{dt:H},{roomRevision:'r',physicalEpoch:'e',actionId:'a'});
  assert.ok(candidate);assert.equal(candidate.adopt({meshes:[fixture()]}),null);assert.deepEqual(coords(m),before);
 }finally{driver.invalidate();w.close();}
});
