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
