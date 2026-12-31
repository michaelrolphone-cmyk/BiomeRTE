import test from 'node:test';
import assert from 'node:assert/strict';
import {Scene} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {buildBody} from '../web/body.js';
import {Sheet,saveDynamics,H,quant} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,sweepStart} from '../web/textile_physics.js';
import {exportContactOrder} from '../web/textile_contact.js';
import {capturePhysical,restorePhysical,cutOrigin} from '../web/host_checkpoint.js';
import {executionRuntime} from '../web/host_runtime.js';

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
test('drain requested mid-solve captures the completed boundary without a second physical update',async t=>{
 const s=fixture(t),a=machine(t,s,0);
 step(a,1.23*H);
 s.execution={frame:7,save:false};
 const requests=[],before=observables(a);
 const api=async(path,init)=>{
   requests.push({path,body:JSON.parse(init.body)});
   return {json:async()=>({capture:requests.length===1})};
 };
 const runtime=executionRuntime(api,{getContext:()=>({getExtension:()=>null})},{eyes:1,phone:0});
 await runtime.complete(a.room,a.body,s);
 assert.deepEqual(requests.map(x=>x.path),['/host/complete','/host/complete']);
 assert.equal(requests[0].body.physical,null);
 assert.equal(requests[0].body.metrics.eyes,1);
 assert.equal(requests[1].body.physical.format,'room-physical/1');
 assert.equal(requests[1].body.frame,requests[0].body.frame);
 assert.equal(requests[1].body.clock,requests[0].body.clock);
 assert.deepEqual(observables(a),before);
});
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
test('hosted material time survives a changed browser clock without inserting a catch-up sweep',async t=>{
 const s=fixture(t);s.execution={simulationTime:true};
 const a=machine(t,s,s.clock);
 step(a,1/30);
 const packet=wire(await capturePhysical({...a,wall:7}));
 const b=machine(t,structuredClone(s),s.clock);
 await restorePhysical({...b,wall:713},packet);
 for(let i=0;i<3;i++){
   step(a,1/30);step(b,1/30);
   assert.deepEqual(observables(b),observables(a));
 }
 assert.ok(b.room.quiltPhysics.materialClock.acceptedSteps>packet.payload.quilt.materialClock.acceptedSteps);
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
import {readFileSync,writeSync} from 'node:fs';
import {createHash} from 'node:crypto';
const {ROOM_PHYSICAL_STATE,PORTRAIT_PACK}=process.env;
// Supply the private renderer /api/state snapshot and its matching enrolled
// pack. No raw pose, surface or in-memory checkpoint is emitted to stdout.
test('enrolled transfer continues the exact CPU boundary and one subsequent interval',
 {skip:!ROOM_PHYSICAL_STATE||!PORTRAIT_PACK},async t=>{
 const timing=process.env.ROOM_CHECKPOINT_TIMING==='1',started=performance.now();
 let stage,lastProgress;
 function mark(phase,details={}){
   if(!timing)return;
   // Flush before entering a synchronous fit or a long fractional retry.
   // Only stage metadata and aggregate counters may leave the process.
   writeSync(2,JSON.stringify({checkpoint:stage,phase,elapsedMs:performance.now()-started,
     rssBytes:process.memoryUsage.rss(),...details})+'\n');
 }
 function begin(name){stage=name;lastProgress=-Infinity;mark('start');return performance.now();}
 function done(start,details){const ms=performance.now()-start;mark('done',{ms,...details});return ms;}
 function progress(details){
   if(timing&&performance.now()-lastProgress>=5000){lastProgress=performance.now();mark('progress',details);}
 }
 const inputs=begin('inputs');
 const state=JSON.parse(readFileSync(ROOM_PHYSICAL_STATE,'utf8')),bytes=readFileSync(PORTRAIT_PACK);
 const digest=value=>createHash('sha256').update(value).digest('hex');
 assert.equal(digest(bytes),state.portraitDigest);
 assert.ok(state.silk&&state.quiltSurface?.dynamics&&Number.isFinite(state.clock));
 done(inputs,{patternSelected:!!state.outfitPatternVersion});
 async function updateRoom(name,{room,body,state,wall}){
   const at=begin(name+'.room');
   const show=timing?()=>progress({accepted:room.quiltPhysics.materialClock?.acceptedSteps}):undefined;
   await room.updateAsync(state,{wall},body.fabricBody,true,show);
   done(at,{accepted:room.quiltPhysics.materialClock?.acceptedSteps});
 }
 async function bind(name,wall,boundary,checkpoint){
   const load=begin(name+'.rig');
   const s=structuredClone(boundary),scene=new Scene(),body=buildBody(scene);
   const {gltf,physics,kit}=await loadRig(bytes);
   done(load);
   const cut=checkpoint&&cutOrigin(checkpoint,s);
   if(cut)s.execution={...s.execution,cutOrigin:cut};
   const preview=begin(name+'.preview');
   await body.updateAsync(s,s.clock);
   done(preview);
   const portrait={...kit,surfaceFibres:null};
   if(timing)portrait.restoreReach=sim=>{
     if(sim.wardrobeTextiles)sim.wardrobeTextiles.trace=({from,to,level,passes,decision})=>
       progress({from,to,level,passes,decision});
     return kit.restoreReach?.(sim);
   };
   // loadPortrait installs the real rig and solves lastState at lastTime.
   // Updating it again at the same clock can advance awake tissue using
   // the wall time of the first solve (body_tactile.frameTime).
   const dress=begin(name+'.portraitAndFirstSolve');
   await body.loadPortrait(gltf,physics,portrait);
   if(cut)delete s.execution.cutOrigin;
   done(dress);
   const build=begin(name+'.buildRoom');
   const ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})});
   const old=globalThis.document;
   globalThis.document={createElement:()=>({getContext:()=>ctx})};
   let room;
   try{
     room=buildBedroom(scene,{domElement:{dataset:{}},shadowMap:{}});
     room.usePrivateWardrobe('Portrait');
     done(build);
     await updateRoom(name,{room,body,state:s,wall});
   }finally{globalThis.document=old;}
   t.after(()=>room.dispose());
   return {room,body,state:s,wall};
 }
 async function advance(name,ctx){
   const at=begin(name+'.body');
   ctx.wall+=H+1e-8;ctx.state.clock+=H+1e-8;
   await ctx.body.updateAsync(ctx.state,ctx.state.clock);
   done(at);
   await updateRoom(name,ctx);
 }
 function signature(packet){
   const {body,quilt,textiles}=packet.payload;
   const articles=body.native.garments.textiles.entries;
   assert.ok(articles.length>0,'no enrolled fitted articles');
   // Wall clocks and profiling are intentionally not trajectory inputs.
   const items={pose:body.pose,tissue:body.native.native.buffers,skin:body.native.native.skin,
     nativeContact:body.native.native.contact,posed:body.native.native.posed,
     material:articles.map(a=>[a.mesh,a.factors,a.support,a.world,a.adaptive,a.links]),quilt:quilt.sheet.mesh,
     grip:quilt.sheet.grip,clock:[quilt.materialClock.attemptedSteps,quilt.materialClock.acceptedSteps],
     workshop:textiles.shop?.shells??null};
   // Plain JSON property insertion order is not part of the state. Ordered
   // contact maps, solver lists and typed bytes are arrays or binary strings.
   function canonical(k,v){
     return v&&typeof v==='object'&&!Array.isArray(v)
       ?Object.fromEntries(Object.keys(v).sort().map(key=>[key,v[key]])):v;
   }
   return Object.fromEntries(Object.entries(items).map(([k,v])=>[k,digest(JSON.stringify(v,canonical))]));
 }
 const a=await bind('source',0,state);
 await advance('beforeTransfer',a);
 const start=begin('capture');
 const packet=await capturePhysical(a),captureMs=done(start);
 const serialize=begin('serialize');
 const serialized=JSON.stringify(packet),serializeMs=done(serialize);
 const checkpointBytes=Buffer.byteLength(serialized);
 const parse=begin('parse');
 const parsed=JSON.parse(serialized),parseMs=done(parse,{checkpointBytes});
 const b=await bind('destination',90,a.state,parsed);
 const restore=begin('restore');
 const receipt=await restorePhysical(b,parsed),installMs=done(restore);
 const compare=begin('compareBoundary');
 const initial=signature(packet);
 assert.deepEqual(signature(await capturePhysical(b)),initial,'transfer changed a physical field');
 done(compare);
 await advance('sourceContinuation',a);
 await advance('destinationContinuation',b);
 const verify=begin('compareContinuation');
 const next=await capturePhysical(a),continued=signature(next);
 assert.deepEqual(signature(await capturePhysical(b)),continued,'trajectory diverged after transfer');
 const accepted=next.payload.quilt.materialClock.acceptedSteps-receipt.materialClock.acceptedSteps;
 done(verify,{accepted});
 assert.equal(accepted,1,'continuation must include an accepted quilt interval');
 console.log(JSON.stringify({checkpointBytes,captureMs,serializeMs,parseMs,installMs,
   restoreMs:parseMs+installMs,sequence:receipt.sequence,accepted,initial,continued}));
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

