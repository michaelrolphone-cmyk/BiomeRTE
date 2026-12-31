import test from 'node:test';
import assert from 'node:assert/strict';
import {phase,renderDetail,mediaVariants,mainVariant,variantLabel,promptOverride} from '../web/gallery.js';

const photo={kind:'photo',status:'rendering',frames:1,completed:0};
test('distinguish a waiting selfie from a running render',()=>{
  const queued={...photo,status:'queued',queuePosition:5};
  assert.equal(phase(queued),'Queued #5');
  assert.equal(renderDetail(queued),'Waiting in queue · Position 5');
  assert.equal(phase(photo),'Rendering');
  assert.equal(renderDetail(photo),'Rendering');
});
test('describe measured tile and sample counts with time since last worker activity',()=>{
  const item={...photo,logAge:486,tilesDone:3,tilesTotal:4,sample:1,samples:96};
  assert.equal(phase(item),'3/4 tiles done');
  assert.equal(renderDetail(item),'3 of 4 tiles done · Sample 1 of 96 · Last log update 8m ago');
  assert.equal(renderDetail({...photo,logAge:5,sample:23,samples:96}),
    'Rendering · Sample 23 of 96 · Log just updated');
  assert.equal(renderDetail({...item,tilesDone:4,logAge:46}),'4 of 4 tiles done · Last log update 46s ago');
});
test('only display ready after publication, including for multi-frame renders',()=>{
  const video={...photo,frames:24,kind:'video',completed:12};
  assert.equal(phase(video),'Rendering 50%');
  assert.equal(renderDetail(video),'Rendering frame 13 of 24');
  assert.equal(renderDetail({...video,completed:24}),'Saving original…');
  assert.equal(renderDetail({...photo,status:'ready'}),'');
  assert.equal(renderDetail({...photo,status:'failed',error:'Retry later'}),'Retry later');
});

test('cancelled capture is not a queued or rendering job',()=>{
  const cancelled={...photo,status:'cancelled'};
  assert.equal(phase(cancelled),'Cancelled');
  assert.equal(renderDetail(cancelled),'Removed from camera roll.');
});

test('each visible variant has its own exact deletion target and label',()=>{
  const source={kind:'photo',variants:{raw:true,rendered:true,result:false}};
  assert.equal(mainVariant(source),'rendered');
  assert.equal(variantLabel(source,'raw'),'raw photo');
  assert.equal(variantLabel(source,'rendered'),'lighting-pass photo');
  assert.equal(mainVariant({...source,variants:{raw:true,rendered:false,result:false}}),'raw');
  assert.equal(mainVariant({kind:'video',variants:{raw:false,rendered:false,result:true}}),'result');
  assert.equal(variantLabel({kind:'video'},'raw'),'unrendered recording');
});

test('only deliberate per-image prompt changes override the shared default',()=>{
  const baseline={text:'neutral global',includeTrigger:true};
  assert.deepEqual(promptOverride(baseline,'neutral global',true),{});
  assert.deepEqual(promptOverride(baseline,'explicit override',true),{promptText:'explicit override',includeTrigger:true});
  assert.deepEqual(promptOverride(baseline,'neutral global',false),{promptText:'neutral global',includeTrigger:false});
});
