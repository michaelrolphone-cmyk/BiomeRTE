import {test} from 'node:test';
import assert from 'node:assert/strict';
import {BufferGeometry,BufferAttribute,Matrix4,Vector3} from 'three';
import {refineCaptureContact} from '../web/capture_contact.js';
import {PRESETS} from '../web/textile_presets.js';
import {box} from '../web/room_fabric.js';

const unit=.0024;
function plane(y,skin=false){
  const p=[[-1,y,-1],[0,y,1],[1,y,-1]].map(q=>new Vector3(...q));
  return {id:skin?'skin':'cloth',kinematicSurface:skin,material:PRESETS.wardrobe,p,
    prev:p.map(v=>v.clone()),faces:[[0,1,2]]};
}
function fixture(){
  const p=new Float64Array([0,4,0, 4,2,0, 8,.1,0]),prev=p.map((v,i)=>i%3===0?v-.1:v);
  const len=[0,Math.hypot(4,2),Math.hypot(4,1.9)];
  const guide={id:7,m:3,p,prev,radius:[.12,.12,.12],len};
  const geometry=new BufferGeometry();
  geometry.setAttribute('position',new BufferAttribute(new Float32Array(9),3));
  const group={on:true,it:{k:'HairBraid',o:{visible:true,geometry}},
    groom:{guides:[guide],render:()=>guide.p.slice()}};
  const hair={groups:[group],contact:{project(){}}};
  const rig={sim:{hair},matrix:new Matrix4().makeTranslation(0,1,0),locks:{}};
  const body={captureSimulation:()=>rig,refreshPresentation(){this.uploaded=true;}};
  const room={contactShapes:()=>[]};
  return {body,room,rig,guide,geometry,state:{clock:123},skin:plane(-.20,true),articles:[plane(0)]};
}
test('guide contact uses measured layer thickness, native ribbon, held root and retained velocity',()=>{
  const ctx=fixture(),{guide:g,geometry,articles,skin}=ctx;
  const before=structuredClone(g),surfaces=JSON.stringify([skin,articles]);
  const result=refineCaptureContact(ctx);
  assert.equal(result.status,'resolved',JSON.stringify(result));
  assert.ok(result.metrics.initialGapM>0&&result.metrics.gapM<result.metrics.initialGapM);
  assert.equal(ctx.body.uploaded,true);
  assert.deepEqual(g.p.slice(0,3),before.p.slice(0,3));
  assert.ok(g.p[7]*unit>=articles[0].material.thickness/2+g.radius[2]*unit-.00002);
  assert.ok(g.p.every((v,i)=>Math.abs((v-g.prev[i])-(before.p[i]-before.prev[i]))<1e-9));
  assert.deepEqual(geometry.attributes.position.array,Float32Array.from(g.p,v=>v*unit));
  assert.equal(JSON.stringify([skin,articles]),surfaces);
  assert.equal(ctx.state.clock,123);
});
test('native skin and rigid scene respect the captured actor transform',()=>{
  for(const source of ['skin','scene']){
    const ctx=fixture();
    ctx.articles=[];
    ctx.rig.matrix.makeTranslation(1,2,3);
    if(source==='skin')ctx.skin=plane(0,true);
    else ctx.room.contactShapes=()=>[box('test',[1,2-.108,3],[.2,.2,.2])];
    const result=refineCaptureContact(ctx);
    assert.equal(result.status,'resolved',JSON.stringify(result));
    assert.ok(result.metrics.initialGapM>0);
    assert.ok(ctx.guide.p[7]>.1);
    assert.deepEqual(ctx.rig.matrix,new Matrix4().makeTranslation(1,2,3));
  }
});
test('a frozen grasp with incompatible guide lengths fails without publishing geometry',()=>{
  const ctx=fixture();
  ctx.rig.locks.grasp={rows:[[0,{id:2,t:.2}]]};
  ctx.guide.len[2]=2;
  const before=structuredClone(ctx.guide);
  const result=refineCaptureContact(ctx);
  assert.equal(result.status,'unresolved');
  assert.equal(ctx.body.uploaded,undefined);
  assert.deepEqual(ctx.guide,before);
});
test('missing history, missing native skin and an in-flight solve are not capture evidence',()=>{
  for(const change of [c=>c.guide.prev[1]=NaN,c=>c.skin.faces=[],c=>c.body.writing=true]){
    const ctx=fixture();change(ctx);
    assert.equal(refineCaptureContact(ctx).status,'unresolved');
    assert.equal(ctx.body.uploaded,undefined);
  }
});

test('a broad face cutting a guide axis is resolved even when endpoints clear the shell',()=>{
  const ctx=fixture(),g=ctx.guide;
  g.p[7]=g.prev[7]=-1;
  g.len[2]=Math.hypot(4,3);
  const report=refineCaptureContact(ctx);
  assert.equal(report.status,'resolved',JSON.stringify(report));
  assert.ok(report.metrics.initialContacts>0&&g.p[7]>0);
  assert.ok(report.metrics.gapM<=.00002&&report.metrics.lengthErrorM<=.00002);
});

