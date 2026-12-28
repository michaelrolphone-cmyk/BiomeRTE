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
function fixture(){
 const pitch=1/64,material=PRESETS.kes_twill,m=panel({id:'fold',material,width:33*pitch,length:16*pitch,pitch,center:[0,0,0]});
 for(const [i,[u,v]] of m.uv.entries()){const top=u>=17*pitch;m.p[i].set((top?33*pitch-u:u)-8*pitch,material.thickness/2+(top?pitch:0),v-8*pitch);m.prev[i].copy(m.p[i]);}
 m.contactNodes={};return m;
}
const coords=m=>m.p.flatMap(v=>v.toArray());
test('live scene generator adopts exact midstream contact cache and ordered collider data',async()=>{
 const a=fixture(),b=fixture(),shapes=[box('bed',[0,-.3,0],[2,.2,2])];const owner={roomRevision:'r',physicalEpoch:'e',actionId:'a',physicalElapsed:0};
 const w=worker(),receipts=[],driver=new RemoteTextileDriver(w.request,r=>receipts.push(r));
 try{
  for(let i=0;i<2;i++){stepCloth([a],shapes,[],[],{dt:H});stepCloth([b],shapes,[],[],{dt:H});}
  assert.deepEqual(coords(a),coords(b));
  const plan=Array.from({length:2},()=>({shapes,handles:[],options:{dt:H}}));
  const batch=await runScene(due=>sceneSolver({},due,{driver,owner}).batch([a],plan,[]),()=>{});
  assert.ok(batch);
  for(let i=0;i<2;i++){
   const expected=stepCloth([b],shapes,[],[],{dt:H});
   const actual=batch.apply(i);
   assert.deepEqual(actual,expected);assert.deepEqual(coords(a),coords(b));
  }
  assert.deepEqual(receipts.filter(x=>x.mode==='remote').map(r=>r.acceptedSeconds),[2*H]);
  assert.deepEqual(w.requests,['batch']);
 }finally{driver.invalidate();w.close();}
});
test('shared room-body sweep rejects unadopted candidate without changing local geometry',async()=>{
 const m=fixture(),w=worker(),driver=new RemoteTextileDriver(w.request);
 try{
  const before=coords(m),candidate=await driver.proposeBatch([m],[{shapes:[]},{shapes:[]}],[],{roomRevision:'r',physicalEpoch:'e',actionId:'a'});
  assert.ok(candidate);assert.equal(candidate.apply(0,undefined,{meshes:[fixture()]}),null);assert.deepEqual(coords(m),before);
 }finally{driver.invalidate();w.close();}
});

test('formerly accepted overlapping support yields a real work-balance rejection without moving the rejected state',()=>{
 const m=fixture(),shapes=[box('bed',[0,-.1,0],[2,.2,2])];let rejected=false;
 for(let i=0;i<4;i++){
  const before=coords(m),previous=m.prev.flatMap(v=>v.toArray());
  try{stepCloth([m],shapes,[],[],{dt:H});}
  catch(e){assert.match(e.message,/Unresolved cloth energy/);assert.deepEqual(coords(m),before);assert.deepEqual(m.prev.flatMap(v=>v.toArray()),previous);rejected=true;break;}
 }
 assert.ok(rejected);
});
