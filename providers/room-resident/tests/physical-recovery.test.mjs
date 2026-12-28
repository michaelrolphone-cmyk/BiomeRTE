import {test} from 'node:test';
import assert from 'node:assert/strict';
import {PhysicalRecovery} from '../web/physical_recovery.js';
import {H} from '../web/room_fabric.js';
const current={roomRevision:'r',physicalEpoch:'e',actionId:'a',outfit:'actual',wardrobeFitScales:{},outfitPatternVersion:'version',physicalElapsed:.06,clock:20,observer:{id:'owner'},viewCapture:{id:'capture'},shutter:true};
test('cold origin and accepted shared intervals preserve current ownership and pending capture',async()=>{
 const c=new PhysicalRecovery(),seen=[];
 const request=async q=>{seen.push(q);return {mode:'sample',state:{...current,physicalElapsed:q.physicalElapsed,clock:100+q.physicalElapsed,progress:q.physicalElapsed/.06}}};
 const a=await c.sample(current,true,request);assert.equal(a.physicalElapsed,0);assert.equal(a.viewCapture,null);assert.equal(a.shutter,null);assert.equal(a.physicalRecoveryPending,true);
 const retry=await c.sample(current,false,request);assert.equal(retry.physicalElapsed,0);c.accepted(a);
 const b=await c.sample(current,false,request);assert.equal(b.physicalElapsed,H);assert.equal(b.clock,100+H);assert.equal(b.observer.id,'owner');c.accepted(b);
 const d=await c.sample(current,false,request);assert.equal(d.physicalElapsed,2*H);c.accepted(d);
 const e=await c.sample(current,false,request);assert.equal(e.physicalElapsed,.06);assert.equal(e.viewCapture.id,'capture');assert.equal(e.physicalRecoveryPending,false);c.accepted(e);
 assert.equal(await c.sample(current,false,request),current);
 assert.deepEqual(seen.map(x=>x.physicalElapsed),[0,0,H,2*H,.06]);
});
test('new owner never consumes old sampled or accepted interval',async()=>{
 const c=new PhysicalRecovery(),old=await c.sample(current,true,async q=>({mode:'sample',state:{...current,physicalElapsed:q.physicalElapsed}}));c.accepted(old);
 const next={...current,actionId:'b'};
 await assert.rejects(c.sample(next,true,async()=>({mode:'sample',state:old})),e=>e.name==='AbortError');
});

test('cold durable frame reconstructs only there and resumes next real interval',async()=>{
 const c=new PhysicalRecovery(),seen=[],pose=[0,0,0,1];
 const request=async q=>{seen.push(q);return q.initial?{mode:'resume',state:{...current,physicalElapsed:.03,clock:100.03,physicalRecoveryPose:pose}}:{mode:'sample',state:{...current,physicalElapsed:q.physicalElapsed,clock:100+q.physicalElapsed}}};
 const a=await c.sample(current,true,request);
 assert.equal(a.physicalElapsed,.03);assert.equal(a.clock,100.03);assert.deepEqual(a.physicalRecoveryPose,pose);
 assert.equal(a.physicalRecoveryReconstructed,true);assert.equal(a.viewCapture,null);assert.equal(a.shutter,null);
 c.accepted(a);const next=await c.sample(current,false,request);
 assert.equal(next.physicalElapsed,.03+H);assert.equal(next.physicalRecoveryReconstructed,false);assert.equal(next.physicalRecoveryPose,undefined);
 assert.deepEqual(seen.map(q=>q.physicalElapsed),[0,.03+H]);
});
