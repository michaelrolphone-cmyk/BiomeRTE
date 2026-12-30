import {test} from 'node:test';
import assert from 'node:assert/strict';
import {intervalSummary} from '../benchmarks/accepted-profile.mjs';
test('setup, accepted wall time and paid failure time have independent denominators',()=>{
  const start={ms:8000,accepted:true,seconds:.02,host:{skinPairs:19}};
  const host={skinPairs:250,stages:{
    solve:{calls:1,inclusiveMs:190,exclusiveMs:10},
    solveSkin:{calls:8,inclusiveMs:110,exclusiveMs:110},
  }};
  const sample={ms:200,accepted:true,seconds:.02,host,sweeps:8};
  const s=intervalSummary([start,sample,{...sample,accepted:false,ms:300}]);
  assert.deepEqual(s.warm,{attempts:2,accepted:1,wallMs:500,rejectedMs:300,advancedS:.02,acceptedPerS:2});
  assert.equal(s.all.wallMs,8500);assert.equal(s.work.skinPairs,500);
  assert.equal(s.work.sweeps,16);assert.equal(s.topWarm[0].name,'solveSkin');
  assert.equal(s.topWarm[0].calls,16);assert.equal(s.topWarm[1].inclusiveMs,380);
  assert.equal(s.topWarm[1].exclusiveMs,20);
});
test('no warm figure may be inferred from an unsuccessful first update',()=>{
  const s=intervalSummary([{ms:300,accepted:false}]);
  assert.equal(s.all.acceptedPerS,0);assert.equal(s.warm.acceptedPerS,null);
  assert.deepEqual(s.topWarm,[]);
});

import {quiltProgress,persistentSummary} from '../benchmarks/accepted-profile.mjs';
test('a sleeping quilt neither blocks a checked body nor advances its own clock',()=>{
 const origin={attemptedSteps:40,acceptedSteps:30};
 assert.equal(quiltProgress(origin,origin,true).accepted,false);
 assert.equal(quiltProgress(origin,origin,false).accepted,true);
 assert.equal(quiltProgress(origin,{attemptedSteps:42,acceptedSteps:31},false).accepted,false);
 assert.equal(quiltProgress(origin,{attemptedSteps:39,acceptedSteps:29},true).accepted,false);
 const quilt=quiltProgress(origin,{attemptedSteps:42,acceptedSteps:32},true);
 assert.equal(quilt.accepted,true);
 const x={accepted:true,ms:100,seconds:.02,quilt,nativeBody:true,
   host:{stages:{solve:{calls:3,exclusiveMs:70,inclusiveMs:250}}},
   kernels:[{phase:'nested',deviceMs:90}]};
 const s=persistentSummary([{...x,ms:7000},x,{...x,accepted:false,ms:300}]);
 assert.equal(s.firstAttemptMs,7000);assert.equal(s.quiltSteps,2);
 assert.equal(s.nativeBodyUpdates,1);assert.equal(s.simulatedSecondsPerWallSecond,.05);
 assert.deepEqual(s.topWall,[{name:'outside native scopes',msPerAttempt:130},{name:'solve',msPerAttempt:70}]);
 assert.deepEqual(s.topDeviceInclusive,[{name:'nested',msPerAttempt:90}]);
 assert.equal(persistentSummary([x]).allBodiesNative,false);
 assert.equal(persistentSummary([x,{...x,nativeBody:false}]).allBodiesNative,false);
});
test('body phase totals exclude the inclusive rig timer and nested native scopes',()=>{
 const row={nativeBody:false,accepted:true,seconds:.02,ms:32,quilt:{steps:0},
   timing:{rigMs:22,garmentMs:20,deformMs:2},host:{stages:{room:{calls:1,exclusiveMs:5}}}};
 const a=persistentSummary([row,row]);
 assert.deepEqual(a.topWall.map(s=>s.msPerAttempt),[20,5,5,2]);
 assert.equal(a.topWall[0].name,'body.garmentMs');
 assert.equal(a.allBodiesNative,false);
 assert.deepEqual(persistentSummary([row,{...row,nativeBody:true}]).topWall.map(s=>s.msPerAttempt),[27,5]);
});
