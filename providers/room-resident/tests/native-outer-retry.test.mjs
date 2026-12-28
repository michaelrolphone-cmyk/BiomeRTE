import {test} from 'node:test';
import assert from 'node:assert/strict';
import {panel} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth,setVariationalDevice} from '../web/textile_physics.js';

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
