import {test} from 'node:test';
import assert from 'node:assert/strict';
import {worker} from './textile-batch-worker.mjs';
import {V,panel} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth} from '../web/textile_physics.js';
import {box,H} from '../web/room_fabric.js';
import {RemoteTextileDriver} from '../web/textile_remote_client.js';
import {sceneSolver} from '../web/textile_view.js';
import {runScene} from '../web/textile_async.js';
const owner={roomRevision:'r',physicalEpoch:'e',actionId:'',physicalElapsed:0};
function fixture(){const m=panel({id:'neutral',material:PRESETS.kes_twill,width:.2,length:.2,pitch:.05,center:[0,.05,0]});m.contactNodes={};return m;}
const coords=m=>m.p.flatMap(v=>v.toArray());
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
test('a future endpoint validator or reconstruction keeps the entire plan local',async()=>{
 const a=fixture(),requests=[],driver=new RemoteTextileDriver(q=>{requests.push(q);throw Error('unexpected transport');});
 for(const extra of [{validateEndpoint:()=>{}},{reconstruct:true}]){
  const plan=[{shapes:[],options:{dt:H}},{shapes:[],options:{dt:H,...extra}}];
  const r=await runScene(due=>sceneSolver({},due,{driver,owner}).batch([a],plan,[]),()=>{});
  assert.equal(r,null);
 }
 assert.deepEqual(requests,[]);
});