test('compatible skin topology is refit from this pose and empty regions cost no capsule traversal',()=>{
  const ctx=fixture();
  ctx.articles=[];
  const cold=refineCaptureContact(ctx);
  assert.equal(cold.status,'resolved');
  assert.equal(cold.metrics.candidateFaces,0);
  for(const v of ctx.skin.p)v.y=0;
  const first=refineCaptureContact(ctx);
  assert.equal(first.status,'resolved',JSON.stringify(first));
  assert.ok(first.metrics.initialGapM>0&&first.metrics.candidateFaces===1);
  for(const v of ctx.skin.p)v.y=.0002;
  const second=refineCaptureContact(ctx);
  assert.equal(second.status,'resolved',JSON.stringify(second));
  assert.ok(second.metrics.initialGapM>.0001&&second.metrics.gapM<=.00002);
});

test('an infeasible captured grip is not discarded to avoid reporting contact',()=>{
  const ctx=fixture();
  ctx.rig.locks.grasp={rows:[[0,{id:2,t:.2}]]};
  const before=structuredClone(ctx.guide);
  const result=refineCaptureContact(ctx);
  assert.equal(result.status,'unresolved');
  assert.ok(result.metrics.gapM>.00002);
  assert.deepEqual(ctx.guide,before);
});

test('capture ignores only presentation fibres and migration retains its strict pose topology',async()=>{
  const {buildBody}=await import('../web/body.js');
  const {capturePhysical,restorePhysical}=await import('../web/host_checkpoint.js');
  const {Scene,Mesh,InstancedBufferGeometry}=await import('three');
  const state={clock:1,roomRevision:7};
  const make=capture=>{
    const body=buildBody(new Scene(),{capture});
    body.update(state,state.clock);
    const stub={checkpoint:()=>({}),restoreCheckpoint(){}};
    return {room:{quiltPhysics:stub,textiles:stub},body,state,wall:1};
  };
  const source=make(false),studio=make(true);
  const mesh=new Mesh(new InstancedBufferGeometry());
  mesh.geometry.setAttribute('guide24',new BufferAttribute(new Float32Array(3),3));
  mesh.name='Silk fibres · HairLoose';
  studio.body.root.add(mesh);
  const shot=await capturePhysical({...source,captureOnly:true});
  const result=await restorePhysical({...studio,captureOnly:true},shot);
  assert.equal(result.readback,true);
  assert.equal(mesh.parent,studio.body.root);
  await assert.rejects(restorePhysical(studio,await capturePhysical(source)),/Body topology mismatch/);
  mesh.geometry.deleteAttribute('guide24');
  await assert.rejects(restorePhysical({...studio,captureOnly:true},shot),/Body topology mismatch/);
});

if(process.env.ROOM_CAPTURE_MEASURE==='1')test('measure native groom projection on a moving surface',()=>{
  const samples=[];
  for(let i=0;i<13;i++){
    const ctx=fixture();
    for(const v of ctx.articles[0].p)v.y+=i*.00001;
    const r=refineCaptureContact(ctx);
    assert.equal(r.status,'resolved',JSON.stringify(r));
    assert.ok(r.metrics.initialGapM>r.metrics.gapM&&r.metrics.gapM<=.00002);
    samples.push({ms:r.metrics.elapsedMs,beforeM:r.metrics.initialGapM,afterM:r.metrics.gapM});
  }
  console.log('MEASURE',JSON.stringify({guide:samples}));
});

test('long feasible guide continues through independently improving audit checkpoints',()=>{
  const ctx=fixture(),g=ctx.guide,n=18;
  g.m=n;g.p=new Float64Array(n*3);g.prev=new Float64Array(n*3);
  g.len=[0,...Array(n-1).fill(4)];g.radius=Array(n).fill(.12);
  for(let i=0;i<n;i++){g.p[3*i]=3.6*i;g.p[3*i+1]=4;g.prev[3*i]=g.p[3*i]-.1;g.prev[3*i+1]=4;}
  ctx.geometry.setAttribute('position',new BufferAttribute(new Float32Array(n*3),3));
  ctx.articles=[];
  const root=g.p.slice(0,3),result=refineCaptureContact(ctx);
  assert.equal(result.status,'resolved',JSON.stringify(result));
  assert.ok(result.metrics.passes>32,JSON.stringify(result));
  assert.ok(result.metrics.lengthErrorM<=.00002&&result.metrics.gapM<=.00002);
  assert.deepEqual(g.p.slice(0,3),root);
  assert.ok(g.p.every((v,i)=>Math.abs(v-g.prev[i]-(i%3===0?.1:0))<1e-9));
});
