import test from 'node:test';
import assert from 'node:assert/strict';
import {Matrix4,Vector3} from 'three';
import {capturePhysical,restorePhysical} from '../web/host_checkpoint.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {patternWear,resolveContactResolution} from '../web/ivory-cloud.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,acceptedMaterialSubsteps} from '../web/textile_physics.js';
import {wardrobeSolver,handContact,worldSurfaces} from '../web/wardrobe_textiles.js';
import {transferRepresentation,denseBinding,reduceDraft,updateAcceptedDense,installConstitutiveHistory} from '../web/adaptive_garment.js';

import {encodeVariationalShell,encodeSewnContactTree} from '../web/textile_device_solver.js';
import {exportContactOrder} from '../web/textile_contact.js';

// A new device process receives identical binary64 state and ordered
// contact trees. This validates its input, independent of GPU availability.
function checkDeviceInputs(a,b){
  const state=m=>encodeVariationalShell(m,m.stepSeconds);
  const tree=m=>encodeSewnContactTree(m,exportContactOrder(m));
  assert.deepEqual(state(a.m),state(b.m));
  assert.deepEqual(tree(a.m),tree(b.m));
}
const dt=1/240;
function panel(id,offset){
  const p=[],uv=[],faces=[];
  for(let y=0;y<=8;y++)for(let x=0;x<=8;x++){
    p.push([offset+x*.01,1+y*.01,0]);uv.push([x*.01,y*.01]);
    if(x&&y){const k=y*9+x;faces.push([k-10,k-9,k],[k-10,k,k-1]);}
  }
  return {id,p,uv,faces,material:'cotton'};
}
// Each machine starts with an independently drafted article. The neutral sewn
// sample exercises the real wardrobe, capsule, solver and host codec without
// an enrolled body pack. Only rig drafting and its display are stand-ins.
function machine(coarse){
  const draft={panels:[panel('front',0),panel('back',.08)],seams:[
    {name:'join',a:['front',Array.from({length:9},(_,i)=>8+i*9)],b:['back',Array.from({length:9},(_,i)=>i*9)]}]};
  const dense=assemblePattern(draft,'sample',PRESETS.cotton);
  const group={id:dense.id,lookup:dense.p.map((_,i)=>({m:dense,i}))};
  const a={m:dense,dense,draft,group,slot:'top',extra:new Map()};
  if(coarse){
    a.extra.set('front',new Set([40,41]));
    const reduced=reduceDraft(draft,dense.material,.5,a.extra);
    a.m=assemblePattern(reduced.draft,dense.id,dense.material);
    a.binding=denseBinding(draft,reduced,a.m,dense.material);
    a.binding.strainSites(true);
    // The current state differs from the original binding reference.
    for(const v of [...a.m.p,...a.m.prev])v.x*=1.00001;
  }
  a.inv=constraints(a.m).inv;
  updateAcceptedDense(a);
  const contact={live:new Map(),holds:{},hands:{}},sim={weave:{step(){}},contact15:contact};
  const fit=wardrobeSolver(sim,{projectParticle(){}});
  fit.pattern={...patternWear(sim),articles:[a],checkpoint:()=>({}),restoreCheckpoint:()=>updateAcceptedDense(a)};
  const body={checkpoint:({mesh})=>({native:{garments:{textiles:fit.checkpoint(mesh)}}}),
    restoreCheckpoint:(row,state,{installMesh})=>fit.restoreCheckpoint(row.native.garments.textiles,installMesh)};
  const idle={checkpoint:()=>({}),restoreCheckpoint(){}};
  const ctx={state:{physicalEpoch:3,clock:0},wall:0,body,room:{quiltPhysics:idle,textiles:idle}};
  async function packet(){return JSON.parse(JSON.stringify(await capturePhysical(ctx)));}
  function advance(){
    const shapes=[],handles=[],resolution={adaptive:[]};
    resolveContactResolution([a],contact,false,dt,resolution,true);
    handContact(contact,[a.group],shapes,handles);
    const {m}=a;
    const r=stepCloth([m],shapes,m.links,handles,{dt,preferIterations:true,
      captureMaterialSubsteps:a.binding?new Set([m.id]):undefined});
    assert.ok(r.checked&&r.unresolvedJ===0);
    if(a.binding){
      const rows=r[acceptedMaterialSubsteps].map(s=>({p:s.rows[0].p,seconds:s.seconds}));
      installConstitutiveHistory(dense,a.binding.advanceHistory(dense,rows));
      updateAcceptedDense(a);
    }
    worldSurfaces([a],new Matrix4().makeTranslation(.01,.02,0),1,()=>false);
    return {resolution,receipt:r};
  }
  return {ctx,a,contact,advance,packet};
}
const entry=p=>p.payload.body.native.garments.textiles.entries[0];
function touch({contact},previous,next){
  const point=z=>new Vector3(.013,1.025,z).divideScalar(.0024);
  contact.hands.R={probes:[{p:point(next),prev:point(previous),r:.003/.0024}]};
}
for(const [previous,next] of [[.00331,.00325],[.004,.00310]])
test('accepted adaptive boundary survives a cold host, swept hand refinement and loaded release at '+next+' m',async()=>{
  const src=machine(true),dst=machine(false);
  src.advance();
  const snapshot=await src.packet(),address=dst.a.group.lookup[40];
  assert.ok(src.a.dense.relaxedStrain.some(v=>v!==0));
  assert.ok(src.a.m.faces.length<src.a.dense.faces.length);
  assert.equal((await restorePhysical(dst.ctx,snapshot)).readback,true);
  assert.equal(address.m,dst.a.dense);
  checkDeviceInputs(src.a,dst.a);
  assert.deepEqual(await dst.packet(),snapshot);
  assert.deepEqual(dst.a.binding.supportAt(40),src.a.binding.supportAt(40));
  assert.equal(dst.a.binding.strainSites().length,src.a.binding.strainSites().length);
  touch(src,previous,next);touch(dst,previous,next);
  const loaded=src.advance();
  assert.deepEqual(dst.advance(),loaded);
  assert.equal(src.a.m,src.a.dense);
  assert.equal(dst.a.m,address.m);
  assert.ok(src.a.m.contactNodes.handR?.size>0);
  assert.ok(loaded.receipt.capsuleWorkJ>0);
  if(next===.00310)assert.ok(loaded.receipt.capsuleWorkJ>loaded.receipt.workToleranceJ);
  const held=await src.packet();
  assert.deepEqual(await dst.packet(),held);
  const cold=machine(true);
  await restorePhysical(cold.ctx,held);
  assert.equal(cold.a.contactActive,true);
  checkDeviceInputs(src.a,cold.a);
  assert.deepEqual(await cold.packet(),held);
  src.contact.hands={};dst.contact.hands={};
  const release=src.advance();
  assert.deepEqual(dst.advance(),release);
  assert.deepEqual(cold.advance(),release);
  assert.equal(src.a.contactActive,false);
  checkDeviceInputs(src.a,cold.a);
  assert.equal(src.a.m.contactNodes.handR?.size??0,0);
  // Release cannot erase non-representable velocity or fine history.
  assert.equal(src.a.m,src.a.dense);
  assert.equal(dst.a.m,dst.a.dense);
  assert.deepEqual(await dst.packet(),await src.packet());
  assert.deepEqual(await cold.packet(),await src.packet());
});

