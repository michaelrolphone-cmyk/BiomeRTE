import test from 'node:test';
import assert from 'node:assert/strict';
import {watchThread} from '../web/room_thread.js';

test('chat does not depend on a world update and never overlaps its own polls',async()=>{
  let finish,requests=0;
  const delays=[];
  const stopped=new Error('end test');
  const task=watchThread(async()=>{
    requests++;
    if(requests===1)await new Promise(resolve=>{finish=resolve});
    if(requests===2)throw new Error('HTTP 401');
  },async ms=>{
    delays.push(ms);
    if(delays.length===3)throw stopped;
  },()=>requests>1);
  await Promise.resolve();
  assert.equal(requests,1);
  assert.deepEqual(delays,[]);
  finish();
  await assert.rejects(task,stopped);
  assert.equal(requests,3);
  assert.deepEqual(delays,[650,1500,1500]);
});