test('restore verifies live bound values and rolls back a partial write even without a solver error',async t=>{
  const state=fixture(t),a=machine(t,state,0);
  step(a,1.2*H);
  const b=machine(t,structuredClone(state),10);
  const packet=wire(await capturePhysical(a));
  const before=observables(b),original=b.body.restoreCheckpoint;
  let once=true;
  b.body.restoreCheckpoint=(...args)=>{
    original.apply(b.body,args);
    if(once){once=false;b.body.root.position.x+=.25;}
  };
  await assert.rejects(restorePhysical(b,packet),/readback pose/);
  assert.deepEqual(observables(b),before);
});

test('first-wear contact bindings adopt accepted order and reuse destination buffers',async t=>{
  const state=fixture(t),a=machine(t,state,0),b=machine(t,structuredClone(state),10);
  function bind(ctx,entries){
    const live=new Map(entries.map(([key,seen])=>[key,{p:new Float32Array(3),seen}]));
    const sim={root:new Scene(),list:[],contact15:{hands:{},live}};
    ctx.body={checkpoint:({native})=>({native:{native:native(sim)}}),
      restoreCheckpoint:(row,s,{installNative})=>installNative(sim,row.native.native)};
    return live;
  }
  const source=bind(a,[['tops',47],['pants',46]]);
  const dest=bind(b,[['pants',2],['old',1],['tops',2]]);
  const tops=dest.get('tops').p,pants=dest.get('pants').p;
  const snapshot=wire(await capturePhysical(a));
  await restorePhysical(b,snapshot);
  assert.deepEqual([...dest.keys()],[...source.keys()]);
  assert.equal(dest.get('tops').seen,47);
  assert.equal(dest.get('tops').p,tops);
  assert.equal(dest.get('pants').p,pants);
  assert.notEqual(source.get('tops').p,tops);
});

