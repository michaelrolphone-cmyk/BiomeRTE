import test from 'node:test';
import assert from 'node:assert/strict';
import {publishAcceptedFrames} from '../web/observer_scene.js';
test('passive camera encoding is independent, real shutter waits exact phone only',async()=>{
 const calls=[];let finishEye,finishPhone;
 const pendingEye=new Promise(r=>finishEye=r),pendingPhone=new Promise(r=>finishPhone=r);
 const camera={observer:()=>{calls.push('observer');},phone:()=>{calls.push('phone');return pendingPhone;},eyes:()=>{calls.push('eyes');return pendingEye;}};
 await publishAcceptedFrames({...camera,independent:true});
 assert.deepEqual(calls,['observer','phone','eyes']);
 calls.length=0;let done=false;
 const shutter=publishAcceptedFrames({...camera,independent:true,shutter:true}).then(()=>done=true);
 await Promise.resolve();assert.equal(done,false);assert.deepEqual(calls,['observer','phone','eyes']);
 finishPhone();await shutter;assert.equal(done,true);finishEye();
});