test('malformed adaptive binding or altered fine values fail closed and roll back both charts',async()=>{
  const src=machine(true),dst=machine(true);
  src.advance();
  const prior=await dst.packet();
  for(const change of [
    row=>{row.binding.panels[0].sites.data='AAAA';},
    row=>{row.fine.mesh.values.relaxedStrain.pop();},
    row=>{row.fine.mesh.topology.charts[0][2][0][0]+=.01;},
    row=>{row.fine.mesh.values.prev.data.data='AAAAAAAA8D8A'+row.fine.mesh.values.prev.data.data.slice(12);}
  ]){
    const snapshot=await src.packet();change(entry(snapshot).adaptive);
    await assert.rejects(restorePhysical(dst.ctx,snapshot),/mismatch|adaptive/);
    assert.deepEqual(await dst.packet(),prior);
  }
});

test('a prior full-only host boundary cannot be mistaken for an adaptive shell',async()=>{
  const src=machine(false),dst=machine(true);
  src.advance();
  const snapshot=await src.packet();
  delete entry(snapshot).adaptive;
  assert.equal((await restorePhysical(dst.ctx,snapshot)).readback,true);
  assert.equal(dst.a.m,dst.a.dense);
  assert.deepEqual(entry(await dst.packet()).mesh,entry(snapshot).mesh);
  const reduced=await machine(true).packet();
  delete entry(reduced).adaptive;
  await assert.rejects(restorePhysical(dst.ctx,reduced),/topology/);
  assert.deepEqual(entry(await dst.packet()).mesh,entry(snapshot).mesh);
});

test('first contact rolls back a speculative chart to the one prepared dense loft',()=>{
  const draft={panels:[panel('front',0)],seams:[]};
  const original=assemblePattern(draft,'front',PRESETS.cotton);
  for(const [i,q] of original.p.entries()){
    q.z=.0002*Math.sin(i);
    original.prev[i].copy(q);
  }
  const a=transferRepresentation(draft,original,.5);
  assert.ok(a&&a.m.faces.length<original.faces.length);
  const snapshot=()=>[original.p,original.prev].map(points=>points.map(q=>q.toArray()));
  const saved=snapshot();
  Object.assign(a,{draft,group:{id:original.id},dense:original,fullInitial:original});
  a.m.p[0].x+=.0003;
  a.m.prev[0].z+=.001;
  const contact={pointer:{hit:{id:original.id}}};
  resolveContactResolution([a],contact,true,dt,{adaptive:[]},true);
  assert.equal(a.binding,null);
  assert.equal(a.m,original);
  assert.deepEqual(snapshot(),saved);
});
