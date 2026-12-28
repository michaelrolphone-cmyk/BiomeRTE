import test from 'node:test';
import assert from 'node:assert/strict';
import {Scene} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {buildBody} from '../web/body.js';
import {Sheet,saveDynamics,H,quant} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,sweepStart} from '../web/textile_physics.js';
import {exportContactOrder} from '../web/textile_contact.js';
import {capturePhysical,restorePhysical} from '../web/host_checkpoint.js';

function fixture(t){
 const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 const old=globalThis.document;globalThis.document={createElement:()=>({getContext:()=>context})};
 t.after(()=>{globalThis.document=old;});
 const sheet=new Sheet();
 for(const q of [...sheet.p,...sheet.prev])q.y+=4;
 const xyz=quant(sheet.p);
 return {roomRevision:8,physicalEpoch:3,clock:17,x:2,z:1,yaw:.3,posture:'standing',outfit:'Pink',
   quiltSurface:{seq:12,positions:xyz,previous:xyz,dynamics:saveDynamics(sheet.mesh)},
   textiles:{epoch:9,seq:4,serial:1,tools:[],seams:[],holds:{},events:[],
     pieces:[{id:'cloth-1',width:.12,length:.10,center:[.06,2,2],material:{...PRESETS.jersey,color:"#eee"}}]}};
}
function machine(t,state,wall){
 const scene=new Scene(),room=buildBedroom(scene,{domElement:{dataset:{lite:'1'}},shadowMap:{}});
 t.after(()=>room.dispose());
 const body=buildBody(scene);body.update(state,state.clock);
 room.update(state,{wall},body.fabricBody,true);
 return {room,body,state,wall};
}
const wire=snapshot=>JSON.parse(JSON.stringify(snapshot));
function step(ctx,dt){
 ctx.wall+=dt;
 ctx.state.clock+=dt;
 ctx.body.update(ctx.state,ctx.state.clock);
 ctx.room.update(ctx.state,{wall:ctx.wall},ctx.body.fabricBody,true);
}
function observables(ctx){
 const {room,body}=ctx,q=room.quiltPhysics,shop=room.textiles.shop;
 return {pose:body.posePoints(false),sheet:saveDynamics(q.sheet.mesh),seq:q.sequence,
   steps:q.materialClock.acceptedSteps,attempts:q.materialClock.attemptedSteps,
   motion:[q.sheet.mesh,...shop.meshes].map(m=>({p:m.p,prev:m.prev,
     start:m.p.map((p,i)=>sweepStart(m,i,p.clone())),strain:m.relaxedStrain,
     q:constraints(m).tris.map(t=>t.q),contacts:m.contactNodes,order:exportContactOrder(m)})),
   workshop:shop.seq,held:shop.holds};
}
test('a JSON round trip preserves both clocks, signed zero, contact order and subsequent CPU trajectory',async t=>{
 const s=fixture(t),a=machine(t,s,0);
 step(a,1.23*H);
 const shop=a.room.textiles.shop;
 const anchor=shop.meshes[0].anchor={uv:[.02,.03],joint:'absent',offset:[0,.02,.01]};
 shop.anchorGoals=new Map([[anchor,new Vector3(.12,.24,.36)]]);
 shop.meshes[0].p[0].x=-0;
 shop.meshes[0].prev[0].x=-Number.MIN_VALUE;
 const snapshot=wire(await capturePhysical(a));
 const b=machine(t,structuredClone(s),99);
 await restorePhysical(b,snapshot);
 const restoredShop=b.room.textiles.shop;
 assert.deepEqual(restoredShop.anchorGoals.get(restoredShop.meshes[0].anchor),shop.anchorGoals.get(anchor));
 assert.deepEqual(observables(b),observables(a));
 for(let i=0;i<2;i++){
   step(a,H);step(b,H);
   assert.deepEqual(observables(b),observables(a));
 }
 assert.ok(shop.seq>snapshot.payload.textiles.shop.seq);
});
test('reject stale identity, in-flight writes and malformed late quilt rows without leaving an earlier shop or pose change',async t=>{
 const s=fixture(t),a=machine(t,s,0);step(a,1.1*H);
 const b=machine(t,structuredClone(s),20),snapshot=wire(await capturePhysical(a));
 const before=wire(await capturePhysical(b));
 await assert.rejects(restorePhysical({...b,state:{...s,physicalEpoch:4}},snapshot),/world boundary/);
 await assert.rejects(capturePhysical({...a,room:{writing:true}}),/in-flight/);
 snapshot.payload.body.pose[0].position.data[0]=7;
 snapshot.payload.quilt.sheet.mesh.inverse[0]=-1;
 await assert.rejects(restorePhysical(b,snapshot),/quilt mass/);
 assert.deepEqual(wire(await capturePhysical(b)),before);
});

