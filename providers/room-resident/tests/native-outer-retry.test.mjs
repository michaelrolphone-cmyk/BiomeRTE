import {test} from 'node:test';
import assert from 'node:assert/strict';
import {panel} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,stepClothAsync,setVariationalDevice} from '../web/textile_physics.js';

test('a mixed local worker cannot commit an unverified or locally positive receipt',async()=>{
 for(const report of [
   {checked:true,netWorkResidualJ:-.01,unresolvedJ:1e-14},
   {checked:true,netWorkResidualJ:-.01},
   {checked:true,unresolvedJ:0,components:[{checked:true,unresolvedJ:1e-14}]},
 ]){
   const m=panel({id:'local',width:.04,length:.04,pitch:.02,material:PRESETS.cotton,center:[0,.5,0]});
   const initial=m.p[0].clone(),events=[];
   await assert.rejects(stepClothAsync([m],[],[],[],{
     strictLocalWork:true,localPhysicalCandidate:async()=>({
       adopt(){m.p[0].y+=.1;return report;},
       rollback(){events.push('rollback');},
       async finish(ok){events.push(ok);return true;},
     }),
     validateEndpoint(){assert.fail('An unqualified receipt reached the physical endpoint');},
   }),/Unresolved cloth energy/);
   assert.deepEqual(m.p[0],initial);
   assert.deepEqual(events,['rollback',false]);
 }
});

test('checked whole-native rejection retries native policy without JS substep replay',()=>{
 for(const coupled of [false,true]){
  const make=id=>panel({id,width:.04,length:.04,pitch:.02,material:PRESETS.cotton,center:[0,.5,0]});
  const meshes=coupled?[make('a'),make('b')]:[make('a')];for(const m of meshes){m.refinement=2;m.refinementPhase=1;}
  const original=meshes.map(m=>m.p.map(p=>p.toArray())),previous=meshes.map(m=>m.prev.map(p=>p.toArray())),calls=[];
  const failure=(passes,depth,maxDepth)=>{calls.push({passes,depth,maxDepth});return {numericalOuterRejected:true,report:{netWorkResidualJ:1e-4,workToleranceJ:1e-8,unresolvedJ:1e-4,workBoundJ:0,retries:3,iterationRetries:2,substeps:4}};};
  const backend={stats:{attempts:0,nativeOuterSweeps:0},solveOuter:(m,links,dt,passes,gravity,layered,boxes,capsules,skin,depth,maxDepth)=>failure(passes,depth,maxDepth),
    solveCoupledOuter:(ms,links,dt,passes,gravity,colliders,skins,depth,maxDepth)=>failure(passes,depth,maxDepth),settle(){},solve(){assert.fail('Unexpected JS substep replay');},solveCoupled(){assert.fail('Unexpected JS coupled substep replay');}};
  setVariationalDevice(backend);
  try{assert.throws(()=>stepCloth(meshes,[],[],[],{dt:1/45,preferIterations:true}),e=>e.detail?.nativeOuterRejected===true);
   assert.deepEqual(calls,[{passes:6,depth:2,maxDepth:7},{passes:6,depth:0,maxDepth:11},{passes:12,depth:0,maxDepth:7},{passes:24,depth:0,maxDepth:7}]);
   assert.deepEqual(meshes.map(m=>m.p.map(p=>p.toArray())),original);assert.deepEqual(meshes.map(m=>m.prev.map(p=>p.toArray())),previous);
  }finally{setVariationalDevice(null);}
 }
});

test('strict exhausted leaf retries spatial resolution before deep time, retaining the original parent',()=>{
 for(const coupled of [false,true]){
  const make=id=>panel({id,width:.04,length:.04,pitch:.02,material:PRESETS.cotton,center:[0,.5,0]});
  const meshes=coupled?[make('a'),make('b')]:[make('a')],calls=[];
  const original=meshes.map(m=>m.p.map(p=>p.toArray()));
  const reject=(passes,depth,maxDepth,strict)=>{
    assert.equal(strict,true);
    calls.push([passes,depth,maxDepth]);
    return {numericalOuterRejected:true,report:{netWorkResidualJ:-.01,workToleranceJ:1e-8,
      unresolvedJ:1e-14,partial:true,workBoundJ:0,retries:2,iterationRetries:2,substeps:0}};
  };
  setVariationalDevice({stats:{attempts:0,nativeOuterSweeps:0},settle(){},
    solveOuter:(...a)=>reject(a[3],a[9],a[10],a.at(-1)),
    solveCoupledOuter:(...a)=>reject(a[3],a[7],a[8],a.at(-1))});
  try{
    assert.throws(()=>stepCloth(meshes,[],[],[],{preferIterations:true,strictLocalWork:true}),
      e=>e.detail?.partial&&e.detail.unresolvedJ===1e-14&&e.detail.gain===-.01);
    assert.deepEqual(calls,[[6,0,7],[12,0,7],[24,0,7],[6,0,11]]);
    assert.deepEqual(meshes.map(m=>m.p.map(p=>p.toArray())),original);
  }finally{setVariationalDevice(null);}
 }
});

test('JS strict leaf failure stops an impossible subtree and rewinds history and tactile state',()=>{
 const m=panel({id:'unforced',width:.04,length:.04,pitch:.02,material:PRESETS.cotton,center:[0,.5,0]});
 constraints(m);
 const state=()=>JSON.stringify([m.p,m.prev,m.stepSeconds,m.contacts,m.relaxedStrain]);
 const before=state(),trials=[];
 // A rigid translation with no external work has a positive kinetic increment.
 assert.throws(()=>stepCloth([m],[],[],[],{gravity:0,preferIterations:true,strictLocalWork:true,
   trace:e=>trials.push(e),physicalContact:([m])=>{for(const p of m.p)p.y+=.0001;return 0;}}),
   e=>e.detail?.partial&&e.detail.unresolvedJ>0);
 assert.equal(state(),before);
 assert.ok(trials.length&&trials.every(t=>t.from===0));
});
