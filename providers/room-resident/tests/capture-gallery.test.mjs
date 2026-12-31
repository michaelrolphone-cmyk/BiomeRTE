import {test} from 'node:test';
import assert from 'node:assert/strict';
import {exposureDetail} from '../web/gallery.js';

test('the raw preview cannot claim a refined photo or completed ray trace',()=>{
  const item={kind:'photo',physicalStatus:'resolved',physicalReceipt:{
    status:'resolved',frames:[{}],refinementMs:2300,renderMs:9510}};
  assert.equal(exposureDetail(item,'raw'),'Original shutter · unrefined');
  assert.equal(exposureDetail(item,'rendered'),'Physically refined · Physics 2.30 s · Rays 9.51 s');
  assert.equal(exposureDetail({...item,physicalStatus:'unresolved'},'raw'),'Physical refinement unresolved');
  assert.equal(exposureDetail({status:'ready'},'rendered'),'');
  assert.equal(exposureDetail({status:'queued',physicalStatus:'queued'},'rendered'),'Awaiting physical verification');
});

test('show held frames, individual stage totals and no invented inference timings',()=>{
  const receipt={status:'resolved',frames:[{},{reused:true},{}],refinementMs:1800,renderMs:8500};
  assert.equal(exposureDetail({kind:'video',physicalReceipt:receipt},'rendered'),
    '3 refined keyframes · 1 held · Physics 1.80 s · Rays 8.50 s');
  assert.equal(exposureDetail({inferenceMs:2700},'result'),'Inference 2.70 s');
  const keyframes=[{inferenceMs:1240},{inferenceMs:1360}];
  assert.equal(exposureDetail({keyframeReceipt:{keyframes}},'result'),'Keyframe inference 2.60 s');
  assert.equal(exposureDetail({keyframeReceipt:{keyframes:[{},...keyframes]}},'result'),'');
});