test('a cold hand with aliased history restores distinct live pad and prior pad without severing the probe',async t=>{
  const state=fixture(t),a=machine(t,state,0),b=machine(t,structuredClone(state),10);
  function bind(ctx,pinch,prev){
    const hand={pinch,prev,probes:[{p:pinch,prev}]};
    const sim={root:new Scene(),list:[],contact15:{hands:{L:hand},live:new Map()}};
    ctx.body={checkpoint:({native})=>({native:{native:native(sim)}}),
      restoreCheckpoint:(row,s,{installNative})=>installNative(sim,row.native.native)};
    return hand;
  }
  const source=bind(a,new Vector3(.4,.3,.1),new Vector3(.25,.3,.1));
  const cold=new Vector3(),dest=bind(b,cold,cold);
  const orig=wire(await capturePhysical(b));
  await restorePhysical(b,wire(await capturePhysical(a)));
  assert.equal(dest.pinch,cold);
  assert.notEqual(dest.pinch,dest.prev);
  assert.equal(dest.pinch,dest.probes[0].p);
  assert.equal(dest.prev,dest.probes[0].prev);
  assert.deepEqual(dest,source);
  await restorePhysical(b,orig);
  assert.equal(dest.pinch,dest.prev);
  assert.equal(dest.probes[0].prev,dest.pinch);
});

import {measurementBlock} from '../web/ivory-cloud.js';
test('an enrolled cut keeps its original tape when the destination pose differs',()=>{
 const p=[];
 for(const y of [0,2])for(const [x,z] of [[-.3,-.2],[.3,-.2],[.3,.2],[-.3,.2]])p.push(new Vector3(x,y,z));
 const ix=[];
 for(let i=0;i<4;i++){const j=(i+1)%4;ix.push(i,j,i+4,j,j+4,i+4);}
 const surface={p,global:new Map(p.map((_,i)=>[i,i])),skinTopology:[{it:{k:'Body'},ix,off:0}]};
 const a=measurementBlock(surface);
 for(const q of p)q.x*=2;
 const read=row=>row.body.section(1,'torso').circumference;
 const b=measurementBlock(surface,structuredClone(a.cut));
 assert.equal(read(a),read(b));
 assert.notEqual(read(measurementBlock(surface)),read(b));
 assert.equal(surface.p[0].x,-.6);
 a.cut.addresses[0]=1;
 assert.throws(()=>measurementBlock(surface,a.cut),/address changed/);
});