test('preview-only transfer does not invent an authoritative quilt or clock',async t=>{
 const s=fixture(t);delete s.textiles;
 function preview(){
   const scene=new Scene(),room=buildBedroom(scene,{domElement:{dataset:{lite:'1'}},shadowMap:{}});
   t.after(()=>room.dispose());
   const body=buildBody(scene);body.update(s,s.clock);room.update(s,s.clock,body.fabricBody,false);
   return {room,body,state:s};
 }
 const a=preview(),b=preview(),snapshot=wire(await capturePhysical(a));
 const receipt=await restorePhysical(b,snapshot);
 assert.equal(receipt.materialClock,null);
 assert.equal(receipt.sequence,null);
 assert.equal(b.room.quiltPhysics.sheet,null);
 assert.deepEqual(b.body.posePoints(false),a.body.posePoints(false));
 await assert.rejects(capturePhysical({...a,state:{...s,silk:true}}),/quilt boundary/);
});

import {Matrix4,Vector3} from 'three';
import {wardrobeSolver,ringPattern} from '../web/wardrobe_textiles.js';
import {shellEnergy} from '../web/textile_shell.js';

test('prepared fitted bindings preserve a sized shell, skin sweep, velocity and energy across a move',async t=>{
 const s=fixture(t);delete s.textiles;
 function fitted(){
   const state=structuredClone(s),scene=new Scene(),room=buildBedroom(scene,{domElement:{dataset:{lite:'1'}},shadowMap:{}});
   t.after(()=>room.dispose());
   room.update(state,state.clock,null,false);
   const chart=ringPattern(12,4);
   const p=Float32Array.from(chart.uv.flatMap(([i,j])=>{
     const a=i*Math.PI/6;
     return new Vector3(.10*Math.sin(a),.9-.03*j,.10*Math.cos(a)).divideScalar(.0024).toArray();
   }));
   const active={rest:p.slice(),meshes:[],constraint:[],seams:[]};
   const contact15={live:new Map(),clock:0,hands:{},holds:{},hitCount:0,reports:{},total:0};
   const weave={upper:{P:p,V:new Float32Array(p.length),step(){this.active=active;}},step(){}};
   const list=[{id:'fitted',cloth:true,o:{visible:true}}];
   const fit=wardrobeSolver({contact15,weave,joints:{}},{projectParticle(){}});
   const config={identity:{top:'x'},axes:{top:[1,1.1,1]},material:{top:PRESETS.jersey},topology:()=>({width:12,rows:4}),anchored:false};
   function advance(){
     contact15.clock++;
     weave.step({list},H);
     fit.step(config,H,state);
     assert.equal(fit.report.checked,true);
     fit.surfaces(new Matrix4().makeTranslation(1,0,.02));
   }
   advance();
   const body={checkpoint:({mesh})=>fit.checkpoint(mesh),restoreCheckpoint:(r,s,{installMesh})=>fit.restoreCheckpoint(r,installMesh)};
   const inspect=()=>{
     const {m,world,factors}=fit.articles[0];
     return {p:m.p,prev:m.prev,render:p,velocity:weave.upper.V,world:world.mesh.worldStart,
       strain:m.relaxedStrain,energy:shellEnergy(constraints(m),m.stepSeconds),factors};
   };
   return {state,room,body,advance,inspect};
 }
 const a=fitted(),b=fitted();
 a.advance();
 await restorePhysical(b,wire(await capturePhysical(a)));
 assert.deepEqual(b.inspect(),a.inspect());
 a.advance();b.advance();
 assert.deepEqual(b.inspect(),a.inspect());
});

