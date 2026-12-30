import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Scene} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {Sheet,saveDynamics,H,quant} from '../web/room_fabric.js';
import {runScene} from '../web/textile_async.js';

test('accepted boundary yields carry immutable geometry but never declare whole-frame sensory completion',async()=>{
 const receipts=[];
 const r=await runScene(function*(){
   yield {kind:'accepted-material',quilt:{positions:[1,2,3],materialClock:{acceptedSteps:1}}};
   yield {kind:'textile-session',promise:Promise.resolve('remote')};
   yield {kind:'accepted-material',quilt:{positions:[2,3,4],materialClock:{acceptedSteps:2}}};
   return 'complete';
 },v=>{if(v?.acceptedBoundary)receipts.push(structuredClone(v));},()=>0,async()=>{});
 assert.equal(r,'complete');
 assert.deepEqual(receipts.map(v=>v.quilt.positions),[[1,2,3],[2,3,4]]);
 assert.ok(receipts.every(v=>v.remotePending));
});
test('actual room accepts intermediate material presentation without changing final numerical custody',async t=>{
 const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 const old=globalThis.document;globalThis.document={createElement:()=>({getContext:()=>context})};
 t.after(()=>{globalThis.document=old});
 const a=buildBedroom(new Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}}),
   b=buildBedroom(new Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
 t.after(()=>{a.dispose();b.dispose()});
 const sheet=new Sheet(),xyz=quant(sheet.p);
 const s={quiltSurface:{seq:22,positions:xyz,previous:xyz,dynamics:saveDynamics(sheet.mesh)},silk:true,roomRevision:10,objects:{},outfit:'Pink',clock:40};
 for(const room of [a,b])await room.updateAsync(s,{wall:0},()=>({}),true,()=>{});
 const receipts=[];
 await a.updateAsync(s,{wall:3.1*H},()=>({}),true,c=>{
   assert.deepEqual(a.textileSensors.readings(),[]);
   if(c?.acceptedBoundary){
     receipts.push(structuredClone(c.quilt));
     assert.deepEqual(c.quilt.positions,quant(a.quiltPhysics.sheet.p));
     // Each accepted intermediate snapshot is also a durable checkpoint.
     assert.equal(c.quilt.seq,22+receipts.length);
     assert.equal(c.checkpoint.quilt.seq,c.quilt.seq);
     assert.equal(c.checkpoint.quilt.mechanics.accepted,true);
     assert.deepEqual(c.checkpoint.quilt.positions,c.quilt.positions);
   }
 });
 b.update(s,{wall:3.1*H},()=>({}),true);
 assert.equal(receipts.length,2,JSON.stringify(a.quiltPhysics.materialClock));
 assert.deepEqual(receipts.map(x=>x.materialClock.acceptedSteps),receipts.map((_,i)=>i+1));
 const fa=a.quiltPhysics.pending(),fb=b.quiltPhysics.pending();
 assert.equal(fb.seq,23);assert.equal(fa.seq,fb.seq+receipts.length);
 for(const f of [fa,fb]){
   assert.equal(f.mechanics.accepted,true);
   assert.equal(f.materialClock.acceptedSteps,3);
   assert.equal(f.materialClock.attemptedSteps,3);
 }
 assert.deepEqual(fa.positions,fb.positions);assert.deepEqual(fa.previous,fb.previous);
 assert.deepEqual(fa.dynamics,fb.dynamics);
});

test('durable non-authoritative first view does not consume or accrue room physical time',async t=>{
 const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 const old=globalThis.document;globalThis.document={createElement:()=>({getContext:()=>context})};
 t.after(()=>{globalThis.document=old});
 const a=buildBedroom(new Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}}),
   b=buildBedroom(new Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
 t.after(()=>{a.dispose();b.dispose()});
 const sheet=new Sheet(),xyz=quant(sheet.p);
 const s={quiltSurface:{seq:22,positions:xyz,previous:xyz,dynamics:saveDynamics(sheet.mesh)},textiles:{epoch:1,seq:2,serial:1,tools:[],pieces:[],holds:{},seams:[],events:[]},silk:true,roomRevision:10,objects:{},outfit:'Pink',clock:40};
 a.update(s,{wall:0},null,false);
 assert.equal(a.quiltPhysics.pending(),null);
 assert.deepEqual(a.textileSensors.readings(),[]);
 assert.equal(a.textiles.shop.seq,2);
 const packets=[];
 for(const room of [a,b]){
   const begin=Date.now()/1000;
   await room.updateAsync(s,{wall:10},()=>({}),true,()=>{});
   const packet=structuredClone(room.quiltPhysics.pending());
   assert.equal(packet.mechanics.accepted,true);
   const clock=packet.materialClock;
   assert.ok(clock.acceptedAt>=begin&&clock.acceptedAt<=Date.now()/1000);
   // Independent simulations complete at different wall times.
   delete clock.acceptedAt;
   packets.push(packet);
 }
 assert.deepEqual(packets[0],packets[1]);
 assert.deepEqual(a.textiles.shop.snapshot(),b.textiles.shop.snapshot());
});