import {loadRig} from '../train_movement.mjs';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
const {ROOM_PHYSICAL_STATE,PORTRAIT_PACK}=process.env;
// Supply the private renderer /api/state snapshot and its matching enrolled
// pack. No raw pose, surface or in-memory checkpoint is emitted to stdout.
test('enrolled transfer continues the exact CPU boundary and one subsequent interval',
 {skip:!ROOM_PHYSICAL_STATE||!PORTRAIT_PACK},async t=>{
 const state=JSON.parse(readFileSync(ROOM_PHYSICAL_STATE,'utf8')),bytes=readFileSync(PORTRAIT_PACK);
 const digest=value=>createHash('sha256').update(value).digest('hex');
 assert.equal(digest(bytes),state.portraitDigest);
 assert.ok(state.silk&&state.quiltSurface?.dynamics&&Number.isFinite(state.clock));
 async function bind(wall,boundary){
   const s=structuredClone(boundary),scene=new Scene(),body=buildBody(scene);
   const {gltf,physics,kit}=await loadRig(bytes);
   await body.updateAsync(s,s.clock);
   await body.loadPortrait(gltf,physics,{...kit,surfaceFibres:null});
   await body.updateAsync(s,s.clock);
   const ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})});
   const old=globalThis.document;
   globalThis.document={createElement:()=>({getContext:()=>ctx})};
   let room;
   try{
     room=buildBedroom(scene,{domElement:{dataset:{}},shadowMap:{}});
     room.usePrivateWardrobe('Portrait');
     await room.updateAsync(s,{wall},body.fabricBody,true);
   }finally{globalThis.document=old;}
   t.after(()=>room.dispose());
   return {room,body,state:s,wall};
 }
 async function advance(ctx){
   ctx.wall+=H+1e-8;ctx.state.clock+=H+1e-8;
   await ctx.body.updateAsync(ctx.state,ctx.state.clock);
   await ctx.room.updateAsync(ctx.state,{wall:ctx.wall},ctx.body.fabricBody,true);
 }
 function signature(packet){
   const {body,quilt,textiles}=packet.payload;
   const articles=body.native.garments.textiles.entries;
   assert.ok(articles.length>0,'no enrolled fitted articles');
   // Wall clocks and profiling are intentionally not trajectory inputs.
   const items={pose:body.pose,tissue:body.native.native.buffers,skin:body.native.native.skin,
     nativeContact:body.native.native.contact,posed:body.native.native.posed,
     material:articles.map(a=>[a.mesh,a.factors,a.support,a.world]),quilt:quilt.sheet.mesh,
     grip:quilt.sheet.grip,clock:[quilt.materialClock.attemptedSteps,quilt.materialClock.acceptedSteps],
     workshop:textiles.shop?.shells??null};
   return Object.fromEntries(Object.entries(items).map(([k,v])=>[k,digest(JSON.stringify(v))]));
 }
 const a=await bind(0,state);
 await advance(a);
 const b=await bind(90,a.state);
 const start=performance.now(),packet=await capturePhysical(a),captured=performance.now();
 const serialized=JSON.stringify(packet),sent=performance.now();
 const receipt=await restorePhysical(b,JSON.parse(serialized)),received=performance.now();
 const initial=signature(packet);
 assert.deepEqual(signature(await capturePhysical(b)),initial,'transfer changed a physical field');
 await advance(a);await advance(b);
 const next=await capturePhysical(a);
 assert.deepEqual(signature(await capturePhysical(b)),signature(next),'trajectory diverged after transfer');
 console.log(JSON.stringify({checkpointBytes:Buffer.byteLength(serialized),captureMs:captured-start,
   serializeMs:sent-captured,restoreMs:received-sent,sequence:receipt.sequence,
   accepted:next.payload.quilt.materialClock.acceptedSteps-receipt.materialClock.acceptedSteps,
   initial,continued:signature(next)}));
});

test('checkpoint boundaries flush unsent current receipts through the existing owner channel',t=>{
 const s=fixture(t),a=machine(t,s,0),q=a.room.quiltPhysics,w=a.room.textiles;
 const initial=q.sequence;
 q.acknowledge(initial);
 w.pending(s,500);
 s.execution={save:true};
 step(a,1.1*H);
 assert.ok(q.sequence>initial);
 assert.equal(q.pending().materialClock.acceptedSteps,q.materialClock.acceptedSteps);
 assert.equal(w.pending(s,501).state.seq,w.shop.seq);
});
